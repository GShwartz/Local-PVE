"""
Local-PVE agents: enrollment, the agent WebSocket, the update package, the installers, and the
UI routes (list, detail, rename/disable/remove, actions and jobs, enrollment tokens, install
commands). Contract: docs/AGENTS_DESIGN.md §3-§4.

Auth:
- Agent-facing routes use the agent's own credentials (Bearer `agent_id.secret`), or a one-time
  enrollment token for /agents/enroll. The installers are public (they hold no secrets).
- UI routes take the usual `ticket` (+ `csrf_token`) query params. The caller and role come
  from `pve_lookup.resolve_caller` (live-ticket check + role_for_ticket, cached 60 s; 401 on a bad
  ticket). Viewer+ may list agents and read one; everything else is admin-only.

Every write and every action request is audit-logged; audit failures never fail a request.
Not the QEMU guest agent (that is services/agent_service.py).
"""
from __future__ import annotations

import asyncio
import hashlib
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
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

from Modules.services import pve_lookup
from Modules.services.agent_hub import AgentOffline, hub
from Modules.services.agent_store import get_agent_store
from Modules.services.agent_transfers import MAX_TRANSFER_BYTES, get_transfer_store
from Modules.services.agents_pure import (
    ParamError, audit_details, hello_fields, hello_info, match_vm, new_agent_secret,
    new_enrollment_token, normalize_macs, parse_bearer, sha256_hex, validate_action, validate_agent_config,
    verify_secret,
)

router = APIRouter()

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
AGENT_DIR = os.path.join(REPO_ROOT, "agent")
INSTALLERS = {"windows": "install-windows.ps1", "linux": "install-linux.sh"}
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
    }
    if with_info:
        out["info"] = agent.get("info")
    return out


async def _vms_for(agents: List[Dict[str, Any]], ticket: str) -> List[Dict[str, Any]]:
    if not any(a.get("macs") for a in agents):
        return []
    return await pve_lookup.vm_mac_index(ticket)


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
    useless to another machine, so it becomes this machine's LAN address."""
    scheme, host = _base_from_headers(request.headers, request.url.scheme)
    parts = urlsplit(f"//{host}") if host else None
    name = parts.hostname if parts else request.url.hostname
    try:
        port = parts.port if parts else request.url.port
    except ValueError:
        port = None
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
    return {"windows_command": win, "linux_command": linux, "windows_exe_command": exe,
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
    if os_ not in ("windows", "linux") or not hostname:
        raise HTTPException(status_code=400, detail="hostname and os (windows|linux) are required")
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
        await conn.send({"type": "welcome", "agent_id": agent_id,
                         "name": agent.get("name") or hello.get("hostname") or agent_id})
        # Push the stored per-agent config so watchers resume after a restart (Phase 1).
        await conn.send({"type": "config", "config": agent.get("config") or {}})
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
        raise HTTPException(status_code=404, detail="Unknown OS (windows or linux)")
    path = os.path.join(AGENT_DIR, "install", name)
    try:
        data = await asyncio.to_thread(lambda: open(path, "rb").read())
    except OSError:
        raise HTTPException(status_code=503, detail="The installer is not available on this server.")
    if os_name == "linux":
        data = data.replace(b"\r\n", b"\n")  # a CRLF checkout would break bash
    return Response(data, media_type="text/plain; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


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
    vms = await _vms_for(agents, ticket)
    return {"agents": [_agent_out(a, match_vm(a.get("macs") or [], vms)) for a in agents]}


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
async def ui_upload(agent_id: str, file: UploadFile = File(...), caller=Depends(require_admin),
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
async def ui_download(agent_id: str, transfer_id: str, caller=Depends(require_admin)):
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
    vms = await _vms_for([agent], ticket)
    return _agent_out(agent, match_vm(agent.get("macs") or [], vms), with_info=True)


@router.get("/agents/{agent_id}/config")
async def get_agent_config(agent_id: str, caller=Depends(require_admin), store=Depends(get_agent_store)):
    agent = await _get_agent_or_404(store, agent_id)
    return {"config": agent.get("config") or {}}


@router.put("/agents/{agent_id}/config")
async def put_agent_config(agent_id: str, body: ConfigBody, caller=Depends(require_admin),
                           store=Depends(get_agent_store)):
    await _get_agent_or_404(store, agent_id)
    try:
        clean = validate_agent_config(body.config)
    except ParamError as e:
        raise HTTPException(status_code=400, detail=str(e))
    updated = await store.update_agent(agent_id, config=clean)
    pushed = await hub.push_config(agent_id, clean)
    await _audit(store, "agent_config", caller.get("username"), {"agent_id": agent_id, "config": clean})
    return {"config": (updated or {}).get("config") or {}, "pushed": pushed}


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
    vms = await _vms_for([agent], ticket)
    return _agent_out(agent, match_vm(agent.get("macs") or [], vms))


@router.delete("/agents/{agent_id}")
async def delete_agent(agent_id: str, caller=Depends(require_admin), store=Depends(get_agent_store)):
    agent = await _get_agent_or_404(store, agent_id)
    await store.delete_agent(agent_id)  # first, so a reconnect can't authenticate in between
    await hub.disconnect(agent_id, 4401, "agent removed")
    await _audit(store, "agent_delete", caller.get("username"),
                 {"agent_id": agent_id, "name": agent.get("name"), "hostname": agent.get("hostname")})
    return {"deleted": agent_id}


@router.post("/agents/{agent_id}/actions")
async def run_action(agent_id: str, body: ActionRequest, caller=Depends(require_admin),
                     store=Depends(get_agent_store)):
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
async def get_job(agent_id: str, job_id: str, since: int = Query(0, ge=0), caller=Depends(require_admin)):
    job = hub.get_job(agent_id, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found (jobs are kept 15 min after they end)")
    return job.to_dict(since)


@router.post("/agents/{agent_id}/jobs/{job_id}/cancel")
async def cancel_job(agent_id: str, job_id: str, caller=Depends(require_admin), store=Depends(get_agent_store)):
    job = hub.get_job(agent_id, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    cancelled = await hub.cancel(job)
    if cancelled:
        await _audit(store, "agent_action_cancel", caller.get("username"),
                     {"agent_id": agent_id, "job_id": job_id, "action": job.action})
    return {"job_id": job.id, "status": job.status}
