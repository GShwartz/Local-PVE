"""
Local-PVE agents: enrollment, the agent WebSocket, the update package, the installers, and the
UI routes (list, detail, rename/disable/remove, actions and jobs, enrollment tokens, install
commands). Contract: docs/AGENTS_DESIGN.md §3-§4.

Auth:
- Agent-facing routes use the agent's own credentials (Bearer `agent_id.secret`), or a one-time
  enrollment token for /agents/enroll. The installers are public (they hold no secrets).
- UI routes take the usual `ticket` (+ `csrf_token`) query params. The caller and role come
  from `pve_lookup.resolve_caller` (live-ticket check + role_for_ticket, cached 60 s; 401 on a bad
  ticket). Viewer+ may list agents, read one and run the status reads (permissions_pure.STATUS_READS).
  Other actions, their jobs, files and the watcher config need the action's permission (admins have all;
  operators what an admin gave them). Tokens, rename/disable/remove stay admin-only.

Every write and every action request is audit-logged; audit failures never fail a request.
Not the QEMU guest agent (that is services/agent_service.py).
"""
from __future__ import annotations

import asyncio
import hashlib
import html
import io
import json
import os
import re
import socket
import time
import uuid
import zipfile
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import unquote, urlsplit

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile, WebSocket
from fastapi.responses import FileResponse, HTMLResponse, Response
from pydantic import BaseModel, Field

from Modules.services import pve_lookup
from Modules.services import agent_settings_store
from Modules.services import agent_events
from Modules.services import agent_history_pure
from Modules.services import agent_history_store
from Modules.services.agent_hub import AgentOffline, hub
from Modules.services.agent_store import get_agent_store
from Modules.services.agent_transfers import MAX_TRANSFER_BYTES, get_transfer_store
from Modules.services.permissions_pure import ADMIN as ADMIN_ONLY, action_permission, refusal as permission_refusal
from Modules.services.permissions_store import caller_can
from Modules.services.agents_pure import (
    ParamError, audit_details, hello_fields, hello_info, link_agents_to_vms, needs_ip_fallback, new_agent_secret,
    new_enrollment_token, normalize_macs, parse_bearer, sha256_hex, validate_action, validate_agent_config,
    verify_secret, virt_hint,
)
from Modules.services.agents_pure import AGENT_OSES  # windows, linux, macos (agent 2.7.0)

router = APIRouter()

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
AGENT_DIR = os.path.join(REPO_ROOT, "agent")
INSTALLERS = {"windows": "install-windows.ps1", "linux": "install-linux.sh", "macos": "install-macos.sh"}
TOKEN_PLACEHOLDER = "<TOKEN>"
# The Windows exe build (agent/build_exe.ps1 writes the exe and its sidecar {version, sha256, size, built_at}).
EXE_NAME = "lpve-agent.exe"
EXE_URL_PATH = f"/agents/download/{EXE_NAME}"

MAX_FRAME_CHARS = 1_000_000
HELLO_TIMEOUT_S = 30.0
LAST_SEEN_WRITE_S = 60.0
HELLO_WRITE_MIN_S = 10.0


def _log():
    from main import logger
    return logger


def _now() -> datetime:
    return datetime.now(timezone.utc)


async def _audit(store, action: str, username: Optional[str], details: Dict[str, Any],
                 status: str = "success", error: Optional[str] = None,
                 node: Optional[str] = None, vmid: Optional[int] = None) -> None:
    try:
        await store.audit(action, username, details, node=node, vmid=vmid, status=status, error_message=error)
    except Exception as e:  # audit logging never fails a request
        try:
            _log().warning(f"Audit log failed for {action}: {e}")
        except Exception:
            pass


# ── auth ─────────────────────────────────────────────────────────────────────

async def get_caller(ticket: str = Query(...), csrf_token: Optional[str] = Query(None)) -> Dict[str, Any]:
    return await pve_lookup.resolve_caller(ticket)


async def require_admin(caller: Dict[str, Any] = Depends(get_caller)) -> Dict[str, Any]:
    if caller.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Agents: this needs an admin.")
    return caller


async def require_permission(caller: Dict[str, Any], *keys: Optional[str]) -> None:
    """403 unless the caller has one of these permissions (services/permissions_pure.py; None = anyone)."""
    for key in keys:
        if await caller_can(caller, key):
            return
    raise HTTPException(status_code=403, detail=permission_refusal(keys[0] if keys else ADMIN_ONLY))


async def require_files(caller: Dict[str, Any] = Depends(get_caller)) -> Dict[str, Any]:
    await require_permission(caller, "agent.files")
    return caller


async def require_upload(caller: Dict[str, Any] = Depends(get_caller)) -> Dict[str, Any]:
    await require_permission(caller, "agent.files", "agent.shell")  # for fs.write (Files) or script.run (scripts)
    return caller


async def require_screenshot(caller: Dict[str, Any] = Depends(get_caller)) -> Dict[str, Any]:
    await require_permission(caller, "agent.screenshot")  # the per-agent config is the screenshot watcher
    return caller


async def _agent_from_bearer(header: Optional[str], store) -> Optional[Dict[str, Any]]:
    creds = parse_bearer(header)
    if creds is None:
        return None
    agent = await store.get_agent(creds[0])
    if agent is None or not agent.get("enabled") or not verify_secret(creds[1], agent.get("secret_hash")):
        return None
    return agent


# ── presentation ─────────────────────────────────────────────────────────────

def _agent_out(agent: Dict[str, Any], vm: Optional[Dict[str, Any]], with_info: bool = False) -> Dict[str, Any]:
    presence = hub.presence(agent["id"])
    last_seen = agent.get("last_seen")
    if presence["last_seen"] and (last_seen is None or presence["last_seen"] > last_seen):
        last_seen = presence["last_seen"]
    out = {
        "id": agent["id"],
        "name": agent.get("name") or agent.get("hostname") or agent["id"],
        "hostname": agent.get("hostname"),
        "os": agent.get("os"),
        "os_name": agent.get("os_name"),
        "os_version": agent.get("os_version"),
        "agent_version": agent.get("agent_version"),
        "online": bool(presence["online"] and agent.get("enabled")),
        "last_seen": last_seen,
        "connected_since": presence["connected_since"],
        "current_user": agent.get("current_user"),
        "boot_time": agent.get("boot_time"),
        "ips": agent.get("ips") or [],
        "macs": agent.get("macs") or [],
        "capabilities": agent.get("capabilities") or [],
        "enabled": bool(agent.get("enabled")),
        "packaging": (agent.get("info") or {}).get("packaging") or "source",
        "vm": vm,
        # Hypervisor judged from the MAC vendor prefix ('VMware', 'Proxmox', …) or None: explains an
        # agent that is a VM but not a Proxmox one (e.g. a VMware Workstation guest).
        "virt": virt_hint(agent.get("macs") or []),
    }
    if with_info:
        out["info"] = agent.get("info")
    return out


