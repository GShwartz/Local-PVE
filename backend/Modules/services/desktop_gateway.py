"""
The RDCleanPath gateway for Remote Desktop in the browser (docs/REMOTE_DESKTOP_DESIGN.md §6.4, §16.3, §16.5.3).

Browser (IronRDP, WASM) ──WS /ws/desktop/{sid}──▶ here ──▶ the target's RDP service, either
- through the agent: `rdp.tunnel` job → the agent dials WS /ws/agent/tunnel/{sid} (Bearer + single-use token in
  `X-LPVE-Tunnel`) → `{"type":"paired"}` → binary frames = the RDP TLS bytes to 127.0.0.1:<RDP port> on the machine;
- or directly (VMs without an agent): TCP to one of the VM's guest-agent IPv4s, port 3389.

Per session: read the client's one request PDU (5 s, ≤ 8 KiB, no leftovers), check the single-use connect token,
write the X.224 request, read the confirm (≤ 512 bytes, TLS/NLA only), TLS (≥ 1.2, memory BIOs over whichever
byte stream), pin the leaf certificate (first use / same / mismatch → 495), send the response PDU, then relay
plaintext RDP ⇄ TLS until either side or a timer closes the session. The RDCleanPath `destination` is ignored:
the target comes from the session only.

Never logged or audited: tokens, PDU contents, screen, keystrokes, clipboard, passwords.
"""
from __future__ import annotations

import asyncio
import json
import ssl
import time
from typing import Any, Dict, List, Optional, Tuple

from Modules.services import desktop_pure as D
from Modules.services import rdcleanpath as rcp
from Modules.services.agent_hub import AgentOffline, hub
from Modules.services.agents_pure import audit_details, parse_bearer, verify_secret
from Modules.services.desktop_store import SessionClosed, audit, get_pin_store, sessions

DIRECT_PORT = D.DIRECT_PORT  # the offline check points this at its fake target


def _log():
    try:
        from main import logger
        return logger
    except Exception:  # pragma: no cover
        import logging
        return logging.getLogger("desktop")


def _now_iso() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat()


class GatewayFail(Exception):
    """A setup step failed: the close reason, a message, and what the error PDU needs."""

    def __init__(self, reason: str, message: str, *, wsa: Optional[int] = None, confirm: Optional[bytes] = None,
                 sessions_: Optional[List[Dict[str, Any]]] = None):
        super().__init__(message)
        self.reason = reason
        self.message = message
        self.wsa = wsa
        self.confirm = confirm
        self.sessions = sessions_


class StreamError(Exception):
    pass


# ═════════════════════════════════════════════════════════════════════════════
# Byte streams: the agent tunnel WebSocket or a TCP connection
# ═════════════════════════════════════════════════════════════════════════════

class ByteStream:
    def __init__(self) -> None:
        self._buf = b""
        self.eof = False

    async def _chunk(self) -> bytes:  # b"" at EOF
        raise NotImplementedError

    async def read(self) -> bytes:
        if self._buf:
            data, self._buf = self._buf, b""
            return data
        if self.eof:
            return b""
        data = await self._chunk()
        if not data:
            self.eof = True
        return data

    async def readexactly(self, n: int) -> bytes:
        while len(self._buf) < n:
            if self.eof:
                raise StreamError("the stream closed early")
            data = await self._chunk()
            if not data:
                self.eof = True
                raise StreamError("the stream closed early")
            self._buf += data
        out, self._buf = self._buf[:n], self._buf[n:]
        return out

    async def write(self, data: bytes) -> None:
        raise NotImplementedError

    async def close(self, code: int = 1000, reason: str = "") -> None:
        raise NotImplementedError


class TcpStream(ByteStream):
    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        super().__init__()
        self.r, self.w = reader, writer
        self.close_code: Optional[int] = None

    async def _chunk(self) -> bytes:
        try:
            return await self.r.read(D.READ_CHUNK)
        except (OSError, ConnectionError):
            return b""

    async def write(self, data: bytes) -> None:
        self.w.write(data)
        await self.w.drain()

    async def close(self, code: int = 1000, reason: str = "") -> None:
        try:
            self.w.close()
            await asyncio.wait_for(self.w.wait_closed(), 2)
        except Exception:
            pass


