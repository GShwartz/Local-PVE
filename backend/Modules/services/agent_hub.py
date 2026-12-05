"""
In-memory hub for connected Local-PVE agents (docs/AGENTS_DESIGN.md §3.2-§3.5, §4.3).

- One live socket per agent id: a new connection closes the old one with 4409.
- Jobs: a `request` frame per job, `output` frames buffered (2 MB cap), one `result` ends it.
  Each job has a deadline (§3.4); past it the job ends with `timeout` and the agent gets `cancel`.
- Ended jobs are kept 15 min, then dropped (lazily, on the next hub call).
- Liveness: uvicorn answers the agent's WebSocket pings itself, so the app never sees them.
  `watch()` therefore sends an internal `ping` request after 45 s without a frame, and closes the
  socket after 75 s. An agent counts as online while connected and heard from in the last 60 s.

Single process assumed (uvicorn, one worker). Everything runs on the event loop; sockets are
anything with `async send_text(str)` and `async close(code, reason)` (Starlette's WebSocket).
"""
from __future__ import annotations

import asyncio
import json
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from Modules.services.agents_pure import OutputBuffer, action_deadline_s

ONLINE_WINDOW_S = 60.0
PROBE_AFTER_S = 45.0
DROP_AFTER_S = 75.0
WATCH_INTERVAL_S = 5.0
JOB_RETENTION_S = 15 * 60.0
MAX_ENDED_JOBS = 1000

JOB_STATUSES = ("running", "ok", "error", "cancelled", "timeout")


def _now() -> datetime:
    return datetime.now(timezone.utc)


class AgentOffline(Exception):
    pass


class AgentConnection:
    def __init__(self, agent_id: str, ws: Any, hello: Dict[str, Any]):
        self.agent_id = agent_id
        self.ws = ws
        self.hello = hello
        self.connected_since = _now()
        self.last_seen = self.connected_since
        self.last_frame = time.monotonic()
        self.probe_sent = False
        self.closed = False
        self._send_lock = asyncio.Lock()

    def touch(self) -> None:
        self.last_frame = time.monotonic()
        self.last_seen = _now()
        self.probe_sent = False

    def silent_for(self) -> float:
        return time.monotonic() - self.last_frame

    async def send(self, msg: Dict[str, Any]) -> None:
        if self.closed:
            raise AgentOffline(self.agent_id)
        async with self._send_lock:
            await self.ws.send_text(json.dumps(msg, separators=(",", ":")))

    async def close(self, code: int, reason: str = "") -> None:
        if self.closed:
            return
        self.closed = True
        try:
            await self.ws.close(code=code, reason=reason)
        except Exception:
            pass


class Job:
    def __init__(self, agent_id: str, action: str, params: Dict[str, Any], requested_by: Optional[str],
                 conn: AgentConnection, deadline_s: float):
        self.id = str(uuid.uuid4())
        self.agent_id = agent_id
        self.action = action
        self.params = params
        self.requested_by = requested_by
        self.conn = conn
        self.deadline_s = deadline_s
        self.status = "running"
        self.output = OutputBuffer()
        self.result: Any = None
        self.error: Optional[Dict[str, Any]] = None
        self.started_at = _now()
        self.ended_at: Optional[datetime] = None
        self.ended_mono: Optional[float] = None
        self.done = asyncio.Event()
        self.timer: Optional[asyncio.TimerHandle] = None

    @property
    def running(self) -> bool:
        return self.status == "running"

    def finish(self, status: str, result: Any = None, error: Optional[Dict[str, Any]] = None) -> bool:
        if not self.running:
            return False
        self.status = status
        self.result = result
        self.error = error
        self.ended_at = _now()
        self.ended_mono = time.monotonic()
        if self.timer:
            self.timer.cancel()
            self.timer = None
        self.done.set()
        return True

    def to_dict(self, since: int = 0) -> Dict[str, Any]:
        out: Dict[str, Any] = {
            "job_id": self.id,
            "agent_id": self.agent_id,
            "action": self.action,
            "status": self.status,
            "output": self.output.since(since),
            "truncated": self.output.truncated,
            "started_at": self.started_at,
        }
        if self.result is not None:
            out["result"] = self.result
        if self.error is not None:
            out["error"] = self.error
        if self.ended_at is not None:
            out["ended_at"] = self.ended_at
        return out