async def _vm_links(agents: List[Dict[str, Any]], ticket: str) -> Dict[str, Optional[Dict[str, Any]]]:
    """{agent id: {node, vmid, name, match} | None}: by NIC MAC first; agents left over (and not
    plainly another hypervisor's guest) by the running VMs' guest-agent IPv4s."""
    if not any(a.get("macs") or a.get("ips") for a in agents):
        return {a["id"]: None for a in agents}
    mac_vms = await pve_lookup.vm_mac_index(ticket)
    links = link_agents_to_vms(agents, mac_vms)
    if mac_vms and any(links[a["id"]] is None and needs_ip_fallback(a) for a in agents):
        links = link_agents_to_vms(agents, mac_vms, await pve_lookup.vm_ip_index(ticket))
    return links


async def _vm_link(agent: Dict[str, Any], ticket: str) -> Optional[Dict[str, Any]]:
    return (await _vm_links([agent], ticket)).get(agent["id"])


def _token_out(t: Dict[str, Any]) -> Dict[str, Any]:
    now = _now()
    expires = t.get("expires_at")
    active = (not t.get("revoked") and (expires is None or expires > now)
              and int(t.get("uses") or 0) < int(t.get("max_uses") or 0))
    return {k: t.get(k) for k in ("id", "note", "created_by", "created_at", "expires_at", "max_uses",
                                  "uses", "revoked")} | {"active": active}


# ── package (self-update) ────────────────────────────────────────────────────

_package_cache: Dict[str, Any] = {}
_VERSION_RE = re.compile(r"""^__version__\s*=\s*['"]([^'"]+)['"]""", re.M)
_ZIP_TIME = (2020, 1, 1, 0, 0, 0)


def _package_files() -> List[Tuple[str, str]]:
    """(absolute path, name in the zip) for agent/lpve_agent/** and agent/requirements.txt."""
    pkg = os.path.join(AGENT_DIR, "lpve_agent")
    req = os.path.join(AGENT_DIR, "requirements.txt")
    if not os.path.isfile(os.path.join(pkg, "__init__.py")) or not os.path.isfile(req):
        raise FileNotFoundError("agent package not found")
    files = [(req, "requirements.txt")]
    for root, dirs, names in os.walk(pkg):
        dirs[:] = sorted(d for d in dirs if d != "__pycache__" and not d.startswith("."))
        for n in sorted(names):
            if n.endswith((".pyc", ".pyo")) or n.startswith("."):
                continue
            full = os.path.join(root, n)
            files.append((full, os.path.relpath(full, AGENT_DIR).replace(os.sep, "/")))
    return files