class WsStream(ByteStream):
    """The agent's tunnel socket (Starlette WebSocket). Binary frames only, ≤ 1 MiB each."""

    def __init__(self, ws: Any):
        super().__init__()
        self.ws = ws
        self.close_code: Optional[int] = None
        self.closed = False

    async def _chunk(self) -> bytes:
        try:
            msg = await self.ws.receive()
        except Exception:
            self.close_code = self.close_code or 1006
            return b""
        if msg.get("type") == "websocket.disconnect":
            self.close_code = int(msg.get("code") or 1000)
            return b""
        data = msg.get("bytes")
        if data is None:
            await self.close(1003, "binary frames only")
            raise StreamError("a text frame on the tunnel")
        if len(data) > D.FRAME_MAX:
            await self.close(1009, "frame too big")
            raise StreamError("a tunnel frame over 1 MiB")
        return data

    async def write(self, data: bytes) -> None:
        if self.closed or self.eof:
            raise StreamError("the tunnel is closed")
        for i in range(0, len(data), D.READ_CHUNK):
            await self.ws.send_bytes(data[i:i + D.READ_CHUNK])

    async def close(self, code: int = 1000, reason: str = "") -> None:
        if self.closed:
            return
        self.closed = True
        try:
            await self.ws.close(code=code, reason=(reason or "")[:120])
        except Exception:
            pass


class TlsStream:
    """TLS client over any ByteStream with memory BIOs (generalised from the spike). No CA check: RDP certificates
    are self-signed; the gateway pins the leaf's SHA-256 instead."""

    def __init__(self, stream: ByteStream):
        self.stream = stream
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        self.inc, self.out = ssl.MemoryBIO(), ssl.MemoryBIO()
        self.obj = ctx.wrap_bio(self.inc, self.out, server_side=False)
        self._wlock = asyncio.Lock()

    async def _flush(self) -> None:
        async with self._wlock:  # keep TLS records in order across the two relay tasks
            data = self.out.read()
            if data:
                await self.stream.write(data)

    async def _feed(self) -> bool:
        data = await self.stream.read()
        if not data:
            self.inc.write_eof()
            return False
        self.inc.write(data)
        return True

    async def handshake(self) -> None:
        while True:
            try:
                self.obj.do_handshake()
                break
            except ssl.SSLWantReadError:
                await self._flush()
                if not await self._feed():
                    raise StreamError("the target closed during the TLS handshake")
        await self._flush()

    def chain(self) -> List[bytes]:
        leaf = self.obj.getpeercert(binary_form=True)
        chain = [leaf]
        try:  # Python 3.13+: the chain as the server sent it (unverified), leaf first
            full = self.obj.get_unverified_chain() or []
            full = [c if isinstance(c, bytes) else c.public_bytes(ssl._ssl.ENCODING_DER) for c in full]
            if full and full[0] == leaf:
                chain = full
        except Exception:
            pass
        return chain

    async def send(self, data: bytes) -> None:
        self.obj.write(data)
        await self._flush()

    async def recv(self) -> bytes:
        """Up to 64 KiB of plaintext; b"" when the target closed."""
        while True:
            try:
                data = self.obj.read(D.READ_CHUNK)
                if data:
                    await self._flush()  # post-handshake messages (TLS 1.3 tickets, key updates)
                    return data
                return b""
            except ssl.SSLWantReadError:
                pass
            except ssl.SSLZeroReturnError:
                return b""
            await self._flush()
            if not await self._feed():
                return b""


# ═════════════════════════════════════════════════════════════════════════════
# Browser socket
# ═════════════════════════════════════════════════════════════════════════════

class _BadRequest(Exception):
    pass


async def _read_first_pdu(ws: Any) -> rcp.RDCleanPathPdu:
    buf = b""
    while True:
        n = rcp.detect(buf) if buf else None
        if n is not None:
            if n > D.FIRST_PDU_MAX:
                raise _BadRequest("request PDU too big")
            if len(buf) >= n:
                break
        if len(buf) > D.FIRST_PDU_MAX:
            raise _BadRequest("request PDU too big")
        msg = await ws.receive()
        if msg.get("type") == "websocket.disconnect":
            raise ConnectionError("viewer left")
        data = msg.get("bytes")
        if data is None:
            raise _BadRequest("binary frames only")
        buf += data
    if len(buf) != n:
        raise _BadRequest("bytes after the request PDU")
    return rcp.RDCleanPathPdu.decode(buf)


async def _send_bytes(ws: Any, data: bytes) -> None:
    try:
        await ws.send_bytes(data)
    except Exception:
        pass


async def _close_ws(ws: Any, code: int = 1000, reason: str = "") -> None:
    try:
        await ws.close(code=code, reason=(reason or "")[:120])
    except Exception:
        pass


