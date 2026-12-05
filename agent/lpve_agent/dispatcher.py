"""Action name -> handler, concurrent jobs, batched output, cancel and timeouts (contract §3.2)."""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from . import protocol
from .protocol import ActionError

log = logging.getLogger(__name__)

Send = Callable[[dict[str, Any]], Awaitable[None]]
Handler = Callable[["JobContext", dict[str, Any]], Awaitable[dict[str, Any]]]
Validator = Callable[[dict[str, Any]], dict[str, Any]]

MAX_PENDING_OUTPUT = 4 * 1024 * 1024  # per job; past this new output is dropped (and counted)


@dataclass
class ActionSpec:
    name: str
    handler: Handler
    validate: Validator | None = None
    # Agent-side safety net; the backend has its own deadline and sends `cancel` (§3.4).
    timeout_s: float | Callable[[dict[str, Any]], float] = 300.0

    def timeout_for(self, params: dict[str, Any]) -> float:
        return self.timeout_s(params) if callable(self.timeout_s) else self.timeout_s


def chunk_text(data: str, max_bytes: int) -> list[str]:
    """Split text into pieces of at most ``max_bytes`` UTF-8 bytes without breaking a character."""
    if not data:
        return []
    out: list[str] = []
    encoded = data.encode("utf-8")
    start = 0
    while start < len(encoded):
        end = min(start + max_bytes, len(encoded))
        # Step back off UTF-8 continuation bytes so the cut is on a character boundary.
        while end < len(encoded) and end > start and (encoded[end] & 0xC0) == 0x80:
            end -= 1
        if end == start:  # pathological max_bytes < char width
            end = min(start + max_bytes, len(encoded))
        out.append(encoded[start:end].decode("utf-8", errors="replace"))
        start = end
    return out


class OutputBatcher:
    """Collects output and sends it as frames: at most ``1/interval`` per second, <= ``max_bytes`` each."""

    def __init__(
        self,
        job_id: str,
        send: Send,
        *,
        interval: float = 0.1,
        max_bytes: int = protocol.MAX_OUTPUT_BYTES,
        max_pending: int = MAX_PENDING_OUTPUT,
    ) -> None:
        self.job_id = job_id
        self._send = send
        self._interval = interval
        self._max_bytes = max_bytes
        self._max_pending = max_pending
        self._pending: list[tuple[str, str]] = []
        self._pending_bytes = 0
        self._dropped: dict[str, int] = {}
        self._wake = asyncio.Event()
        self._closed = False
        self.frames_sent = 0

    def push(self, stream: str, data: str) -> None:
        """Call from the event loop thread."""
        if not data or self._closed:
            return
        size = len(data.encode("utf-8"))
        if self._pending_bytes + size > self._max_pending:
            self._dropped[stream] = self._dropped.get(stream, 0) + size
            return
        if self._pending and self._pending[-1][0] == stream:
            self._pending[-1] = (stream, self._pending[-1][1] + data)
        else:
            self._pending.append((stream, data))
        self._pending_bytes += size
        self._wake.set()

    def _next_frame(self) -> tuple[str, str] | None:
        if not self._pending:
            if self._dropped:
                stream, count = next(iter(self._dropped.items()))
                del self._dropped[stream]
                return stream, f"\n[{count} bytes of output dropped]\n"
            return None
        stream, data = self._pending[0]
        pieces = chunk_text(data, self._max_bytes)
        head = pieces[0]
        rest = data[len(head):]
        if rest:
            self._pending[0] = (stream, rest)
        else:
            self._pending.pop(0)
        self._pending_bytes -= len(head.encode("utf-8"))
        return stream, head

    async def _send_one(self) -> bool:
        frame = self._next_frame()
        if frame is None:
            return False
        stream, data = frame
        try:
            await self._send(protocol.output(self.job_id, stream, data))
            self.frames_sent += 1
        except Exception as exc:  # connection gone: output is best effort
            log.debug("output frame for %s not sent: %s", self.job_id, exc)
        return True

    async def run(self) -> None:
        while True:
            await self._wake.wait()
            self._wake.clear()
            while await self._send_one():
                await asyncio.sleep(self._interval)

    async def flush(self) -> None:
        self._closed = True
        first = True
        while True:
            if not first:
                await asyncio.sleep(self._interval)
            if not await self._send_one():
                return
            first = False


class JobContext:
    """What a handler gets: its id, a thread-safe ``emit`` and cancel plumbing."""

    def __init__(self, job_id: str, action: str, loop: asyncio.AbstractEventLoop, batcher: OutputBatcher) -> None:
        self.job_id = job_id
        self.action = action
        self.loop = loop
        self.batcher = batcher
        self.cancelled = threading.Event()
        self._hooks: list[Callable[[], None]] = []
        self._hooks_lock = threading.Lock()

    def emit(self, stream: str, data: str) -> None:
        """Queue output; safe from any thread."""
        if stream not in protocol.OUTPUT_STREAMS:
            stream = "stdout"
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is self.loop:
            self.batcher.push(stream, data)
        else:
            try:
                self.loop.call_soon_threadsafe(self.batcher.push, stream, data)
            except RuntimeError:  # loop closed
                pass

    def on_cancel(self, hook: Callable[[], None]) -> None:
        """Run ``hook`` (from the loop thread) when the job is cancelled or times out."""
        with self._hooks_lock:
            run_now = self.cancelled.is_set()
            if not run_now:
                self._hooks.append(hook)
        if run_now:
            hook()

    def check_cancelled(self) -> None:
        if self.cancelled.is_set():
            raise ActionError("cancelled", "cancelled")

    def trigger_cancel(self) -> None:
        with self._hooks_lock:
            self.cancelled.set()
            hooks, self._hooks = self._hooks, []
        for hook in hooks:
            try:
                hook()
            except Exception:
                log.exception("cancel hook failed for job %s", self.job_id)