def _build_package() -> Dict[str, Any]:
    """Deterministic zip (sorted, fixed timestamps), rebuilt only when a file changed."""
    files = _package_files()
    signature = tuple((name, os.path.getsize(p), os.path.getmtime(p)) for p, name in files)
    if _package_cache.get("signature") == signature:
        return _package_cache
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for path, name in sorted(files, key=lambda f: f[1]):
            info = zipfile.ZipInfo(name, date_time=_ZIP_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            with open(path, "rb") as f:
                z.writestr(info, f.read())
    data = buf.getvalue()
    with open(os.path.join(AGENT_DIR, "lpve_agent", "__init__.py"), encoding="utf-8") as f:
        m = _VERSION_RE.search(f.read())
    _package_cache.clear()
    _package_cache.update({
        "signature": signature, "data": data, "sha256": hashlib.sha256(data).hexdigest(),
        "size": len(data), "version": m.group(1) if m else None,
    })
    return _package_cache


async def _package() -> Dict[str, Any]:
    try:
        return await asyncio.to_thread(_build_package)
    except OSError:
        raise HTTPException(status_code=503, detail="The agent package is not available on this server.")


def _package_info(pkg: Dict[str, Any]) -> Dict[str, Any]:
    return {"version": pkg["version"], "sha256": pkg["sha256"], "size": pkg["size"],
            "filename": f"lpve_agent-{pkg['version'] or 'unknown'}.zip"}


def _exe_path() -> str:
    return os.path.join(AGENT_DIR, "dist", EXE_NAME)


def _read_exe_info() -> Optional[Dict[str, Any]]:
    """The built exe's sidecar, or None when there is no (consistent) build."""
    path = _exe_path()
    try:
        with open(path + ".json", encoding="utf-8-sig") as f:
            meta = json.load(f)
        size = os.path.getsize(path)
    except (OSError, ValueError):
        return None
    sha, version = str(meta.get("sha256") or "").lower(), str(meta.get("version") or "")
    if meta.get("size") != size or len(sha) != 64 or not version:
        return None  # stale sidecar: the exe was rebuilt or replaced without it
    return {"version": version, "sha256": sha, "size": size, "filename": EXE_NAME,
            "built_at": meta.get("built_at"), "url": EXE_URL_PATH}


async def _exe_info() -> Optional[Dict[str, Any]]:
    return await asyncio.to_thread(_read_exe_info)


# ── server URL hint ──────────────────────────────────────────────────────────

def _lan_ip() -> Optional[str]:
    """This machine's address on the route towards Proxmox (no packet is sent)."""
    for target in (os.getenv("PROXMOX_IP"), os.getenv("PROXMOX_HOST"), "10.255.255.255"):
        if not target:
            continue
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.settimeout(1)
                s.connect((target, 9))
                ip = s.getsockname()[0]
            if ip and not ip.startswith("127."):
                return ip
        except OSError:
            continue
    return None


def _base_from_headers(headers, default_scheme: str) -> Tuple[str, str]:
    proto = (headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
    scheme = proto if proto in ("http", "https") else default_scheme
    host = (headers.get("x-forwarded-host") or headers.get("host") or "").split(",")[0].strip()
    return scheme, host


async def _server_url_hint(request: Request) -> str:
    """scheme://host[:port] as the browser reached us. A loopback host (the UI on localhost) is
    useless to another machine, so it becomes this machine's LAN address.

    AGENT_SERVER_URL overrides it (e.g. in Docker, where this container's own address means
    nothing to agents). A request that came through the Docker frontend's /api proxy (nginx sets
    X-Forwarded-Prefix) reached us on the frontend's port, but agents must dial the backend
    directly, so the port becomes BACKEND_PUBLIC_PORT (default 8000)."""
    override = (os.getenv("AGENT_SERVER_URL") or "").strip().rstrip("/")
    if override:
        return override
    scheme, host = _base_from_headers(request.headers, request.url.scheme)
    parts = urlsplit(f"//{host}") if host else None
    name = parts.hostname if parts else request.url.hostname
    try:
        port = parts.port if parts else request.url.port
    except ValueError:
        port = None
    if request.headers.get("x-forwarded-prefix"):
        try:
            port = int(os.getenv("BACKEND_PUBLIC_PORT", "8000"))
        except ValueError:
            port = 8000
    if (name or "").lower() in ("localhost", "127.0.0.1", "::1") or not name:
        name = await asyncio.to_thread(_lan_ip) or name or "localhost"
    netloc = f"[{name}]" if ":" in name else name
    return f"{scheme}://{netloc}{f':{port}' if port else ''}"


def _install_commands(hint: str) -> Dict[str, str]:
    win = (
        f"$f = Join-Path $env:TEMP 'lpve-agent-install.ps1'; "
        f"Invoke-WebRequest -UseBasicParsing -Uri '{hint}/agents/install/windows' -OutFile $f; "
        f"powershell -NoProfile -ExecutionPolicy Bypass -File $f -Server '{hint}' -Token '{TOKEN_PLACEHOLDER}'"
    )
    linux = (
        f"curl -fsSL '{hint}/agents/install/linux' -o /tmp/lpve-agent-install.sh && "
        f"sudo bash /tmp/lpve-agent-install.sh --server '{hint}' --token '{TOKEN_PLACEHOLDER}'"
    )
    # The exe: no Python needed. Progress bar off: it makes Invoke-WebRequest crawl on Windows PowerShell 5.1.
    exe = (
        f"$ProgressPreference = 'SilentlyContinue'; $f = Join-Path $env:TEMP '{EXE_NAME}'; "
        f"Invoke-WebRequest -UseBasicParsing -Uri '{hint}{EXE_URL_PATH}' -OutFile $f; "
        f"& $f install --server '{hint}' --token '{TOKEN_PLACEHOLDER}'"
    )
    macos = (
        f"curl -fsSL '{hint}/agents/install/macos' -o /tmp/lpve-agent-install.sh && "
        f"sudo bash /tmp/lpve-agent-install.sh --server '{hint}' --token '{TOKEN_PLACEHOLDER}'"
    )
    return {"windows_command": win, "linux_command": linux, "macos_command": macos, "windows_exe_command": exe,
            "windows_exe_url": f"{hint}{EXE_URL_PATH}",
            "windows_exe_args": f"install --server {hint} --token {TOKEN_PLACEHOLDER}"}


# ── request bodies ───────────────────────────────────────────────────────────

class EnrollRequest(BaseModel):
    token: str = Field(..., max_length=256)
    hostname: str = Field(..., max_length=255)
    os: str = Field(..., max_length=16)
    macs: List[str] = Field(default_factory=list, max_length=64)


class AgentPatch(BaseModel):
    name: Optional[str] = None
    enabled: Optional[bool] = None


class ConfigBody(BaseModel):
    config: Optional[Dict[str, Any]] = None


class ActionRequest(BaseModel):
    action: str = Field(..., max_length=64)
    params: Optional[Dict[str, Any]] = None
    wait_s: float = Field(0, ge=0, le=25)


class TokenCreate(BaseModel):
    note: Optional[str] = Field(None, max_length=200)
    expires_hours: int = Field(24, ge=1, le=720)
    max_uses: int = Field(1, ge=1, le=100)


# ═════════════════════════════════════════════════════════════════════════════
# Agent-facing
# ═════════════════════════════════════════════════════════════════════════════

@router.post("/agents/enroll")
async def enroll_agent(body: EnrollRequest, store=Depends(get_agent_store)):
    os_ = body.os.strip().lower()
    hostname = body.hostname.strip()
    if os_ not in AGENT_OSES or not hostname:
        raise HTTPException(status_code=400, detail="hostname and os (windows|linux|macos) are required")
    agent_id = str(uuid.uuid4())
    secret = new_agent_secret()
    agent = await store.enroll(sha256_hex(body.token.strip()), _now(), {
        "id": agent_id, "name": hostname[:128], "hostname": hostname, "os": os_,
        "macs": normalize_macs(body.macs), "secret_hash": sha256_hex(secret), "enabled": True,
    })
    if agent is None:
        raise HTTPException(status_code=401, detail="Invalid, expired or used-up enrollment token")
    await _audit(store, "agent_enroll", agent.get("enrolled_by"),
                 {"agent_id": agent_id, "hostname": hostname, "os": os_, "token_id": agent.get("token_id")})
    return {"agent_id": agent_id, "agent_secret": secret}


async def _apply_hello(store, agent: Dict[str, Any], hello: Dict[str, Any], raw_len: int) -> None:
    fields = {k: v for k, v in hello_fields(hello).items() if v is not None or k in ("current_user", "boot_time")}
    if not agent.get("name") and fields.get("hostname"):
        fields["name"] = fields["hostname"][:128]
    fields["info"] = hello_info(hello, raw_len)
    fields["last_seen"] = _now()
    await store.update_agent(agent["id"], **fields)


async def _handle_agent_event(store, agent: Dict[str, Any], conn, frame: Dict[str, Any]) -> None:
    """An `event` frame (§3.7): store it as an audit entry, then ack it so the agent drops it from its queue.
    Duplicates (a re-send after a lost ack) are acked without a second entry; a malformed id is ignored; an
    unknown kind is acked and dropped (logged); over the rate limit, or when the audit write fails, no ack (the
    agent sends it again after its next reconnect)."""
    eid = agent_events.event_id(frame)
    if eid is None:
        return
    agent_id = agent["id"]
    if not agent_events.guard.seen(agent_id, eid):
        if not agent_events.guard.allow(agent_id):
            return
        ev = agent_events.parse_tray_update(frame)
        if ev is None:
            _log().info(f"Agent {agent_id}: ignored an event of kind {str(frame.get('kind'))[:40]!r}")
        else:
            a = agent_events.tray_update_audit(agent, ev)
            try:
                await asyncio.wait_for(store.audit(a["action"], a["username"], a["details"], status=a["status"],
                                                   error_message=a["error"]), timeout=10)
            except Exception as e:
                _log().warning(f"Agent {agent_id}: could not audit a tray update event: {e}")
                return
            _log().info(f"Agent {agent_id}: tray update {ev['outcome']} ({ev.get('from_version')} -> "
                        f"{ev.get('to_version')}) asked by {a['username'] or 'an unknown user'}")
        agent_events.guard.remember(agent_id, eid)
    try:
        await conn.send({"type": "event_ack", "event_id": eid})
    except Exception:
        pass


async def _handle_history_batch(agent: Dict[str, Any], conn, frame: Dict[str, Any]) -> None:
    """A `history_batch` frame (§16): store the shell-history rows, then ack so the agent drops the batch.
    The store is idempotent by (agent_id, batch_id), so a re-send after a lost ack never doubles rows. A malformed
    frame is ignored (no ack, no re-send loop since the agent only queues well-formed batches); over the rate limit,
    or when the store write fails, there is no ack and the agent re-sends after its next reconnect."""
    bid = agent_history_pure.batch_id(frame)
    if bid is None:
        return
    agent_id = agent["id"]
    batch = agent_history_pure.clean_batch(frame)
    if batch is None:
        return
    if not agent_history_pure.guard.allow(agent_id):
        return
    try:
        n = await asyncio.wait_for(agent_history_store.get_history_store().store_batch(agent_id, batch), timeout=10)
        if n:
            _log().info(f"Agent {agent_id}: stored {n} terminal-history line(s)")
    except Exception as e:
        _log().warning(f"Agent {agent_id}: could not store a history batch: {e}")
        return
    try:
        await conn.send({"type": "history_ack", "batch_id": bid})
    except Exception:
        pass


@router.websocket("/ws/agent")
async def agent_socket(ws: WebSocket, store=Depends(get_agent_store)):
    auth_header = ws.headers.get("authorization")
    await ws.accept()
    try:
        agent = await _agent_from_bearer(auth_header, store)
    except Exception:
        agent = None
    if agent is None:
        await ws.close(code=4401, reason="credentials rejected")
        return
    agent_id = agent["id"]

    try:
        first = await asyncio.wait_for(ws.receive(), timeout=HELLO_TIMEOUT_S)
        text = first.get("text") if first.get("type") == "websocket.receive" else None
        hello = json.loads(text) if text and len(text) <= MAX_FRAME_CHARS else None
    except (asyncio.TimeoutError, ValueError):
        hello = None
    except Exception:
        return
    if not isinstance(hello, dict) or hello.get("type") != "hello":
        try:
            await ws.close(code=4400, reason="expected hello")
        except Exception:
            pass
        return

    try:
        await _apply_hello(store, agent, hello, len(text))
    except Exception as e:
        _log().warning(f"Agent {agent_id}: could not store hello: {e}")
    conn = await hub.register(agent_id, ws, hello)
    watcher = asyncio.create_task(hub.watch(conn))
    last_write = last_hello = time.monotonic()
    _log().info(f"Agent connected: {agent_id}")
    try:
        # `features`: what this backend takes beyond the base protocol (agents ignore unknown fields).
        await conn.send({"type": "welcome", "agent_id": agent_id,
                         "name": agent.get("name") or hello.get("hostname") or agent_id,
                         "features": [agent_events.EVENTS_FEATURE, agent_history_pure.HISTORY_FEATURE]})
        # Push the stored per-agent config so watchers resume after a restart (Phase 1); the global screenshot
        # watcher (Agents settings, Phase 4) fills in when the agent has none of its own; plus the effective
        # tray policy (tray.allow_update, agent 2.5.1).
        await conn.send({"type": "config",
                         "config": await agent_settings_store.config_for_push(agent.get("config"), agent_id)})
        while not conn.closed:
            msg = await ws.receive()
            if msg.get("type") == "websocket.disconnect":
                break
            text = msg.get("text")
            if text is None:
                continue  # binary frames are not part of the protocol
            try:
                frame = json.loads(text)
            except ValueError:
                continue
            if not isinstance(frame, dict):
                continue
            if len(text) > MAX_FRAME_CHARS:
                conn.touch()
                hub.fail_job(conn, frame.get("id"), "failed", "the agent's reply was over 1 MB")
                continue
            if frame.get("type") == "hello":
                conn.touch()
                hub.update_hello(conn, frame)
                if time.monotonic() - last_hello >= HELLO_WRITE_MIN_S:
                    last_hello = last_write = time.monotonic()
                    try:
                        await _apply_hello(store, agent, frame, len(text))
                    except Exception as e:
                        _log().warning(f"Agent {agent_id}: could not store hello: {e}")
            elif frame.get("type") == "event":
                conn.touch()
                await _handle_agent_event(store, agent, conn, frame)
            elif frame.get("type") == "history_batch":
                conn.touch()
                await _handle_history_batch(agent, conn, frame)
            else:
                hub.handle_frame(conn, frame)
            if time.monotonic() - last_write >= LAST_SEEN_WRITE_S:
                last_write = time.monotonic()
                try:
                    await store.touch_agent(agent_id, conn.last_seen)
                except Exception:
                    pass
    except Exception:
        pass
    finally:
        watcher.cancel()
        await hub.unregister(conn)
        try:
            await store.touch_agent(agent_id, conn.last_seen)
        except Exception:
            pass
        _log().info(f"Agent disconnected: {agent_id}")


@router.get("/agents/package/info")
async def package_info(request: Request, store=Depends(get_agent_store)):
    if await _agent_from_bearer(request.headers.get("authorization"), store) is None:
        raise HTTPException(status_code=401, detail="Agent credentials rejected")
    return _package_info(await _package()) | {"exe": await _exe_info()}


@router.get("/agents/package")
async def package_download(request: Request, store=Depends(get_agent_store)):
    if await _agent_from_bearer(request.headers.get("authorization"), store) is None:
        raise HTTPException(status_code=401, detail="Agent credentials rejected")
    pkg = await _package()
    info = _package_info(pkg)
    return Response(pkg["data"], media_type="application/zip", headers={
        "Content-Disposition": f'attachment; filename="{info["filename"]}"',
        "X-Package-Sha256": pkg["sha256"],
        "X-Package-Version": str(pkg["version"] or ""),
    })


@router.get("/agents/install/{os_name}")
async def installer(os_name: str):
    name = INSTALLERS.get(os_name)
    if name is None:
        raise HTTPException(status_code=404, detail="Unknown OS (windows, linux or macos)")
    path = os.path.join(AGENT_DIR, "install", name)
    try:
        data = await asyncio.to_thread(lambda: open(path, "rb").read())
    except OSError:
        raise HTTPException(status_code=503, detail="The installer is not available on this server.")
    if os_name in ("linux", "macos"):
        data = data.replace(b"\r\n", b"\n")  # a CRLF checkout would break bash
    return Response(data, media_type="text/plain; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


_LANDING_CSS = """
body{font:15px/1.5 system-ui,sans-serif;max-width:54rem;margin:2rem auto;padding:0 1rem}
h1{margin-bottom:.25rem}
h2{margin-top:2rem;padding-bottom:.25rem;border-bottom:1px solid #8884}
h3{margin:1.25rem 0 .25rem;font-size:1rem}
pre{flex:1;white-space:pre-wrap;word-break:break-all;margin:0;padding:.75rem;border:1px solid #8884;border-radius:6px}
.cmd{display:flex;gap:.5rem;align-items:flex-start;margin:.5rem 0 1rem}
button,input{font:inherit;color:inherit;background:transparent;border:1px solid #8888;border-radius:6px}
button{padding:.4rem .8rem;cursor:pointer;min-width:5.5rem}
input{padding:.4rem .6rem;width:min(100%,30rem)}
button:focus-visible,input:focus-visible,a:focus-visible{outline:2px solid #3b82f6;outline-offset:2px}
.note{border-inline-start:4px solid #d97706;padding:.1rem .9rem;margin:.75rem 0}
.muted{opacity:.75;font-size:.92em}
.ok{color:#15803d}
.err{color:#b91c1c}
@media (prefers-color-scheme: dark){.ok{color:#4ade80}.err{color:#f87171}}
.sr-only{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%);white-space:nowrap}
"""

_LANDING_JS = r"""
(function () {
  var PH = document.body.getAttribute('data-placeholder');
  var input = document.getElementById('token');
  var msg = document.getElementById('token-msg');
  var status = document.getElementById('copy-status');
  var cmds = Array.prototype.slice.call(document.querySelectorAll('pre[data-template]'));

  function fill() {
    var t = input.value.trim();
    if (t && !/^[A-Za-z0-9._~-]+$/.test(t)) {
      msg.textContent = 'That does not look like an enrollment token (letters, digits and - _ . ~ only).';
      msg.className = 'err';
      t = '';
    } else {
      msg.textContent = t ? 'Token filled into the commands below. It stays in this page and is not sent anywhere.' : '';
      msg.className = t ? 'ok' : '';
    }
    cmds.forEach(function (pre) {
      var tpl = pre.getAttribute('data-template');
      pre.textContent = t ? tpl.split(PH).join(t) : tpl;
    });
  }
  input.addEventListener('input', fill);

  function announce(text) {
    status.textContent = '';
    setTimeout(function () { status.textContent = text; }, 50);
  }

  // This page is usually opened over plain http from another machine, which browsers do not treat as a
  // secure context, so navigator.clipboard is missing there: fall back to selecting a textarea + execCommand.
  function fallbackCopy(text) {
    var ta = document.createElement('textarea');
    ta.value = text;
    ta.setAttribute('readonly', '');
    ta.style.position = 'fixed';
    ta.style.top = '-1000px';
    document.body.appendChild(ta);
    ta.select();
    var ok = false;
    try { ok = document.execCommand('copy'); } catch (e) { ok = false; }
    document.body.removeChild(ta);
    return ok;
  }

  function done(btn, label, ok) {
    var old = btn.getAttribute('data-text') || btn.textContent;
    btn.setAttribute('data-text', old);
    btn.textContent = ok ? 'Copied' : 'Copy failed';
    announce(ok ? label + ' copied.' : 'Copy failed: select the text and press Ctrl+C.');
    setTimeout(function () { btn.textContent = old; }, 1600);
  }

  document.addEventListener('click', function (ev) {
    var btn = ev.target.closest ? ev.target.closest('button[data-copy]') : null;
    if (!btn) return;
    var target = document.getElementById(btn.getAttribute('data-copy'));
    var text = target ? target.textContent : '';
    var label = btn.getAttribute('data-label') || 'Text';
    if (window.isSecureContext && navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(
        function () { done(btn, label, true); },
        function () { done(btn, label, fallbackCopy(text)); });
    } else {
      done(btn, label, fallbackCopy(text));
    }
  });
})();
"""


def _fmt_mb(size: Any) -> str:
    try:
        return f"{int(size) / (1024 * 1024):.1f} MB"
    except (TypeError, ValueError):
        return "? MB"


@router.get("/", response_class=HTMLResponse, include_in_schema=False)
async def landing(request: Request):
    """The backend has no UI. A browser pointed at the server URL (http://<host>:8000) lands here instead of a bare
    404: the server URL, download links and the install commands for each OS, with a token box that fills the
    commands in the browser (the token never reaches the server), copy buttons that also work over plain http,
    how to check an install and how to uninstall. No auth and no secrets, like the installers."""
    hint = await _server_url_hint(request)
    cmds = _install_commands(hint)
    exe = await _exe_info()
    esc = html.escape

    def block(cid: str, label: str, text: str, templated: bool = True) -> str:
        # Templated blocks carry the original command (with the token placeholder) for the token box to refill.
        tpl = f' data-template="{esc(text, quote=True)}"' if templated else ""
        return (f'<div class="cmd"><pre id="{cid}"{tpl}>{esc(text)}</pre>'
                f'<button type="button" data-copy="{cid}" data-label="{esc(label, quote=True)}" '
                f'aria-label="Copy the {esc(label, quote=True)}">Copy</button></div>')

    if exe:
        sha = str(exe.get("sha256") or "")
        built = f" · built {esc(str(exe['built_at']))}" if exe.get("built_at") else ""
        exe_section = (
            f'<p><a href="{esc(EXE_URL_PATH)}" download>Download {EXE_NAME}</a> '
            f'<span class="muted">v{esc(str(exe.get("version") or "?"))} · {_fmt_mb(exe.get("size"))}{built}</span></p>'
            '<div class="note"><p>The exe is not code-signed and this page is plain HTTP, so the browser may warn that the '
            'download is not secure or not commonly downloaded (choose to keep it), and SmartScreen may stop the first run '
            '(More info → Run anyway). To check the file, run this in PowerShell; it should print <code>True</code>:</p></div>'
            + block("cmd-hash", "checksum command",
                    f'(Get-FileHash "$env:USERPROFILE\\Downloads\\{EXE_NAME}").Hash -eq \'{sha}\'', templated=False)
            + f'<p class="muted">SHA-256: <code>{esc(sha)}</code></p>'
            '<h3>Option A: double-click</h3>'
            '<p>Run the downloaded exe. It asks for administrator rights, then for the server URL and the token '
            '(steps 1 and 2 above), and installs itself as the <code>LPVEAgent</code> service.</p>'
            '<h3>Option B: from an administrator prompt, in the folder with the exe</h3>'
            + block("cmd-exe", "exe install command", f".\\{EXE_NAME} {cmds['windows_exe_args']}")
            + '<h3>Option C: download and install in one go (administrator PowerShell)</h3>'
            + block("cmd-exe-oneliner", "download-and-install command", cmds["windows_exe_command"])
        )
    else:
        exe_section = ("<p>The Windows exe has not been built on this server (run <code>agent/build_exe.ps1</code> "
                       "on the server), so use the Python installer below.</p>")

    body = (
        f'<body data-placeholder="{esc(TOKEN_PLACEHOLDER, quote=True)}">'
        '<h1>Local-PVE agent</h1>'
        '<p class="muted">Install the Local-PVE agent on this machine. If you can open this page from the machine, '
        'the agent can reach the server.</p>'
        '<h2>1. Server URL</h2>'
        + block("server-url", "server URL", hint, templated=False)
        + '<h2>2. Enrollment token</h2>'
        '<p>Create one in the Local-PVE app, on its <strong>Agents</strong> page, on the computer that runs the app. '
        'Tokens are single-use and expire (24 hours by default). Paste it here to fill it into the commands below; '
        'it stays in this page and is not sent anywhere.</p>'
        '<label for="token">Token</label><br>'
        '<input id="token" name="token" autocomplete="off" spellcheck="false" autocapitalize="off" '
        'placeholder="Paste the enrollment token">'
        '<p id="token-msg" aria-live="polite"></p>'
        '<h2>3. Install</h2>'
        '<h3>Windows: lpve-agent.exe (recommended, no Python needed)</h3>'
        + exe_section
        + '<h3>Windows with Python</h3>'
        '<p class="muted">Run in an administrator PowerShell. Needs Python 3.11 or newer; the installer gets Python '
        'through winget if it is missing.</p>'
        + block("cmd-win-py", "Windows Python install command", cmds["windows_command"])
        + '<h3>Linux</h3>'
        '<p class="muted">Runs as root (<code>sudo</code>). Needs python3 3.11 or newer and systemd; the installer adds '
        '<code>python3-venv</code> through apt if it is missing.</p>'
        + block("cmd-linux", "Linux install command", cmds["linux_command"])
        + '<h3>macOS</h3>'
        '<p class="muted">Run in Terminal; it asks for your password (<code>sudo</code>). Needs Python 3.11 or newer '
        'from <a href="https://www.python.org/downloads/macos/">python.org</a> or Homebrew '
        '(<code>brew install python@3.12</code>): the <code>python3</code> that comes with macOS is too old. The agent '
        'runs as a LaunchDaemon (<code>com.localpve.agent</code>).</p>'
        + block("cmd-macos", "macOS install command", cmds["macos_command"])
        + '<div class="note"><p>Screenshots on a Mac need the <strong>Screen Recording</strong> permission: System '
        'Settings → Privacy &amp; Security → Screen &amp; System Audio Recording → +, then add the Python the installer '
        'names at the end. Without it the screenshot shows only the desktop background, or fails. Software updates '
        'of macOS itself on Apple silicon also need an owner\'s password, which the agent does not ask for.</p></div>'
        + '<h2>4. Check that it worked</h2><ul>'
        '<li>The machine shows as <strong>online</strong> on the app\'s Agents page within a few seconds.</li>'
        '<li>Windows: <code>sc query LPVEAgent</code> shows <code>RUNNING</code>. Log: '
        '<code>C:\\ProgramData\\LocalPVE-Agent\\agent.log</code></li>'
        '<li>Linux: <code>systemctl status lpve-agent</code>. Log: <code>/var/log/lpve-agent.log</code></li>'
        '<li>macOS: <code>sudo launchctl print system/com.localpve.agent</code> shows <code>state = running</code>. '
        'Log: <code>/Library/Logs/LocalPVE-Agent/agent.log</code></li>'
        '<li>"credentials rejected" in the log means the agent was deleted or disabled in the app: '
        'install again with a new token.</li></ul>'
        '<h2>Uninstall</h2><ul>'
        f'<li>Exe: <code>"C:\\Program Files\\LocalPVE-Agent\\{EXE_NAME}" uninstall</code> (administrator prompt)</li>'
        '<li>Windows with Python: <code>install-windows.ps1 -Uninstall</code> (administrator PowerShell)</li>'
        '<li>Linux: <code>sudo bash install-linux.sh --uninstall</code></li>'
        '<li>macOS: <code>sudo bash install-macos.sh --uninstall</code></li></ul>'
        '<p>Then remove the agent on the app\'s Agents page as well.</p>'
        '<p id="copy-status" class="sr-only" role="status" aria-live="polite"></p>'
        f'<script>{_LANDING_JS}</script></body>'
    )
    page = ('<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            '<meta name="color-scheme" content="light dark"><title>Install the Local-PVE agent</title>'
            f'<style>{_LANDING_CSS}</style></head>' + body + '</html>')
    return HTMLResponse(page)


@router.get(EXE_URL_PATH)
async def exe_download():
    """The Windows agent as one exe. No auth, like the installers: it holds no secrets (enrollment needs a token)."""
    info = await _exe_info()
    if info is None:
        raise HTTPException(status_code=503, detail="lpve-agent.exe has not been built on this server "
                                                    "(run agent/build_exe.ps1).")
    return FileResponse(_exe_path(), media_type="application/vnd.microsoft.portable-executable", filename=EXE_NAME,
                        headers={"X-Package-Sha256": info["sha256"], "X-Package-Version": info["version"]})


# ── File transfer (Phase 1). Agent-facing: upload (agent -> backend) and download (backend -> agent). ──

async def _stream_to_store(chunks, name: str, agent_id: str, direction: str):
    tstore = get_transfer_store()
    tid, path = tstore.allocate()
    hasher = hashlib.sha256()
    total = 0
    try:
        with open(path, "wb") as fh:
            async for chunk in chunks:
                if not chunk:
                    continue
                total += len(chunk)
                if total > MAX_TRANSFER_BYTES:
                    tstore.discard(path)
                    raise HTTPException(status_code=413, detail="file is larger than the 200 MB limit")
                hasher.update(chunk)
                fh.write(chunk)
    except HTTPException:
        raise
    except Exception:
        tstore.discard(path)
        raise HTTPException(status_code=400, detail="upload failed")
    return tstore.register(tid, name, total, hasher.hexdigest(), agent_id=agent_id, direction=direction)


@router.post("/agents/files")
async def agent_upload(request: Request, store=Depends(get_agent_store)):
    """The agent streams a file here (fs.read); the UI later downloads it with its ticket."""
    agent = await _agent_from_bearer(request.headers.get("authorization"), store)
    if agent is None:
        raise HTTPException(status_code=401, detail="Agent credentials rejected")
    name = unquote(request.headers.get("x-file-name") or "file")
    meta = await _stream_to_store(request.stream(), name, agent["id"], "to_ui")
    return meta


@router.get("/agents/files/{transfer_id}")
async def agent_download(transfer_id: str, request: Request, store=Depends(get_agent_store)):
    """The agent downloads a file the UI staged (fs.write / script.run), scoped to this agent."""
    agent = await _agent_from_bearer(request.headers.get("authorization"), store)
    if agent is None:
        raise HTTPException(status_code=401, detail="Agent credentials rejected")
    hit = get_transfer_store().get(transfer_id, agent_id=agent["id"])
    if hit is None:
        raise HTTPException(status_code=404, detail="transfer not found")
    path, meta = hit
    return FileResponse(path, media_type="application/octet-stream", filename=meta["name"])


# ═════════════════════════════════════════════════════════════════════════════
# UI-facing (ticket). Static paths come before /agents/{agent_id}.
# ═════════════════════════════════════════════════════════════════════════════

@router.get("/agents")
async def list_agents(ticket: str, caller=Depends(get_caller), store=Depends(get_agent_store)):
    agents = await store.list_agents()
    links = await _vm_links(agents, ticket)
    return {"agents": [_agent_out(a, links.get(a["id"])) for a in agents]}


@router.get("/agents/enrollment-tokens")
async def list_tokens(caller=Depends(require_admin), store=Depends(get_agent_store)):
    return {"tokens": [_token_out(t) for t in await store.list_tokens()]}


@router.post("/agents/enrollment-tokens", status_code=201)
async def create_token(body: TokenCreate, caller=Depends(require_admin), store=Depends(get_agent_store)):
    token = new_enrollment_token()
    note = (body.note or "").strip() or None
    row = await store.create_token({
        "id": uuid.uuid4(), "token_hash": sha256_hex(token), "note": note,
        "created_by": caller.get("username"), "created_at": _now(),
        "expires_at": _now() + timedelta(hours=body.expires_hours), "max_uses": body.max_uses,
        "uses": 0, "revoked": False,
    })
    await _audit(store, "agent_token_create", caller.get("username"),
                 {"token_id": row["id"], "note": note, "expires_hours": body.expires_hours,
                  "max_uses": body.max_uses})
    return _token_out(row) | {"token": token}


@router.delete("/agents/enrollment-tokens/{token_id}")
async def revoke_token(token_id: str, caller=Depends(require_admin), store=Depends(get_agent_store)):
    row = await store.revoke_token(token_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Enrollment token not found")
    await _audit(store, "agent_token_revoke", caller.get("username"), {"token_id": row["id"]})
    return _token_out(row)


@router.get("/agents/install-info")
async def install_info(request: Request, caller=Depends(require_admin)):
    hint = await _server_url_hint(request)
    return {"server_url_hint": hint, "token_placeholder": TOKEN_PLACEHOLDER, **_install_commands(hint),
            "windows_exe": await _exe_info()}


@router.post("/agents/{agent_id}/files")
async def ui_upload(agent_id: str, file: UploadFile = File(...), caller=Depends(require_upload),
                    store=Depends(get_agent_store)):
    """The UI uploads a file for an fs.write / script.run on this agent; returns the url the agent downloads from."""
    await _get_agent_or_404(store, agent_id)

    async def chunks():
        while True:
            chunk = await file.read(1024 * 1024)
            if not chunk:
                break
            yield chunk

    meta = await _stream_to_store(chunks(), file.filename or "file", agent_id, "to_agent")
    return {**meta, "url": f"/agents/files/{meta['transfer_id']}"}


@router.get("/agents/{agent_id}/files/{transfer_id}")
async def ui_download(agent_id: str, transfer_id: str, caller=Depends(require_files)):
    """The UI downloads a file an agent produced (fs.read), scoped to that agent."""
    hit = get_transfer_store().get(transfer_id, agent_id=agent_id)
    if hit is None:
        raise HTTPException(status_code=404, detail="transfer not found")
    path, meta = hit
    return FileResponse(path, media_type="application/octet-stream", filename=meta["name"])


async def _get_agent_or_404(store, agent_id: str) -> Dict[str, Any]:
    agent = await store.get_agent(agent_id)
    if agent is None:
        raise HTTPException(status_code=404, detail="Agent not found")
    return agent


@router.get("/agents/{agent_id}")
async def get_agent(agent_id: str, ticket: str, caller=Depends(get_caller), store=Depends(get_agent_store)):
    agent = await _get_agent_or_404(store, agent_id)
    return _agent_out(agent, await _vm_link(agent, ticket), with_info=True)


@router.get("/agents/{agent_id}/config")
async def get_agent_config(agent_id: str, caller=Depends(require_screenshot), store=Depends(get_agent_store)):
    agent = await _get_agent_or_404(store, agent_id)
    return {"config": agent.get("config") or {}}


@router.put("/agents/{agent_id}/config")
async def put_agent_config(agent_id: str, body: ConfigBody, caller=Depends(require_screenshot),
                           store=Depends(get_agent_store)):
    await _get_agent_or_404(store, agent_id)
    try:
        clean = validate_agent_config(body.config)
    except ParamError as e:
        raise HTTPException(status_code=400, detail=str(e))
    updated = await store.update_agent(agent_id, config=clean)
    pushed = await hub.push_config(agent_id, await agent_settings_store.config_for_push(clean, agent_id))
    await _audit(store, "agent_config", caller.get("username"), {"agent_id": agent_id, "config": clean})
    return {"config": (updated or {}).get("config") or {}, "pushed": pushed}


@router.get("/agents/{agent_id}/history")
async def get_agent_history(agent_id: str, since_id: int = 0, limit: int = 200,
                            caller=Depends(require_admin), store=Depends(get_agent_store)):
    """Terminal history rows for an agent (§16), newest first. Admins only — never a grantable operator
    permission; PermissionGate also marks the path admin-only."""
    await _get_agent_or_404(store, agent_id)
    rows = await agent_history_store.get_history_store().recent(agent_id, since_id=since_id, limit=limit)
    return {"items": rows}


@router.patch("/agents/{agent_id}")
async def patch_agent(agent_id: str, body: AgentPatch, ticket: str, caller=Depends(require_admin),
                      store=Depends(get_agent_store)):
    agent = await _get_agent_or_404(store, agent_id)
    fields: Dict[str, Any] = {}
    if body.name is not None:
        name = body.name.strip()
        if not 1 <= len(name) <= 128:
            raise HTTPException(status_code=400, detail="name must be 1-128 characters")
        fields["name"] = name
    if body.enabled is not None:
        fields["enabled"] = body.enabled
    if fields:
        agent = await store.update_agent(agent_id, **fields) or agent
    if body.enabled is False:
        await hub.disconnect(agent_id, 4401, "agent disabled")
    who = caller.get("username")
    if "name" in fields:
        await _audit(store, "agent_rename", who, {"agent_id": agent_id, "name": fields["name"]})
    if "enabled" in fields:
        await _audit(store, "agent_enable" if fields["enabled"] else "agent_disable", who, {"agent_id": agent_id})
    return _agent_out(agent, await _vm_link(agent, ticket))


@router.delete("/agents/{agent_id}")
async def delete_agent(agent_id: str, caller=Depends(require_admin), store=Depends(get_agent_store)):
    agent = await _get_agent_or_404(store, agent_id)
    await store.delete_agent(agent_id)  # first, so a reconnect can't authenticate in between
    try:  # its Agents-settings override (Phase 4), best effort
        await agent_settings_store.get_settings_store().delete(agent_id)
        agent_settings_store.invalidate(agent_id)
    except Exception:
        pass
    await hub.disconnect(agent_id, 4401, "agent removed")
    await _audit(store, "agent_delete", caller.get("username"),
                 {"agent_id": agent_id, "name": agent.get("name"), "hostname": agent.get("hostname")})
    return {"deleted": agent_id}


@router.post("/agents/{agent_id}/actions")
async def run_action(agent_id: str, body: ActionRequest, caller=Depends(get_caller),
                     store=Depends(get_agent_store)):
    if body.action == "rdp.tunnel":
        raise HTTPException(status_code=400, detail="rdp.tunnel is started by the desktop routes only")
    # Status reads: anyone signed in. Everything else: the action's permission (admins: all).
    await require_permission(caller, action_permission(body.action))
    agent = await _get_agent_or_404(store, agent_id)
    params = dict(body.params or {})
    if body.action == "agent.update" and not all(params.get(k) for k in ("url", "sha256", "version")):
        # Fill in the package this server offers. A relative URL: the agent resolves it against
        # its own server_url (and refuses any other origin, since it sends its credentials).
        if (agent.get("info") or {}).get("packaging") == "exe":
            exe = await _exe_info()
            if exe is None:
                raise HTTPException(status_code=503, detail="This agent runs lpve-agent.exe, and the server has no "
                                                            "exe build to update it with (run agent/build_exe.ps1).")
            params.setdefault("url", EXE_URL_PATH)
            params.setdefault("sha256", exe["sha256"])
            params.setdefault("version", exe["version"])
        else:
            pkg = await _package()
            params.setdefault("url", "/agents/package")
            params.setdefault("sha256", pkg["sha256"])
            params.setdefault("version", pkg["version"])
    # Parameters left out take the Agents settings defaults (Phase 4): per-agent override, else global.
    params = await agent_settings_store.apply_defaults(agent, body.action, params)
    try:
        clean = validate_action(body.action, params, agent.get("os"), agent.get("capabilities") or [])
    except ParamError as e:
        raise HTTPException(status_code=400, detail=str(e))
    who = caller.get("username")
    details = audit_details(agent_id, body.action, clean)
    if not agent.get("enabled") or not hub.is_online(agent_id):
        await _audit(store, "agent_action", who, details, status="failure", error="agent offline")
        raise HTTPException(status_code=409, detail="The agent is offline")
    try:
        job = await hub.start_job(agent_id, body.action, clean, requested_by=who)
    except AgentOffline:
        await _audit(store, "agent_action", who, details, status="failure", error="agent offline")
        raise HTTPException(status_code=409, detail="The agent is offline")
    await _audit(store, "agent_action", who, details | {"job_id": job.id})
    await hub.wait(job, body.wait_s)
    out: Dict[str, Any] = {"job_id": job.id, "status": job.status}
    if job.result is not None:
        out["result"] = job.result
    if job.error is not None:
        out["error"] = job.error
    return out


@router.get("/agents/{agent_id}/jobs/{job_id}")
async def get_job(agent_id: str, job_id: str, since: int = Query(0, ge=0), caller=Depends(get_caller)):
    job = hub.get_job(agent_id, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found (jobs are kept 15 min after they end)")
    await require_permission(caller, action_permission(job.action))  # its output: same rule as running it
    return job.to_dict(since)


@router.post("/agents/{agent_id}/jobs/{job_id}/cancel")
async def cancel_job(agent_id: str, job_id: str, caller=Depends(get_caller), store=Depends(get_agent_store)):
    job = hub.get_job(agent_id, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    await require_permission(caller, action_permission(job.action))
    if caller.get("role") != "admin" and job.requested_by != caller.get("username"):
        raise HTTPException(status_code=403, detail="Only an administrator can cancel someone else's job.")
    cancelled = await hub.cancel(job)
    if cancelled:
        await _audit(store, "agent_action_cancel", caller.get("username"),
                     {"agent_id": agent_id, "job_id": job_id, "action": job.action})
    return {"job_id": job.id, "status": job.status}


# Agents settings (Phase 4): /agent-settings routes (their own paths, so the order here doesn't matter).
from Modules.routes.agent_settings import router as _agent_settings_router  # noqa: E402

router.include_router(_agent_settings_router)