async def _refuse(ws: Any, reason: str, **kw: Any) -> None:
    await _send_bytes(ws, D.error_pdu(reason, **kw))
    await _close_ws(ws, 1000, reason)


def _open_details(s: Any) -> Dict[str, Any]:
    d: Dict[str, Any] = {"session_id": s.id, "route": s.route, "target_key": s.target_key}
    if s.agent_id:
        d["agent_id"] = s.agent_id
        d["agent_name"] = s.agent_name
    if s.host:
        d["host"] = s.host
    d.update({"port": s.port, "rdp_user": s.rdp_user, "cert_sha256": s.cert_presented, "takeover": bool(s.takeover)})
    return d


async def handle_browser(ws: Any, session_id: str, audit_store: Any) -> None:
    """WS /ws/desktop/{session_id} (§16.5.3)."""
    holder: Dict[str, Any] = {}
    try:
        await _handle_browser(ws, session_id, audit_store, holder)
    except asyncio.CancelledError:
        # The server cancelled the handler (shutdown, or the peer vanished): never leave the session open.
        s = holder.get("session")
        if s is not None and sessions.mark_closed(s, "viewer_closed", "the viewer connection was cancelled"):
            _release_tunnel(s)
            asyncio.ensure_future(sessions.audit_close(s))
        stream = holder.get("stream")
        if stream is not None:
            asyncio.ensure_future(stream.close(1000, "viewer_closed"))
        raise


async def _handle_browser(ws: Any, session_id: str, audit_store: Any, holder: Dict[str, Any]) -> None:
    await ws.accept()
    try:
        req = await asyncio.wait_for(_read_first_pdu(ws), D.FIRST_PDU_TIMEOUT_S)
    except asyncio.TimeoutError:
        await _close_ws(ws, 1008, "no RDCleanPath request")
        return
    except ConnectionError:
        return
    except (_BadRequest, rcp.DerError, ValueError, IndexError):
        await _refuse(ws, "bad_request")
        return
    except Exception:
        await _close_ws(ws, 1011, "failed")
        return

    s = sessions.get(session_id) if D.valid_session_id(session_id) else None
    if s is None:
        await _refuse(ws, "unknown_session")
        return

    # Single-use connect token, bound to this session; 30 s.
    if s.state != "created" or not D.token_matches(req.proxy_auth, s.connect_token_hash):
        await sessions.close(s, "token_rejected", "wrong or reused connect token")
        await _refuse(ws, "token_rejected")
        return
    s.connect_token_hash = None
    if time.monotonic() - s.created_mono >= D.CONNECT_TOKEN_TTL_S:
        await sessions.close(s, "expired", "the connect token was not used within 30 s")
        await _refuse(ws, "expired")
        return
    if req.preconnection_blob is not None:
        await sessions.close(s, "failed", "a preconnection blob is not supported")
        await _refuse(ws, "bad_request")
        return
    if not D.valid_x224_request(req.x224_connection_pdu):
        await sessions.close(s, "failed", "the X.224 connection request is missing or malformed")
        await _refuse(ws, "bad_request")
        return

    holder["session"] = s
    s.state = "connecting"
    s.reached_connecting = True
    s.rdp_user = D.mstshash_user(req.x224_connection_pdu)
    _log().info(f"Desktop {s.id[:8]}: connecting ({s.route}, {s.target_key})")

    setup = asyncio.ensure_future(_setup(s, req.x224_connection_pdu, audit_store))
    closer = asyncio.ensure_future(s.close_event.wait())
    await asyncio.wait({setup, closer}, return_when=asyncio.FIRST_COMPLETED)
    closer.cancel()
    if not setup.done():  # closed from outside (takeover, DELETE, revoked, ...)
        setup.cancel()
        try:
            await setup
        except BaseException:
            pass
        await _fail_before_live(ws, s, audit_store, None)
        return
    try:
        stream, tls, confirm, chain, server_addr = setup.result()
    except GatewayFail as f:
        await _fail_before_live(ws, s, audit_store, f)
        return
    except Exception as e:  # anything unexpected: never leave the session half open
        await _fail_before_live(ws, s, audit_store, GatewayFail("failed", f"gateway error: {type(e).__name__}"))
        return

    holder["stream"] = stream
    if not s.open:  # closed in the last moment
        await stream.close(1000, s.reason or "closed")
        await _fail_before_live(ws, s, audit_store, None)
        return
    try:
        await ws.send_bytes(rcp.response(server_addr, confirm, chain))
    except Exception:
        await stream.close(1000, "viewer_closed")
        sessions.mark_closed(s, "viewer_closed")
        await audit(audit_store, "desktop_open", s.created_by, _open_details(s), status="failure",
                    error="viewer_closed", node=s.node, vmid=s.vmid)
        await sessions.audit_close(s)
        _release_tunnel(s)
        return
    from datetime import datetime, timezone
    s.state = "live"
    s.connected_at = datetime.now(timezone.utc)
    s.last_input = time.monotonic()
    await audit(audit_store, "desktop_open", s.created_by, _open_details(s), node=s.node, vmid=s.vmid)
    _log().info(f"Desktop {s.id[:8]}: live")
    await _relay(ws, s, stream, tls)