@dataclass
class Job:
    ctx: JobContext
    task: asyncio.Task[None] | None = None
    cancel_reason: str | None = None  # "cancelled" or "timeout"
    finishing: bool = False  # the reply is being sent: cancelling the task now would lose it
    started: float = field(default_factory=time.monotonic)


class Dispatcher:
    def __init__(self, actions: dict[str, ActionSpec], send: Send, *, max_jobs: int = 16, output_interval: float = 0.1) -> None:
        self.actions = actions
        self._send = send
        self._max_jobs = max_jobs
        self._interval = output_interval
        self.jobs: dict[str, Job] = {}

    @property
    def capabilities(self) -> list[str]:
        return sorted(self.actions)

    async def _reply(self, msg: dict[str, Any]) -> None:
        try:
            await self._send(msg)
        except Exception as exc:
            log.info("result for %s not sent (connection gone): %s", msg.get("id"), exc)

    async def handle_request(self, msg: dict[str, Any]) -> None:
        """Validate a ``request`` frame and start its job (returns at once)."""
        job_id = msg.get("id")
        if not isinstance(job_id, str) or not job_id or len(job_id) > 200:
            log.warning("request without a usable id ignored")
            return
        action = msg.get("action")
        params = msg.get("params")
        if params is None:
            params = {}
        if job_id in self.jobs:
            await self._reply(protocol.result_error(job_id, "bad_params", "duplicate job id"))
            return
        spec = self.actions.get(action) if isinstance(action, str) else None
        if spec is None:
            await self._reply(protocol.result_error(job_id, "unknown_action", f"unknown action: {action!r}"))
            return
        if not isinstance(params, dict):
            await self._reply(protocol.result_error(job_id, "bad_params", "'params' must be an object"))
            return
        if len(self.jobs) >= self._max_jobs:
            await self._reply(protocol.result_error(job_id, "failed", "too many concurrent jobs"))
            return
        try:
            clean = spec.validate(params) if spec.validate else params
        except ActionError as exc:
            await self._reply(protocol.result_error(job_id, exc.code, exc.message))
            return
        loop = asyncio.get_running_loop()
        batcher = OutputBatcher(job_id, self._send, interval=self._interval)
        job = Job(JobContext(job_id, spec.name, loop, batcher))
        self.jobs[job_id] = job
        log.info("job %s: %s started", job_id, spec.name)
        job.task = asyncio.create_task(self._execute(job, spec, clean), name=f"job-{job_id}")

    async def _execute(self, job: Job, spec: ActionSpec, params: dict[str, Any]) -> None:
        ctx = job.ctx
        batch_task = asyncio.create_task(ctx.batcher.run())
        timeout = spec.timeout_for(params)
        reply: dict[str, Any]
        try:
            try:
                async with asyncio.timeout(timeout):
                    result = await spec.handler(ctx, params)
                if ctx.cancelled.is_set() and job.cancel_reason:
                    raise ActionError(job.cancel_reason, job.cancel_reason)
                reply = protocol.result_ok(ctx.job_id, result if isinstance(result, dict) else {"value": result})
            except TimeoutError:
                job.cancel_reason = "timeout"
                ctx.trigger_cancel()
                reply = protocol.result_error(ctx.job_id, "timeout", f"{spec.name} took longer than {timeout:.0f} s")
            except asyncio.CancelledError:
                task = asyncio.current_task()
                if task is not None:
                    task.uncancel()
                reason = job.cancel_reason or "cancelled"
                reply = protocol.result_error(ctx.job_id, reason, "cancelled" if reason == "cancelled" else reason)
            except ActionError as exc:
                code = job.cancel_reason if (exc.code == "cancelled" and job.cancel_reason) else exc.code
                reply = protocol.result_error(ctx.job_id, code, exc.message, exc.extra)
            except Exception as exc:
                log.exception("job %s (%s) failed", ctx.job_id, spec.name)
                reply = protocol.result_error(ctx.job_id, "failed", (str(exc) or type(exc).__name__)[:500])
            job.finishing = True
            await ctx.batcher.flush()
        finally:
            batch_task.cancel()
            self.jobs.pop(ctx.job_id, None)
        reply = self._fit(reply)
        log.info(
            "job %s: %s %s in %.1f s",
            ctx.job_id,
            spec.name,
            "ok" if reply.get("ok") else reply["error"]["code"],
            time.monotonic() - job.started,
        )
        await self._reply(reply)

    @staticmethod
    def _fit(reply: dict[str, Any]) -> dict[str, Any]:
        if len(protocol.encode(reply).encode("utf-8")) <= protocol.MAX_FRAME_BYTES:
            return reply
        return protocol.result_error(reply["id"], "failed", "result larger than 1 MB")

    def cancel(self, job_id: str, reason: str = "cancelled") -> bool:
        job = self.jobs.get(job_id)
        if job is None:
            return False
        if job.cancel_reason is None:
            job.cancel_reason = reason
        log.info("job %s: %s", job_id, reason)
        job.ctx.trigger_cancel()
        if job.task is not None and not job.task.done() and not job.finishing:
            job.task.cancel()
        return True

    async def cancel_all(self, reason: str = "cancelled") -> None:
        tasks = [j.task for j in self.jobs.values() if j.task is not None]
        for job_id in list(self.jobs):
            self.cancel(job_id, reason)
        if tasks:
            await asyncio.wait(tasks, timeout=10)

    async def wait_idle(self, timeout: float = 10) -> None:
        tasks = [j.task for j in self.jobs.values() if j.task is not None]
        if tasks:
            await asyncio.wait(tasks, timeout=timeout)
