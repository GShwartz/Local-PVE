"""
Remote SSH relay: browser (xterm.js) <-> WebSocket <-> asyncssh <-> the VM (docs/AGENTS_DESIGN.md §4.4).

WS /ws/ssh/{node}/{vmid}?ticket=&csrf_token=
- Admins, or operators with the `vm.ssh` permission (main.PermissionGate, before the socket is accepted); the VM's own SSH credentials are still needed.
- First client frame: {type: "connect", username, password?, private_key?, passphrase?, host?, port?: 22, cols, rows}.
  `host` must be one of the VM's guest-agent IPv4s (else close 4403); default = the first one.
  No guest-agent IP -> {type: "error", code: "no_ip"} and close.
- Then client {type: "data", data} / {type: "resize", cols, rows}; server sends binary frames
  (terminal bytes) and text frames {type: "status", state, host, fingerprint?} /
  {type: "error", code: auth_failed|unreachable|host_key|timeout|failed, message}.
- known_hosts=None (no host-key store yet; the SHA256 fingerprint goes out in `status`),
  keepalive 30 s, closed after 30 min without input.

Credentials and terminal data are never logged or stored. No default keys, ssh-agent or
~/.ssh/config of the backend's own user are used. Session open/close is audit-logged.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
import warnings
from typing import Any, Dict, Optional

with warnings.catch_warnings():
    # cryptography warns about DSA when asyncssh imports its key types; nothing here uses DSA.
    warnings.filterwarnings("ignore", message=".*DSA is deprecated.*")
    try:
        import asyncssh
    except ImportError:  # requirements.txt not installed yet: the rest of the backend still starts
        asyncssh = None
from fastapi import APIRouter, Depends, HTTPException, Query, WebSocket

from Modules.services import pve_lookup
from Modules.services.agent_store import get_agent_store

router = APIRouter()
logging.getLogger("asyncssh").setLevel(logging.WARNING)

CONNECT_FRAME_TIMEOUT_S = 120.0
CONNECT_TIMEOUT_S = 20.0
KEEPALIVE_S = 30
IDLE_LIMIT_S = 30 * 60.0
IDLE_CHECK_S = 15.0
MAX_INPUT_CHARS = 64 * 1024
MAX_KEY_CHARS = 32 * 1024
TERM_TYPE = "xterm-256color"


def _log():
    from main import logger
    return logger


class ConnectError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _dim(value: Any, default: int) -> int:
    try:
        v = int(value)
    except (TypeError, ValueError):
        return default
    return min(max(v, 2), 1000)


def parse_connect(frame: Any) -> Dict[str, Any]:
    """Validate the first client frame. Raises ConnectError('failed', …)."""
    if not isinstance(frame, dict) or frame.get("type") != "connect":
        raise ConnectError("failed", "Expected a connect frame")
    username = frame.get("username")
    if not isinstance(username, str) or not username.strip() or len(username) > 128:
        raise ConnectError("failed", "A username is required")
    password = frame.get("password") or None
    key = frame.get("private_key") or None
    passphrase = frame.get("passphrase") or None
    for name, v, limit in (("password", password, 1024), ("private_key", key, MAX_KEY_CHARS),
                           ("passphrase", passphrase, 1024)):
        if v is not None and (not isinstance(v, str) or len(v) > limit):
            raise ConnectError("failed", f"Invalid {name}")
    if password is None and key is None:
        raise ConnectError("failed", "A password or a private key is required")
    port = frame.get("port", 22)
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        raise ConnectError("failed", "Invalid port")
    host = frame.get("host") or None
    if host is not None and not isinstance(host, str):
        raise ConnectError("failed", "Invalid host")
    return {"username": username.strip(), "password": password, "private_key": key, "passphrase": passphrase,
            "host": host.strip() if host else None, "port": port,
            "cols": _dim(frame.get("cols"), 80), "rows": _dim(frame.get("rows"), 24)}


async def open_ssh(host: str, req: Dict[str, Any]) -> asyncssh.SSHClientConnection:
    """Connect and authenticate; maps failures to ConnectError codes."""
    keys = []
    if req["private_key"]:
        try:
            keys = [asyncssh.import_private_key(req["private_key"], req["passphrase"])]
        except (asyncssh.KeyImportError, ValueError, TypeError):
            raise ConnectError("auth_failed", "Could not read the private key (wrong passphrase or format?)")
    try:
        return await asyncio.wait_for(asyncssh.connect(
            host, port=req["port"], username=req["username"], password=req["password"],
            client_keys=keys, agent_path=None, known_hosts=None, config=[], ignore_encrypted=True,
            keepalive_interval=KEEPALIVE_S, connect_timeout=CONNECT_TIMEOUT_S,
            login_timeout=CONNECT_TIMEOUT_S,
        ), timeout=CONNECT_TIMEOUT_S * 2)
    except asyncssh.PermissionDenied:
        raise ConnectError("auth_failed", "Authentication failed")
    except asyncssh.HostKeyNotVerifiable as e:
        raise ConnectError("host_key", f"Host key rejected: {e.reason}")
    except (asyncio.TimeoutError, TimeoutError):
        raise ConnectError("timeout", f"No answer from {host}:{req['port']}")
    except asyncssh.Error as e:
        raise ConnectError("failed", str(e.reason or e)[:200])
    except OSError as e:
        raise ConnectError("unreachable", f"Cannot reach {host}:{req['port']} ({e.strerror or e})"[:200])


async def _send_json(ws: WebSocket, msg: Dict[str, Any]) -> None:
    try:
        await ws.send_text(json.dumps(msg))
    except Exception:
        pass


async def _close(ws: WebSocket, code: int = 1000, reason: str = "") -> None:
    try:
        await ws.close(code=code, reason=reason)
    except Exception:
        pass


async def _audit(store, action: str, caller: Dict[str, Any], node: str, vmid: int, details: Dict[str, Any],
                 status: str = "success", error: Optional[str] = None) -> None:
    try:
        await store.audit(action, caller.get("username"), details, node=node, vmid=vmid,
                          status=status, error_message=error)
    except Exception as e:  # audit logging never fails a session
        try:
            _log().warning(f"Audit log failed for {action}: {e}")
        except Exception:
            pass


@router.websocket("/ws/ssh/{node}/{vmid}")
async def ssh_relay(ws: WebSocket, node: str, vmid: int, ticket: str = Query(""),
                    csrf_token: str = Query(""), store=Depends(get_agent_store)):
    await ws.accept()
    if asyncssh is None:
        await _send_json(ws, {"type": "error", "code": "failed",
                              "message": "Remote SSH is not available: the backend lacks asyncssh (pip install -r requirements.txt)."})
        await _close(ws, 1011, "asyncssh missing")
        return
    try:
        caller = await pve_lookup.resolve_caller(ticket)
    except HTTPException as e:
        await _close(ws, 4401 if e.status_code == 401 else 1011, "ticket rejected" if e.status_code == 401 else "Proxmox unreachable")
        return

    try:
        first = await asyncio.wait_for(ws.receive_text(), timeout=CONNECT_FRAME_TIMEOUT_S)
        req = parse_connect(json.loads(first))
    except ConnectError as e:
        await _send_json(ws, {"type": "error", "code": e.code, "message": e.message})
        await _close(ws, 1000)
        return
    except (asyncio.TimeoutError, ValueError):
        await _send_json(ws, {"type": "error", "code": "failed", "message": "Expected a connect frame"})
        await _close(ws, 1000)
        return
    except Exception:  # client went away
        return

    try:
        ips = await pve_lookup.guest_ipv4s(node, vmid, ticket, csrf_token)
    except HTTPException:
        await _close(ws, 4401, "ticket rejected")
        return
    if not ips:
        await _send_json(ws, {"type": "error", "code": "no_ip",
                              "message": "The VM reports no IP address (is the QEMU guest agent running?)"})
        await _close(ws, 1000)
        return
    host = req["host"] or ips[0]
    if host not in ips:
        await _close(ws, 4403, "host is not one of the VM's addresses")
        return

    await _send_json(ws, {"type": "status", "state": "connecting", "host": host})
    audit_info = {"host": host, "port": req["port"], "ssh_user": req["username"]}
    try:
        conn = await open_ssh(host, req)
    except ConnectError as e:
        await _audit(store, "ssh_open", caller, node, vmid, audit_info, status="failure", error=e.code)
        await _send_json(ws, {"type": "error", "code": e.code, "message": e.message})
        await _send_json(ws, {"type": "status", "state": "closed", "host": host})
        await _close(ws, 1000)
        return
    finally:
        req["password"] = req["private_key"] = req["passphrase"] = None

    started = time.monotonic()
    fingerprint = None
    try:
        server_key = conn.get_server_host_key()
        fingerprint = server_key.get_fingerprint("sha256") if server_key else None
    except Exception:
        pass
    await _audit(store, "ssh_open", caller, node, vmid, audit_info | {"fingerprint": fingerprint})
    _log().info(f"SSH relay open: node={node} vmid={vmid} host={host}")

    try:
        process = await conn.create_process(term_type=TERM_TYPE, term_size=(req["cols"], req["rows"]),
                                            stderr=asyncssh.STDOUT, encoding=None)
    except Exception as e:
        await _send_json(ws, {"type": "error", "code": "failed", "message": f"Could not open a shell: {e}"[:200]})
        conn.close()
        await _send_json(ws, {"type": "status", "state": "closed", "host": host})
        await _close(ws, 1000)
        await _audit(store, "ssh_close", caller, node, vmid, audit_info | {"duration_s": 0})
        return
    await _send_json(ws, {"type": "status", "state": "connected", "host": host, "fingerprint": fingerprint})

    last_input = time.monotonic()
    idle_closed = False

    async def ssh_to_ws() -> None:
        while True:
            data = await process.stdout.read(65536)
            if not data:
                return
            await ws.send_bytes(data if isinstance(data, bytes) else data.encode())

    async def ws_to_ssh() -> None:
        nonlocal last_input
        while True:
            msg = await ws.receive()
            if msg.get("type") == "websocket.disconnect":
                return
            if msg.get("bytes") is not None:
                data = msg["bytes"]
                if len(data) <= MAX_INPUT_CHARS:
                    process.stdin.write(data)
                    last_input = time.monotonic()
                continue
            try:
                frame = json.loads(msg.get("text") or "")
            except ValueError:
                continue
            if not isinstance(frame, dict):
                continue
            if frame.get("type") == "data" and isinstance(frame.get("data"), str):
                if len(frame["data"]) <= MAX_INPUT_CHARS:
                    process.stdin.write(frame["data"].encode("utf-8"))
                    last_input = time.monotonic()
            elif frame.get("type") == "resize":
                try:
                    process.change_terminal_size(_dim(frame.get("cols"), 80), _dim(frame.get("rows"), 24))
                except Exception:
                    pass

    async def idle_watch() -> None:
        nonlocal idle_closed
        while True:
            await asyncio.sleep(IDLE_CHECK_S)
            if time.monotonic() - last_input >= IDLE_LIMIT_S:
                idle_closed = True
                return

    tasks = [asyncio.create_task(ssh_to_ws()), asyncio.create_task(ws_to_ssh()), asyncio.create_task(idle_watch())]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        try:
            process.close()
        except Exception:
            pass
        conn.close()
        try:
            await asyncio.wait_for(conn.wait_closed(), timeout=5)
        except Exception:
            pass
    if idle_closed:
        await _send_json(ws, {"type": "error", "code": "timeout", "message": "Closed after 30 minutes without input"})
    await _send_json(ws, {"type": "status", "state": "closed", "host": host})
    await _close(ws, 1000)
    duration = int(time.monotonic() - started)
    await _audit(store, "ssh_close", caller, node, vmid, audit_info | {"duration_s": duration,
                                                                    **({"reason": "idle"} if idle_closed else {})})
    _log().info(f"SSH relay closed: node={node} vmid={vmid} host={host} ({duration} s)")