async def _fail_before_live(ws: Any, s: Any, audit_store: Any, f: Optional[GatewayFail]) -> None:
    mine = False
    if f is not None:
        if f.sessions is not None and s.open:
            s.sessions = f.sessions
        mine = sessions.mark_closed(s, f.reason, f.message)
    reason = s.reason or "failed"
    await audit(audit_store, "desktop_open", s.created_by, _open_details(s), status="failure", error=reason,
                node=s.node, vmid=s.vmid)
    if mine:  # otherwise whoever closed it wrote desktop_close
        await sessions.audit_close(s)
    _release_tunnel(s)
    _log().info(f"Desktop {s.id[:8]}: refused ({reason})")
    await _refuse(ws, reason, wsa=f.wsa if f else None, confirm=f.confirm if f else None)


def _release_tunnel(s: Any) -> None:
    if s.tunnel_done is not None:
        s.tunnel_done.set()
    fut = s.tunnel_future
    if fut is not None and not fut.done():
        fut.cancel()


# ═════════════════════════════════════════════════════════════════════════════
# Setup: stream → X.224 → TLS → pin
# ═════════════════════════════════════════════════════════════════════════════

async def _setup(s: Any, x224_request: bytes, audit_store: Any) -> Tuple[ByteStream, TlsStream, bytes, List[bytes], str]:
    stream: Optional[ByteStream] = None
    try:
        if s.route == "agent":
            stream = await _open_agent_tunnel(s, audit_store)
            server_addr = f"127.0.0.1:{s.port or D.DIRECT_PORT}"
        else:
            stream = await _open_direct(s)
            server_addr = f"{s.host}:{D.DIRECT_PORT}"

        # X.224
        try:
            await stream.write(x224_request)
            hdr = await asyncio.wait_for(stream.readexactly(4), D.X224_TIMEOUT_S)
            n = D.tpkt_length(hdr)
            if not 11 <= n <= D.X224_MAX:
                raise ValueError("bad confirm length")
            cc = hdr + await asyncio.wait_for(stream.readexactly(n - 4), D.X224_TIMEOUT_S)
            neg, value = D.parse_x224_confirm(cc)
        except (asyncio.TimeoutError, StreamError, ValueError, OSError, ConnectionError) as e:
            raise GatewayFail("tls_failed", f"X.224 to the target failed: {type(e).__name__}")
        if neg != D.RDP_NEG_RSP or value not in D.TLS_PROTOCOLS:
            what = "refused the security protocols" if neg == D.RDP_NEG_FAILURE else "doesn't offer TLS/NLA"
            raise GatewayFail("negotiation_failed", f"The target {what} (X.224 type {neg}, value {value})",
                              confirm=cc)

        # TLS
        tls = TlsStream(stream)
        try:
            await asyncio.wait_for(tls.handshake(), D.TLS_TIMEOUT_S)
            chain = tls.chain()
        except (asyncio.TimeoutError, ssl.SSLError, StreamError, OSError, ConnectionError, ValueError) as e:
            raise GatewayFail("tls_failed", f"TLS to the target failed: {getattr(e, 'reason', None) or type(e).__name__}")
        if not chain or not chain[0]:
            raise GatewayFail("tls_failed", "The target sent no certificate")

        # Pin
        leaf = chain[0]
        sha = D.cert_sha256(leaf)
        subject = D.cert_subject_cn(leaf)
        s.cert_presented = sha
        pins = get_pin_store()
        try:
            pin = await pins.get(s.target_key)
        except Exception:
            raise GatewayFail("failed", "The certificate pin store is unavailable")
        if pin is None:
            try:
                await pins.put(s.target_key, sha, subject, None)
            except Exception:
                raise GatewayFail("failed", "The certificate pin store is unavailable")
            s.cert_pinned = sha
        elif str(pin.get("sha256") or "").lower() == sha:
            s.cert_pinned = sha
            try:
                await pins.touch(s.target_key)
            except Exception:
                pass
        else:
            s.cert_pinned = str(pin.get("sha256") or "").lower()
            sessions.observe(s.target_key, sha, subject)
            raise GatewayFail("cert_mismatch", "The machine's certificate changed since it was pinned")
        return stream, tls, cc, chain, server_addr
    except BaseException:
        if stream is not None:
            await stream.close(1000, "closed")
        raise


