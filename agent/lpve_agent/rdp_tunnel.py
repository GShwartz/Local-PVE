"""Remote desktop tunnel (agent 2.6.0, design §6.2 / §16.4.2): WebSocket ⇄ loopback TCP to the RDP service.

``rdp.tunnel {session_id, token}``: recheck the sessions, connect ``127.0.0.1:<registry port>``, dial
``WS /ws/agent/tunnel/{session_id}`` on the agent's own server with its Bearer credentials and the single-use token,
wait for ``{"type":"paired"}``, then pipe bytes both ways. The job ends at pairing; the tunnel lives on as a task of
the ``TunnelManager`` until either side closes, the 8 h 5 min cap, or the service stops.

The bytes are RDP's own TLS records (the gateway terminates RDP's TLS), so this module never looks inside them and
never logs them, nor the token.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
import weakref
from typing import Any, Awaitable, Callable

from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed, InvalidHandshake, InvalidStatus

from . import __version__, rdp_pure
from .config import Config
from .protocol import ActionError

log = logging.getLogger(__name__)

LOOPBACK = "127.0.0.1"
MAX_TUNNELS = 2
TCP_CONNECT_TIMEOUT_S = 5.0
WS_OPEN_TIMEOUT_S = 10.0
PAIRED_TIMEOUT_S = 10.0
READ_CHUNK = 64 * 1024
MAX_FRAME = 1_048_576
MAX_DURATION_S = 8 * 3600 + 5 * 60  # the backend closes at 8 h; this is the agent's hard cap
PING_S = 30
CLOSE_WAIT_S = 10.0

CLOSE_NORMAL = 1000
CLOSE_GOING_AWAY = 1001
CLOSE_UNSUPPORTED = 1003

SessionsProvider = Callable[[], list[dict[str, Any]]]
PortProvider = Callable[[], Any]
TcpConnect = Callable[[str, int], Awaitable[tuple[asyncio.StreamReader, asyncio.StreamWriter]]]

# Every manager, so the service can close all tunnels on stop without holding a reference (agent.py).
_MANAGERS: "weakref.WeakSet[TunnelManager]" = weakref.WeakSet()


def _ssl_context(cfg: Config):
    from .connection import ssl_context

    return ssl_context(cfg)


def _close_code(exc: BaseException) -> int | None:
    if isinstance(exc, ConnectionClosed):
        frame = exc.rcvd or exc.sent
        return frame.code if frame is not None else None
    return None


def _is_paired(message: Any) -> bool:
    if not isinstance(message, str):
        return False
    try:
        data = json.loads(message)
    except ValueError:
        return False
    return isinstance(data, dict) and data.get("type") == "paired"


async def _close_writer(writer: asyncio.StreamWriter) -> None:
    with contextlib.suppress(Exception):
        writer.close()
    with contextlib.suppress(Exception):
        await asyncio.wait_for(writer.wait_closed(), 5)


async def _close_ws(ws: ClientConnection, code: int, reason: str) -> None:
    with contextlib.suppress(Exception):
        await asyncio.wait_for(ws.close(code, reason), CLOSE_WAIT_S)


class Tunnel:
    """One paired tunnel: relays until either side closes, the duration cap, or ``stop()``."""

    def __init__(
        self,
        session_id: str,
        port: int,
        ws: ClientConnection,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        *,
        max_duration_s: float = MAX_DURATION_S,
    ) -> None:
        self.session_id = session_id
        self.port = port
        self.ws = ws
        self.reader = reader
        self.writer = writer
        self.max_duration_s = max_duration_s
        self.bytes_to_target = 0  # WS → TCP
        self.bytes_from_target = 0  # TCP → WS
        self.started = time.monotonic()
        self.close_code: int | None = None
        self.close_reason = ""
        self.task: asyncio.Task[None] | None = None
        self._stop = asyncio.Event()
        self._stop_with: tuple[int, str] = (CLOSE_GOING_AWAY, "agent stopping")

    def stop(self, code: int = CLOSE_GOING_AWAY, reason: str = "agent stopping") -> None:
        self._stop_with = (code, reason)
        self._stop.set()

    async def _tcp_to_ws(self) -> str:
        while True:
            try:
                data = await self.reader.read(READ_CHUNK)
            except OSError:
                return "target"
            if not data:
                return "target"
            try:
                await self.ws.send(data)  # waits for the drain: back-pressure before the next read
            except ConnectionClosed:
                return "ws"
            self.bytes_from_target += len(data)

    async def _ws_to_tcp(self) -> str:
        while True:
            try:
                message = await self.ws.recv()
            except ConnectionClosed:
                return "ws"
            if isinstance(message, str):
                return "text"
            try:
                self.writer.write(message)
                await self.writer.drain()  # back-pressure before the next frame
            except (OSError, RuntimeError):
                return "target"
            self.bytes_to_target += len(message)

    async def run(self) -> None:
        down = asyncio.create_task(self._tcp_to_ws(), name=f"rdp-down-{rdp_pure.short_id(self.session_id)}")
        up = asyncio.create_task(self._ws_to_tcp(), name=f"rdp-up-{rdp_pure.short_id(self.session_id)}")
        stop = asyncio.create_task(self._stop.wait())
        cap = asyncio.create_task(asyncio.sleep(self.max_duration_s))
        tasks = {down, up, stop, cap}
        try:
            done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        code: int | None
        if stop in done:
            code, reason = self._stop_with
        elif cap in done:
            code, reason = CLOSE_NORMAL, "max duration"
        else:
            ended = down if down in done else up
            why = ended.result() if not ended.cancelled() and ended.exception() is None else "target"
            if why == "text":
                code, reason = CLOSE_UNSUPPORTED, "text frame"
            elif why == "ws":
                code, reason = None, ""  # the backend closed: shut the TCP side down
            else:
                code, reason = CLOSE_NORMAL, "target closed"
        await _close_writer(self.writer)
        if code is not None:
            await _close_ws(self.ws, code, reason)
            self.close_code, self.close_reason = code, reason
        else:
            await _close_ws(self.ws, CLOSE_NORMAL, "")  # completes the closing handshake if it is still going
            self.close_code = self.ws.close_code
            self.close_reason = self.ws.close_reason or ""
        log.info(
            "rdp tunnel %s closed: %d bytes to the target, %d bytes from it, %.1f s, close code %s",
            rdp_pure.short_id(self.session_id),
            self.bytes_to_target,
            self.bytes_from_target,
            time.monotonic() - self.started,
            self.close_code,
        )


class TunnelManager:
    """At most ``max_tunnels`` tunnels (opening ones count). ``open()`` returns the RDP port once paired."""

    def __init__(
        self,
        cfg: Config,
        sessions: SessionsProvider,
        port: PortProvider,
        *,
        max_tunnels: int = MAX_TUNNELS,
        tcp_connect: TcpConnect | None = None,
        tcp_timeout_s: float = TCP_CONNECT_TIMEOUT_S,
        open_timeout_s: float = WS_OPEN_TIMEOUT_S,
        paired_timeout_s: float = PAIRED_TIMEOUT_S,
        max_duration_s: float = MAX_DURATION_S,
    ) -> None:
        self.cfg = cfg
        self._sessions = sessions
        self._port = port
        self.max_tunnels = max_tunnels
        self._tcp_connect = tcp_connect or asyncio.open_connection
        self.tcp_timeout_s = tcp_timeout_s
        self.open_timeout_s = open_timeout_s
        self.paired_timeout_s = paired_timeout_s
        self.max_duration_s = max_duration_s
        self.tunnels: set[Tunnel] = set()
        self._opening = 0
        self._closed = False
        _MANAGERS.add(self)

    @property
    def in_use(self) -> int:
        return len(self.tunnels) + self._opening

    async def open(self, session_id: str, token: str) -> int:
        """Steps 3–7 of §16.4.2. Raises ``ActionError`` (busy, session_active, unreachable, tunnel_refused,
        failed); a cancel closes whatever is open and propagates."""
        if self._closed:
            raise ActionError("failed", "the agent is stopping")
        try:
            url = rdp_pure.tunnel_url(self.cfg.server_url, session_id)  # validated again: never another host
        except ValueError as exc:
            raise ActionError("bad_params", f"bad tunnel: {exc}") from None
        if self.in_use >= self.max_tunnels:
            raise ActionError("busy", f"{self.max_tunnels} Remote Desktop tunnels are already open")
        self._opening += 1
        writer: asyncio.StreamWriter | None = None
        ws: ClientConnection | None = None
        try:
            # 4. The last-moment session check (D3): an Active session that isn't ours blocks.
            try:
                sessions = await asyncio.to_thread(self._sessions)
            except Exception as exc:
                raise ActionError("failed", f"could not check the signed-in sessions: {exc}") from None
            blocking = rdp_pure.blocking_sessions(sessions or [])
            if blocking:
                raise ActionError("session_active", rdp_pure.session_active_message(blocking), {"sessions": blocking})

            # 5. Loopback only, the registry port.
            port = rdp_pure.valid_port(await asyncio.to_thread(self._port))
            try:
                reader, writer = await asyncio.wait_for(self._tcp_connect(LOOPBACK, port), self.tcp_timeout_s)
            except (OSError, TimeoutError):
                raise ActionError("unreachable", rdp_pure.unreachable_message(port)) from None

            # 6. The tunnel socket on our own server, then the backend's {"type":"paired"}.
            headers = {"Authorization": self.cfg.bearer(), "X-LPVE-Tunnel": token}
            try:
                ws = await connect(
                    url,
                    additional_headers=headers,
                    ssl=_ssl_context(self.cfg),
                    compression=None,
                    max_size=MAX_FRAME,
                    open_timeout=self.open_timeout_s,
                    ping_interval=PING_S,
                    ping_timeout=PING_S,
                    proxy=None,
                    user_agent_header=f"lpve-agent/{__version__}",
                )
            except InvalidStatus as exc:
                raise ActionError(
                    "tunnel_refused", f"the backend refused the tunnel (HTTP {exc.response.status_code})"
                ) from None
            except (OSError, InvalidHandshake, TimeoutError) as exc:
                raise ActionError(
                    "tunnel_refused", f"could not open the tunnel socket: {exc or type(exc).__name__}"
                ) from None
            try:
                first = await asyncio.wait_for(ws.recv(), self.paired_timeout_s)
            except TimeoutError:
                raise ActionError(
                    "tunnel_refused", f"the backend didn't pair the tunnel within {self.paired_timeout_s:g} s"
                ) from None
            except ConnectionClosed as exc:
                raise ActionError(
                    "tunnel_refused", f"the backend closed the tunnel (close code {_close_code(exc)})"
                ) from None
            if not _is_paired(first):
                raise ActionError("tunnel_refused", "the backend's first tunnel frame was not 'paired'")

            # 7. Paired: the manager owns both sockets from here on.
            tunnel = Tunnel(session_id, port, ws, reader, writer, max_duration_s=self.max_duration_s)
            self.tunnels.add(tunnel)
            tunnel.task = asyncio.create_task(self._run(tunnel), name=f"rdp-tunnel-{rdp_pure.short_id(session_id)}")
            ws = writer = None  # handed over
            log.info("rdp tunnel %s open: 127.0.0.1:%d", rdp_pure.short_id(session_id), port)
            return port
        finally:
            self._opening -= 1
            if ws is not None:
                await _close_ws(ws, CLOSE_NORMAL, "cancelled")
            if writer is not None:
                await _close_writer(writer)

    async def _run(self, tunnel: Tunnel) -> None:
        try:
            await tunnel.run()
        except Exception:
            log.exception("rdp tunnel %s failed", rdp_pure.short_id(tunnel.session_id))
        finally:
            self.tunnels.discard(tunnel)

    async def close(self, tunnel: Tunnel, code: int = CLOSE_NORMAL, reason: str = "cancelled") -> None:
        tunnel.stop(code, reason)
        if tunnel.task is not None:
            await asyncio.wait({tunnel.task}, timeout=CLOSE_WAIT_S + 5)

    async def close_all(self, code: int = CLOSE_GOING_AWAY, reason: str = "agent stopping") -> None:
        """Service stop: close every tunnel (WS 1001) and refuse new ones."""
        self._closed = True
        tasks = []
        for tunnel in list(self.tunnels):
            tunnel.stop(code, reason)
            if tunnel.task is not None:
                tasks.append(tunnel.task)
        if tasks:
            await asyncio.wait(tasks, timeout=CLOSE_WAIT_S + 5)

    def find(self, session_id: str) -> Tunnel | None:
        for tunnel in self.tunnels:
            if tunnel.session_id == session_id:
                return tunnel
        return None


async def close_all_tunnels() -> None:
    """Close the tunnels of every manager (agent shutdown)."""
    managers = list(_MANAGERS)
    if managers:
        await asyncio.gather(*(m.close_all() for m in managers), return_exceptions=True)
