"""WebSocket client: connect, hello, serve requests, reconnect with backoff (contract §2.3, §3)."""

from __future__ import annotations

import asyncio
import logging
import random
import ssl
import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed, InvalidHandshake, InvalidStatus

from . import __version__, protocol
from .config import Config, ws_url
from .dispatcher import Dispatcher
from .events import EVENTS_FEATURE, EventQueue
from .history_manager import HISTORY_FEATURE

log = logging.getLogger(__name__)

PING_INTERVAL_S = 20
REJECTED_BACKOFF_S = 300  # 4401 / 401: the agent was revoked or its secret is wrong
HELLO_MIN_INTERVAL_S = 60
HELLO_CHECK_INTERVAL_S = 15
CLOSE_UNAUTHORIZED = 4401
CLOSE_REPLACED = 4409


@dataclass
class Backoff:
    """1 s -> 60 s, doubling, +-20 % jitter."""

    base: float = 1.0
    cap: float = 60.0
    jitter: float = 0.2
    attempt: int = 0
    rng: Callable[[], float] = field(default=random.random)

    def next(self) -> float:
        delay = min(self.cap, self.base * (2 ** self.attempt))
        self.attempt += 1
        spread = delay * self.jitter
        return max(0.1, delay - spread + 2 * spread * self.rng())

    def reset(self) -> None:
        self.attempt = 0


@dataclass
class HelloThrottle:
    """Re-send ``hello`` when the console user or IPs change, at most once per ``min_interval``."""

    min_interval: float = HELLO_MIN_INTERVAL_S
    last_state: Any = None
    last_sent: float = float("-inf")

    def sent(self, state: Any, now: float) -> None:
        self.last_state = state
        self.last_sent = now

    def due(self, state: Any, now: float) -> bool:
        return state != self.last_state and now - self.last_sent >= self.min_interval


def ssl_context(cfg: Config) -> ssl.SSLContext | None:
    if not cfg.server_url.startswith("https://"):
        return None
    ctx = ssl.create_default_context()
    if not cfg.verify_tls:
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    return ctx


def rejected(exc: BaseException) -> bool:
    """True when the server refused our credentials (handshake 401/403 or close 4401)."""
    if isinstance(exc, InvalidStatus):
        return exc.response.status_code in (401, 403)
    if isinstance(exc, ConnectionClosed):
        return exc.rcvd is not None and exc.rcvd.code == CLOSE_UNAUTHORIZED
    return False