class AgentHub:
    def __init__(self) -> None:
        self.connections: Dict[str, AgentConnection] = {}
        self.jobs: Dict[str, Job] = {}
        self._probes: set = set()

    # ── connections ──────────────────────────────────────────────────────────

    async def register(self, agent_id: str, ws: Any, hello: Dict[str, Any]) -> AgentConnection:
        old = self.connections.get(agent_id)
        conn = AgentConnection(agent_id, ws, hello)
        self.connections[agent_id] = conn
        if old is not None and old is not conn:
            self._fail_jobs_of(old, "agent reconnected")
            await old.close(4409, "replaced by a newer connection")
        return conn

    async def unregister(self, conn: AgentConnection) -> None:
        conn.closed = True
        if self.connections.get(conn.agent_id) is conn:
            del self.connections[conn.agent_id]
        self._fail_jobs_of(conn, "agent disconnected")

    async def disconnect(self, agent_id: str, code: int, reason: str = "") -> bool:
        conn = self.connections.get(agent_id)
        if conn is None:
            return False
        await conn.close(code, reason)
        await self.unregister(conn)
        return True

    def update_hello(self, conn: AgentConnection, hello: Dict[str, Any]) -> None:
        conn.hello = hello

    async def push_config(self, agent_id: str, config: Dict[str, Any]) -> bool:
        """Send the per-agent config to a live agent (best effort)."""
        conn = self.connections.get(agent_id)
        if conn is None or conn.closed:
            return False
        try:
            await conn.send({"type": "config", "config": config})
            return True
        except Exception:
            return False

    def connection(self, agent_id: str) -> Optional[AgentConnection]:
        return self.connections.get(agent_id)

    def is_online(self, agent_id: str) -> bool:
        conn = self.connections.get(agent_id)
        return bool(conn and not conn.closed and conn.silent_for() < ONLINE_WINDOW_S)

    def presence(self, agent_id: str) -> Dict[str, Any]:
        conn = self.connections.get(agent_id)
        if conn is None or conn.closed:
            return {"online": False, "connected_since": None, "last_seen": None}
        return {"online": conn.silent_for() < ONLINE_WINDOW_S, "connected_since": conn.connected_since,
                "last_seen": conn.last_seen}

    async def watch(self, conn: AgentConnection) -> None:
        """Run while the connection lives: probe a quiet agent, drop a silent one."""
        while not conn.closed:
            await asyncio.sleep(WATCH_INTERVAL_S)
            if conn.closed:
                return
            silent = conn.silent_for()
            if silent >= DROP_AFTER_S:
                await conn.close(1011, "no response")
                await self.unregister(conn)
                return
            if silent >= PROBE_AFTER_S and not conn.probe_sent:
                conn.probe_sent = True
                probe_id = f"probe-{uuid.uuid4()}"
                self._probes.add(probe_id)
                try:
                    await conn.send({"type": "request", "id": probe_id, "action": "ping", "params": {}})
                except Exception:
                    pass

    # ── frames from the agent ────────────────────────────────────────────────

    def handle_frame(self, conn: AgentConnection, msg: Dict[str, Any]) -> None:
        """Route an `output` / `result` frame to its job. Unknown types and ids are ignored."""
        conn.touch()
        mtype = msg.get("type")
        job_id = msg.get("id")
        if not isinstance(job_id, str):
            return
        if job_id in self._probes:
            if mtype == "result":
                self._probes.discard(job_id)
            return
        job = self.jobs.get(job_id)
        if job is None or job.agent_id != conn.agent_id or not job.running:
            return
        if mtype == "output":
            data = msg.get("data")
            if isinstance(data, str) and data:
                job.output.append(str(msg.get("stream") or "stdout"), data)
        elif mtype == "result":
            if msg.get("ok") is True:
                job.finish("ok", result=msg.get("result"))
            else:
                err = msg.get("error") if isinstance(msg.get("error"), dict) else {}
                code = str(err.get("code") or "failed")
                error = {"code": code, "message": str(err.get("message") or code)}
                sessions = err.get("sessions")
                if isinstance(sessions, list):  # rdp.tunnel `session_active`: who blocks (≤ 20 kept)
                    error["sessions"] = [s for s in sessions[:20] if isinstance(s, dict)]
                status = code if code in ("cancelled", "timeout") else "error"
                job.finish(status, error=error)

    def fail_job(self, conn: AgentConnection, job_id: Any, code: str, message: str) -> None:
        job = self.jobs.get(job_id) if isinstance(job_id, str) else None
        if job is not None and job.agent_id == conn.agent_id:
            job.finish("error", error={"code": code, "message": message})

    def _fail_jobs_of(self, conn: AgentConnection, message: str) -> None:
        for job in self.jobs.values():
            if job.conn is conn and job.running:
                job.finish("error", error={"code": "failed", "message": message})

    # ── jobs ─────────────────────────────────────────────────────────────────

    def _purge(self) -> None:
        now = time.monotonic()
        ended = [j for j in self.jobs.values() if not j.running]
        for j in ended:
            if j.ended_mono is not None and now - j.ended_mono > JOB_RETENTION_S:
                del self.jobs[j.id]
        ended = sorted((j for j in self.jobs.values() if not j.running), key=lambda j: j.ended_mono or 0)
        for j in ended[: max(0, len(ended) - MAX_ENDED_JOBS)]:
            del self.jobs[j.id]

    async def start_job(self, agent_id: str, action: str, params: Dict[str, Any],
                        requested_by: Optional[str] = None, deadline_s: Optional[float] = None) -> Job:
        self._purge()
        conn = self.connections.get(agent_id)
        if conn is None or conn.closed or not self.is_online(agent_id):
            raise AgentOffline(agent_id)
        job = Job(agent_id, action, params, requested_by, conn,
                  deadline_s if deadline_s is not None else action_deadline_s(action, params))
        self.jobs[job.id] = job
        loop = asyncio.get_running_loop()
        job.timer = loop.call_later(job.deadline_s, lambda: asyncio.ensure_future(self._expire(job)))
        try:
            await conn.send({"type": "request", "id": job.id, "action": action, "params": params})
        except Exception:
            job.finish("error", error={"code": "failed", "message": "could not send to the agent"})
            raise AgentOffline(agent_id)
        return job

    async def _expire(self, job: Job) -> None:
        if job.finish("timeout", error={"code": "timeout",
                                        "message": f"no result within {int(job.deadline_s)} s"}):
            await self._send_cancel(job)

    async def _send_cancel(self, job: Job) -> None:
        conn = job.conn
        if conn is not None and not conn.closed:
            try:
                await conn.send({"type": "cancel", "id": job.id})
            except Exception:
                pass

    async def cancel(self, job: Job) -> bool:
        """End a running job as `cancelled` and tell the agent. False if it had already ended."""
        if not job.finish("cancelled", error={"code": "cancelled", "message": "cancelled by the user"}):
            return False
        await self._send_cancel(job)
        return True

    async def wait(self, job: Job, wait_s: float) -> None:
        if wait_s <= 0 or not job.running:
            return
        try:
            await asyncio.wait_for(job.done.wait(), timeout=wait_s)
        except asyncio.TimeoutError:
            pass

    def get_job(self, agent_id: str, job_id: str) -> Optional[Job]:
        self._purge()
        job = self.jobs.get(job_id)
        return job if job is not None and job.agent_id == agent_id else None

    def jobs_of(self, agent_id: str) -> List[Job]:
        return [j for j in self.jobs.values() if j.agent_id == agent_id]


hub = AgentHub()