async def _open_direct(s: Any) -> ByteStream:
    try:
        reader, writer = await asyncio.wait_for(asyncio.open_connection(s.host, DIRECT_PORT), 5)
    except asyncio.TimeoutError:
        raise GatewayFail("unreachable", f"No answer from {s.host}:{DIRECT_PORT}")
    except OSError as e:
        raise GatewayFail("unreachable", f"Can't connect to {s.host}:{DIRECT_PORT} ({e.strerror or type(e).__name__})",
                          wsa=getattr(e, "winerror", None))
    return TcpStream(reader, writer)


def _job_fail(job: Any) -> GatewayFail:
    err = job.error or {}
    code = str(err.get("code") or "failed")
    message = str(err.get("message") or code)[:300]
    if code == "session_active":
        blocking = D.blocking_sessions(err.get("sessions") or []) or D.normalize_sessions(err.get("sessions"))
        return GatewayFail("session_active", message, sessions_=blocking)
    if code == "unreachable":
        return GatewayFail("unreachable", message)
    if code == "failed" and message in ("agent disconnected", "agent reconnected"):
        return GatewayFail("agent_offline", "The agent went offline")
    return GatewayFail("tunnel_failed", f"{code}: {message}" if code not in message else message)


async def _open_agent_tunnel(s: Any, audit_store: Any) -> ByteStream:
    agent_id = s.agent_id
    if not hub.is_online(agent_id):
        raise GatewayFail("agent_offline", "The agent is offline")
    token = sessions.new_tunnel_token(s)
    loop = asyncio.get_running_loop()
    s.tunnel_future = loop.create_future()
    s.tunnel_done = asyncio.Event()
    params = {"session_id": s.id, "token": token}
    details = audit_details(agent_id, "rdp.tunnel", params)  # never the token
    try:
        job = await hub.start_job(agent_id, "rdp.tunnel", params, requested_by=s.created_by,
                                  deadline_s=D.TUNNEL_JOB_DEADLINE_S)
    except AgentOffline:
        await audit(audit_store, "agent_action", s.created_by, details, status="failure", error="agent offline")
        raise GatewayFail("agent_offline", "The agent is offline")
    finally:
        params["token"] = None
        del token
    s.job_id = job.id
    await audit(audit_store, "agent_action", s.created_by, details | {"job_id": job.id})

    fut = s.tunnel_future
    job_wait = asyncio.ensure_future(job.done.wait())
    try:
        await asyncio.wait({fut, job_wait}, timeout=D.PAIR_WAIT_S, return_when=asyncio.FIRST_COMPLETED)
    finally:
        job_wait.cancel()
    if fut.done() and not fut.cancelled() and fut.exception() is None:
        ws_agent = fut.result()
        if job.status == "ok" and isinstance(job.result, dict):
            port = job.result.get("port")
            if isinstance(port, int) and not isinstance(port, bool) and 1 <= port <= 65535:
                s.port = port
        return WsStream(ws_agent)
    if fut.done() and not fut.cancelled() and isinstance(fut.exception(), SessionClosed):
        raise GatewayFail(s.reason or "failed", s.message or "closed")
    if not job.running and job.status != "ok":
        if not fut.done():
            fut.cancel()
        raise _job_fail(job)
    if not fut.done():
        fut.cancel()
    if job.running:
        await hub.cancel(job)
        raise GatewayFail("tunnel_failed", f"The agent didn't open the tunnel within {int(D.PAIR_WAIT_S)} s")
    raise GatewayFail("tunnel_failed", "The agent reported a tunnel that never paired")


# ═════════════════════════════════════════════════════════════════════════════
# Relay
# ═════════════════════════════════════════════════════════════════════════════

def _target_end(stream: ByteStream) -> str:
    """Why the target side ended: a tunnel closed normally (1000) or a TCP/TLS close = target_closed; a tunnel that
    dropped any other way (1001 agent stopping, 1006, 1011, ...) = agent_offline."""
    if isinstance(stream, WsStream) and stream.close_code not in (None, 1000):
        return "agent_offline"
    return "target_closed"