class AgentConnection:
    def __init__(
        self,
        cfg: Config,
        dispatcher_factory: Callable[[Callable[[dict[str, Any]], Awaitable[None]]], Dispatcher],
        hello_info: Callable[[list[str]], dict[str, Any]],
        dynamic_state: Callable[[], Any],
        *,
        backoff: Backoff | None = None,
        sleep: Callable[[float], Awaitable[None]] | None = None,
        url: str | None = None,
        on_config: Callable[[dict[str, Any]], None] | None = None,
        events: EventQueue | None = None,
    ) -> None:
        self.cfg = cfg
        self.url = url or ws_url(cfg.server_url)
        self.dispatcher = dispatcher_factory(self.send)
        self._hello_info = hello_info
        self._dynamic_state = dynamic_state
        self._on_config = on_config
        self.backoff = backoff or Backoff()
        self._sleep = sleep
        self._ws: ClientConnection | None = None
        self._stop = asyncio.Event()
        self.throttle = HelloThrottle()
        self.connected = asyncio.Event()
        self.restart_requested = False
        # For the tray's About box (tray_manager): the name the server gave us, since when we are connected, and
        # why the last attempt failed. Never holds credentials.
        self.agent_name: str | None = None
        self.connected_since: float | None = None
        self.last_error: str | None = None
        # Events (§3.7): queued until the backend acks them; sent only when this connection's welcome says the
        # backend takes them. `_events_sent` = ids already sent on this connection (resent after a reconnect).
        self.events = events if events is not None else EventQueue(None)
        self.events_supported = False
        self._events_sent: set[str] = set()
        self._event_acked = asyncio.Event()
        self._bg: set[asyncio.Task[None]] = set()
        # Terminal history (§16): a HistoryManager, set by agent.py, owns the queue/sending; the connection only
        # tells it when a history-capable welcome arrives and routes `history_ack` to it.
        self.history_manager: Any = None
        self.history_supported = False

    # --- sending -----------------------------------------------------------------------------------------
    async def send(self, msg: dict[str, Any]) -> None:
        ws = self._ws
        if ws is None:
            raise ConnectionError("not connected")
        await ws.send(protocol.encode(msg))

    # --- events (§3.7) -------------------------------------------------------------------------------------
    def report_event(self, event: dict[str, Any]) -> None:
        """Queue an event (kept on disk until acked) and send it now if the connection takes events."""
        self.events.add(event)
        log.info("event %s queued (%s)", event.get("kind"), event.get("outcome"))
        if self._ws is not None and self.events_supported:
            task = asyncio.get_running_loop().create_task(self._flush_events_quietly())
            self._bg.add(task)
            task.add_done_callback(self._bg.discard)

    async def flush_events(self) -> int:
        """Send every queued event not yet sent on this connection. Returns how many were sent."""
        if self._ws is None or not self.events_supported:
            return 0
        sent = 0
        for event in self.events.pending():
            eid = event.get("event_id")
            if eid in self._events_sent:
                continue
            await self.send(event)
            self._events_sent.add(eid)
            sent += 1
        return sent

    async def _flush_events_quietly(self) -> None:
        try:
            await self.flush_events()
        except Exception as exc:
            log.debug("events not sent: %s", exc)

    async def wait_event_acked(self, event_id: str, timeout: float) -> bool:
        """Wait (at most ``timeout`` s) until the backend acked ``event_id``. Used before a restart."""
        loop = asyncio.get_running_loop()
        end = loop.time() + timeout
        while event_id in self.events:
            left = end - loop.time()
            if left <= 0:
                return False
            self._event_acked.clear()
            try:
                await asyncio.wait_for(self._event_acked.wait(), timeout=min(left, 0.25))
            except TimeoutError:
                pass
        return True

    async def send_hello(self) -> None:
        info = await asyncio.to_thread(self._hello_info, self.dispatcher.capabilities)
        await self.send(protocol.hello(info))
        state = (info.get("current_user"), tuple(info.get("ips") or ()))
        self.throttle.sent(state, time.monotonic())

    # --- lifecycle ---------------------------------------------------------------------------------------
    def stop(self) -> None:
        self._stop.set()

    async def _wait_or_stop(self, delay: float) -> None:
        if self._sleep is not None:
            await self._sleep(delay)
            return
        try:
            await asyncio.wait_for(self._stop.wait(), timeout=delay)
        except TimeoutError:
            pass

    async def run_forever(self) -> None:
        while not self._stop.is_set():
            delay = await self.connect_once()
            if self._stop.is_set():
                break
            log.info("reconnecting in %.1f s", delay)
            await self._wait_or_stop(delay)

    async def connect_once(self) -> float:
        """One connection; returns how long to wait before the next attempt."""
        headers = {"Authorization": self.cfg.bearer()}
        opened: float | None = None
        try:
            async with connect(
                self.url,
                additional_headers=headers,
                user_agent_header=f"lpve-agent/{__version__}",
                ssl=ssl_context(self.cfg),
                ping_interval=PING_INTERVAL_S,
                ping_timeout=PING_INTERVAL_S,
                open_timeout=15,
                close_timeout=5,
                max_size=protocol.MAX_FRAME_BYTES,
                proxy=None,
            ) as ws:
                self._ws = ws
                opened = time.monotonic()
                log.info("connected to %s", self.url)
                await self.send_hello()
                self.connected.set()
                self.connected_since = time.time()
                self.last_error = None
                await self._serve(ws)
                code = ws.close_code
                if code == CLOSE_UNAUTHORIZED:
                    log.error("credentials rejected (close 4401): agent revoked or disabled")
                    self.last_error = "the server rejected this agent (revoked or disabled)"
                    return REJECTED_BACKOFF_S
                if code == CLOSE_REPLACED:
                    log.warning("connection replaced by another one for this agent id (4409)")
                log.info("connection closed (code %s)", code)
                self.last_error = f"connection closed (code {code})"
        except (InvalidStatus, ConnectionClosed) as exc:
            if rejected(exc):
                log.error("credentials rejected by the server: agent revoked or secret wrong")
                self.last_error = "the server rejected this agent (revoked or disabled)"
                return REJECTED_BACKOFF_S
            log.warning("connection failed: %s", exc)
            self.last_error = "connection failed"
        except (OSError, InvalidHandshake, TimeoutError) as exc:
            log.warning("cannot connect to %s: %s", self.url, exc or type(exc).__name__)
            self.last_error = "cannot reach the server"
        finally:
            self._ws = None
            self.events_supported = False
            self._events_sent.clear()
            self.history_supported = False
            self.connected.clear()
            self.connected_since = None
            await self.dispatcher.cancel_all("cancelled")
        if opened is not None and time.monotonic() - opened > 60:
            self.backoff.reset()  # it was a healthy connection: start the backoff from 1 s again
        return self.backoff.next()

    async def _serve(self, ws: ClientConnection) -> None:
        hello_task = asyncio.create_task(self._hello_watch())
        recv_task = asyncio.create_task(self._receive(ws))
        stop_task = asyncio.create_task(self._stop.wait())
        try:
            done, _ = await asyncio.wait({recv_task, stop_task}, return_when=asyncio.FIRST_COMPLETED)
            if stop_task in done:
                await self.dispatcher.cancel_all("cancelled")
                await ws.close(1001, "agent stopping")
            elif recv_task.exception() is not None:
                raise recv_task.exception()  # type: ignore[misc]
        finally:
            for task in (hello_task, recv_task, stop_task):
                task.cancel()
            await asyncio.gather(hello_task, recv_task, stop_task, return_exceptions=True)

    async def _receive(self, ws: ClientConnection) -> None:
        async for raw in ws:
            msg = protocol.decode(raw)
            if msg is None:
                log.debug("ignored a frame that is not a JSON message")
                continue
            kind = msg["type"]
            if kind == "request":
                await self.dispatcher.handle_request(msg)
            elif kind == "cancel":
                job_id = msg.get("id")
                if isinstance(job_id, str):
                    self.dispatcher.cancel(job_id)
            elif kind == "welcome":
                self.backoff.reset()
                name = msg.get("name")
                self.agent_name = name if isinstance(name, str) and name else None
                log.info("welcome: agent %s (%s)", msg.get("agent_id"), msg.get("name"))
                features = msg.get("features")
                self.events_supported = isinstance(features, list) and EVENTS_FEATURE in features
                if self.events_supported and len(self.events):
                    await self._flush_events_quietly()  # queued while offline, or before the last restart
                self.history_supported = isinstance(features, list) and HISTORY_FEATURE in features
                if self.history_supported and self.history_manager is not None:
                    self.history_manager.on_connected()
            elif kind == "event_ack":
                if self.events.ack(msg.get("event_id")):
                    log.info("event %s acknowledged", msg.get("event_id"))
                self._event_acked.set()
            elif kind == "history_ack":
                if self.history_manager is not None:
                    self.history_manager.ack(msg.get("batch_id"))
            elif kind == "config":
                if self._on_config is not None:
                    cfg = msg.get("config")
                    try:
                        self._on_config(cfg if isinstance(cfg, dict) else {})
                    except Exception:
                        log.exception("applying pushed config failed")
            # Unknown types are ignored (§3.2).

    async def _hello_watch(self) -> None:
        while True:
            await asyncio.sleep(HELLO_CHECK_INTERVAL_S)
            try:
                user, ips = await asyncio.to_thread(self._dynamic_state)
            except Exception as exc:
                log.debug("state check failed: %s", exc)
                continue
            if self.throttle.due((user, tuple(ips)), time.monotonic()):
                log.info("console user or IPs changed: sending hello")
                try:
                    await self.send_hello()
                except Exception as exc:
                    log.debug("hello not sent: %s", exc)