async def _relay(ws: Any, s: Any, stream: ByteStream, tls: TlsStream) -> None:
    async def c2s() -> Tuple[str, Optional[str]]:
        while True:
            try:
                msg = await ws.receive()
            except Exception:
                return "viewer_closed", None
            if msg.get("type") == "websocket.disconnect":
                return "viewer_closed", None
            data = msg.get("bytes")
            if data is None:
                return "failed", "a text frame from the viewer"
            if len(data) > D.FRAME_MAX:
                return "failed", "a viewer frame over 1 MiB"
            s.bytes_to_target += len(data)
            s.last_input = time.monotonic()
            try:
                await tls.send(data)
            except Exception:
                return _target_end(stream), None

    async def s2c() -> Tuple[str, Optional[str]]:
        while True:
            try:
                data = await tls.recv()
            except Exception:
                return _target_end(stream), None
            if not data:
                return _target_end(stream), None
            s.bytes_from_target += len(data)
            try:
                await ws.send_bytes(data)
            except Exception:
                return "viewer_closed", None

    tasks = [asyncio.ensure_future(c2s()), asyncio.ensure_future(s2c()), asyncio.ensure_future(s.close_event.wait())]
    try:
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
    reason, message = "failed", None
    for t in tasks[:2]:
        if t in done and not t.cancelled() and t.exception() is None:
            reason, message = t.result()
            break
    mine = sessions.mark_closed(s, reason, message)  # False when a timer/takeover/DELETE closed it first
    final = s.reason or reason
    await stream.close(1000, final)
    await _close_ws(ws, 1000, final)
    _release_tunnel(s)
    if mine:  # otherwise close() already wrote desktop_close
        await sessions.audit_close(s)
    _log().info(f"Desktop {s.id[:8]}: closed ({final}), {s.bytes_to_target} B to / {s.bytes_from_target} B from "
                f"the target")


# ═════════════════════════════════════════════════════════════════════════════
# Agent tunnel socket
# ═════════════════════════════════════════════════════════════════════════════

async def _agent_from_bearer(header: Optional[str], store: Any) -> Optional[Dict[str, Any]]:
    creds = parse_bearer(header)
    if creds is None:
        return None
    agent = await store.get_agent(creds[0])
    if agent is None or not agent.get("enabled") or not verify_secret(creds[1], agent.get("secret_hash")):
        return None
    return agent


async def handle_tunnel(ws: Any, session_id: str, agent_store: Any) -> None:
    """WS /ws/agent/tunnel/{session_id} (§16.5.3): check, send `paired`, hand the socket to the waiting gateway and
    hold it open until the gateway is done with it."""
    auth = ws.headers.get("authorization")
    token = ws.headers.get("x-lpve-tunnel")
    await ws.accept()
    try:
        agent = await _agent_from_bearer(auth, agent_store)
    except Exception:
        agent = None
    if agent is None:
        await _close_ws(ws, 4401, "credentials rejected")
        return
    s = sessions.get(session_id) if D.valid_session_id(session_id) else None
    if s is None or not s.open:
        await _close_ws(ws, 4404, "unknown or closed session")
        return
    if s.route != "agent" or s.agent_id != agent["id"] or not D.token_matches(token, s.tunnel_token_hash):
        await _close_ws(ws, 4401, "tunnel token rejected")
        return
    if s.tunnel_token_at is None or time.monotonic() - s.tunnel_token_at > D.TUNNEL_TOKEN_TTL_S:
        await _close_ws(ws, 4408, "tunnel token expired")
        return
    fut = s.tunnel_future
    if fut is None or fut.done() or s.tunnel_token_used:
        if s.tunnel_token_used or (fut is not None and fut.done() and not fut.cancelled()
                                   and fut.exception() is None):
            await _close_ws(ws, 4409, "the session already has a tunnel")
        else:
            await _close_ws(ws, 4404, "no tunnel is awaited")
        return
    s.tunnel_token_used = True
    done = s.tunnel_done or asyncio.Event()
    s.tunnel_done = done
    try:
        await ws.send_text(json.dumps({"type": "paired"}))
    except Exception:
        return
    if fut.done():  # the gateway gave up while we sent
        await _close_ws(ws, 4404, "no tunnel is awaited")
        return
    fut.set_result(ws)
    _log().info(f"Desktop {s.id[:8]}: tunnel paired (agent {agent['id']})")
    await done.wait()
    await _close_ws(ws, 1000, s.reason or "closed")
