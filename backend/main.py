from dotenv import load_dotenv
load_dotenv()

from fastapi import FastAPI, Depends, HTTPException, WebSocket, WebSocketDisconnect, Query, Body, UploadFile, File
from contextlib import asynccontextmanager
from typing import Optional
from datetime import datetime, timedelta, timezone
from urllib.parse import quote_plus
from fastapi.middleware.cors import CORSMiddleware
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, update as sa_update
import websockets
import uvicorn
import asyncio
import ssl
import os
import re
import json
import uuid

from Modules.logger import init_logger
from Modules.models import (
    LoginRequest,
    AuthResponse,
    VMCreateRequest,
    VMUpdateRequest,
    VMCloneRequest,
    VMDiskAddRequest,
)
from Modules.services.auth_service import AuthService, ProxmoxUnreachable
from Modules.services.app_auth_pure import (
    APP_CSRF_PLACEHOLDER, app_session_allowed, is_app_token, remembered_max_age_days, ticket_from_query, utcnow,
)
from Modules.services.app_auth_service import (
    check_local, check_remembered, forget_if_password_matches, issue_session as issue_app_session, note_proxmox,
    remember_proxmox_login, throttle as app_auth_throttle,
)
from Modules.services.app_auth_store import get_app_auth_store
from Modules.services.permissions_pure import refusal as permission_refusal, route_permission
from Modules.services.permissions_store import caller_can, permissions_for
from Modules.services.vm_service import VMService
from Modules.services.snapshot_service import SnapshotService
from Modules.services.disk_service import DiskService
from Modules.services.task_service import TaskService
from Modules.services.vnc_service import VNCService
from Modules.database.connection import get_db, init_db, close_db, validate_db_connection
from Modules.services.db_service import (
    log_action,
    get_audit_logs,
    get_vm_metadata,
    upsert_vm_metadata,
    create_session,
    get_disk_metadata,
    upsert_disk_metadata,
    get_user_by_username,
    create_app_user,
)
from Modules.database.db_models import AppUser

class DiskExpandRequest(BaseModel):
    new_size: int  # GB

# ── User helpers directory ────────────────────────────────────────────────────

HELPERS_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'helpers', 'users')

def _ensure_user_dir(user_dir_id: str) -> str:
    """Create helpers/users/<user_dir_id>/ if it doesn't exist. Returns the full path."""
    path = os.path.join(HELPERS_ROOT, user_dir_id)
    os.makedirs(path, exist_ok=True)
    return path

def _get_or_create_user_dir(username: str) -> str:
    """
    Deterministically map a username to a user_<9-char-uuid> directory.
    The mapping is persisted in helpers/users/index.json so the same user
    always gets the same directory across restarts.
    """
    os.makedirs(HELPERS_ROOT, exist_ok=True)
    index_path = os.path.join(HELPERS_ROOT, 'index.json')
    try:
        with open(index_path, 'r', encoding='utf-8') as f:
            index: dict = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        index = {}

    if username not in index:
        index[username] = f"user_{uuid.uuid4().hex[:9]}"
        with open(index_path, 'w', encoding='utf-8') as f:
            json.dump(index, f, indent=2)

    user_dir_id = index[username]
    _ensure_user_dir(user_dir_id)
    return user_dir_id


# Logging setup
log_file = os.path.join(os.path.dirname(__file__), 'local-pve.log')
if not os.path.exists(log_file):
    with open(log_file, 'w'):
        pass
logger = init_logger(log_file, __name__)

# Pydantic model for snapshot requests
class SnapRequest(BaseModel):
    snapname: str
    description: str = ""
    vmstate: int = 0

# ── Image path validation ────────────────────────────────────────────────────

def _check_image_paths() -> None:
    """
    Validate that the configured qcow2 and ISO image directories exist on the
    host running the backend.  Logs a WARNING for each missing path so the
    operator knows to create the directory or update Settings before using the
    affected features.  Never raises — missing paths are non-fatal at startup.
    """
    paths = {
        "qcow2 images": os.getenv("QCOW2_IMAGES_PATH", "/var/lib/vz/images"),
        "ISO images":   os.getenv("ISO_IMAGES_PATH",   "/var/lib/vz/template/iso"),
    }
    for label, path in paths.items():
        if os.path.isdir(path):
            logger.info(f"Image path OK [{label}]: {path}")
        else:
            logger.warning(
                f"Image path NOT FOUND [{label}]: {path}  "
                f"— create the directory or update the path in Settings."
            )

# FastAPI app
def _ignore_proactor_reset(loop: asyncio.AbstractEventLoop, context: dict) -> None:
    """
    Windows only. When a peer resets a socket (a browser closing a console tab or dropping a
    keep-alive connection, or Proxmox ending a VNC session), the Proactor loop's
    _call_connection_lost() calls shutdown() on the dead socket and logs
    "ConnectionResetError: [WinError 10054]" with a traceback. Nothing is wrong (the connection
    is already gone), so drop exactly that case and pass everything else to the default handler.
    """
    exc = context.get("exception")
    if isinstance(exc, ConnectionResetError) and "_call_connection_lost" in repr(context.get("handle", "")):
        return
    loop.default_exception_handler(context)


@asynccontextmanager
async def lifespan(app: FastAPI):
    if os.name == "nt":
        asyncio.get_running_loop().set_exception_handler(_ignore_proactor_reset)
    await validate_db_connection()  # abort early with a clear message if DB is unreachable
    await init_db()                 # creates all tables on first run
    _check_image_paths()            # warn if qcow2 / ISO directories are missing
    from Modules.services.db_retention import retention_loop
    retention = asyncio.create_task(retention_loop())  # Settings → Database retention: 2 min after start, every 6 h
    yield
    retention.cancel()
    await close_db()                # disposes connection pool on shutdown

app = FastAPI(title="Proxmox Controller API", lifespan=lifespan)

class PermissionGate:
    """Role-based access for the Proxmox-facing routes (services/permissions_pure.route_permission): admins may do
    everything, operators what an admin ticked for them, viewers nothing that changes state. Reads pass untouched.
    The agents and desktop routes check in the route (the permission depends on the body). A refused HTTP request
    gets 403 {detail, code: 'forbidden', permission}; a refused WebSocket is closed with 4403 before it is accepted.
    Added before AppSessionGate, so it runs inside it (agents-only tokens never reach these routes)."""

    def __init__(self, app):
        self.app = app

    async def _refuse(self, scope, receive, send, status: int, detail: str, permission: Optional[str] = None):
        if scope["type"] == "websocket":
            code = 4403 if status == 403 else 4401 if status == 401 else 1011
            await send({"type": "websocket.close", "code": code, "reason": detail[:120]})
            return
        from fastapi.responses import JSONResponse
        body = {"detail": detail}
        if status == 403:
            body.update(code="forbidden", permission=permission)
        await JSONResponse(status_code=status, content=body)(scope, receive, send)

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            method = "WS" if scope["type"] == "websocket" else scope.get("method", "")
            key = route_permission(method, scope.get("path", ""))
            if key is not None:
                ticket = ticket_from_query(scope.get("query_string", b""))
                if not ticket:
                    return await self._refuse(scope, receive, send, 401, "Not signed in")
                from Modules.services import pve_lookup
                try:
                    caller = await pve_lookup.resolve_caller(ticket)
                except HTTPException as e:
                    return await self._refuse(scope, receive, send, e.status_code, str(e.detail))
                if not await caller_can(caller, key):
                    return await self._refuse(scope, receive, send, 403, permission_refusal(key), key)
        await self.app(scope, receive, send)


app.add_middleware(PermissionGate)


class AppSessionGate:
    """App session tokens (`LPVE:`, agents-only sign-in without a Proxmox ticket) may only reach the routes in
    app_auth_pure.APP_SESSION_PREFIXES (agents, agent settings, preferences, audit log, local accounts, auth).
    Everything else proxies Proxmox, so it answers 403 for them (HTTP) or refuses the WebSocket, before the
    token could be forwarded to Proxmox. Requests with a Proxmox ticket or no ticket pass untouched.
    Added before CORS so CORS stays the outermost layer and the 403 carries CORS headers."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket") and not app_session_allowed(scope.get("path", "")):
            if is_app_token(ticket_from_query(scope.get("query_string", b""))):
                if scope["type"] == "websocket":
                    await send({"type": "websocket.close", "code": 4403, "reason": "needs a Proxmox sign-in"})
                    return
                from fastapi.responses import JSONResponse
                resp = JSONResponse(status_code=403, content={
                    "detail": "This needs a Proxmox sign-in. You're signed in for agents only.",
                    "code": "agents_only"})
                await resp(scope, receive, send)
                return
        await self.app(scope, receive, send)


app.add_middleware(AppSessionGate)

# CORS — must be added before any other middleware so error responses also carry CORS headers.
# CORS_ORIGINS (comma-separated) replaces the dev defaults, e.g. for a frontend that calls the
# backend directly (VITE_API_BASE=http://host:8000). The Docker frontend needs none: it proxies
# /api on its own origin.
_CORS_ORIGINS = [o.strip().rstrip("/") for o in
                 (os.getenv("CORS_ORIGINS") or "http://localhost:5173,http://localhost:5174").split(",")
                 if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["*"],
)

# Include console routers
from Modules.routes.console import router as console_router
from Modules.routes.firewall import router as firewall_router
from Modules.routes.preferences import router as preferences_router
from Modules.routes.pve_users import router as pve_users_router, get_user_admin_service
from Modules.routes.agents import router as agents_router
from Modules.routes.ssh import router as ssh_router
from Modules.routes.app_auth import router as app_auth_router
from Modules.routes.desktop import router as desktop_router
from Modules.routes.permissions import router as permissions_router
from Modules.services.pve_users import UserPayloadError, display_name, to_userid
# from Modules.routes.console_ws import router as console_ws_router  # Conflicts with main.py WebSocket
app.include_router(console_router)
app.include_router(firewall_router)
app.include_router(preferences_router)
app.include_router(pve_users_router)
app.include_router(agents_router)   # Local-PVE agents (docs/AGENTS_DESIGN.md §4)
app.include_router(ssh_router)      # Remote SSH relay (§4.4)
app.include_router(app_auth_router) # sign-in without Proxmox, local accounts
app.include_router(permissions_router)  # role-based access: catalog + per-user operator permissions
app.include_router(desktop_router)  # Remote Desktop (docs/REMOTE_DESKTOP_DESIGN.md §16)
from Modules.routes.db_settings import router as db_settings_router
app.include_router(db_settings_router)  # Settings → Database (sizing, pool, retention)
from Modules.routes.autoinstall import router as autoinstall_router
app.include_router(autoinstall_router)  # Create VM unattended install: preseed over HTTP, installer info
from Modules.routes.integrations import router as integrations_router
app.include_router(integrations_router)  # Integrations → Portainer tools host (bootstrap.sh over SSH or an agent)
from Modules.routes.lxc import router as lxc_router
app.include_router(lxc_router)  # Create LXC Container: templates, catalog download, create
# Datacenter / PVE Management (sidebar drop-downs, 2026-12-06): all under /pve/* (writes admin-only, see permissions_pure)
from Modules.routes import (pve_overview, pve_datacenter, pve_acme, pve_access, pve_updates, pve_network,
                            pve_storage, pve_disks, pve_ceph, pve_tasks)
for _pve_mod in (pve_overview, pve_datacenter, pve_acme, pve_access, pve_updates, pve_network,
                 pve_storage, pve_disks, pve_ceph, pve_tasks):
    app.include_router(_pve_mod.router)
# app.include_router(console_ws_router)

# Dependency providers
def get_auth_service() -> AuthService:
    return AuthService(log_file=log_file)


def get_vm_service() -> VMService:
    return VMService(log_file=log_file)


def get_snapshot_service() -> SnapshotService:
    return SnapshotService(log_file=log_file)


def get_disk_service() -> DiskService:
    return DiskService(log_file=log_file)


def get_task_service() -> TaskService:
    return TaskService(log_file=log_file)


def get_vnc_service() -> VNCService:
    return VNCService(log_file=log_file)

# Endpoints

PROXMOX_DOWN_REFUSED = ("Proxmox is unreachable, so only agent sign-in works right now: a local agent account, or a "
                        "Proxmox user who signed in here successfully within the last {days} days.")
OFFLINE_THROTTLED = "Too many failed sign-in attempts for this name. Wait a few minutes, then try again."


async def _audit_login_failure(db: AsyncSession, username: str, error: str, details: dict) -> None:
    """Failure entries must survive the HTTPException (get_db rolls back when the route raises)."""
    try:
        await log_action(db, action="login", username=username, status="failure", error_message=error, details=details)
        await db.commit()
    except Exception as e:
        logger.warning(f"Audit log failed for refused login: {e}")


@app.post("/login")
async def login(
    login_data: LoginRequest,
    auth: AuthService = Depends(get_auth_service),
    db: AsyncSession = Depends(get_db),
    app_store=Depends(get_app_auth_store),
):
    """Sign in. Order (docs: services/app_auth_pure.py):
    1. Proxmox (the name as a Proxmox user). Success: a normal session; the password is remembered
       (salted scrypt) for agents-only sign-in during a Proxmox outage.
    2. Otherwise a local agent-only account (with or without Proxmox) -> agents-only app session.
    3. Proxmox unreachable (not a 401): the remembered login -> agents-only app session, last known role.
    4. Proxmox reachable: a legacy app_users account through PROXMOX_USER (as before).
    What the user may do comes from the role (and an operator's permissions), never from a choice at sign-in:
    a `mode` sent by an older client is ignored.
    """
    from fastapi.responses import JSONResponse

    auth_response = None
    legacy_login = False
    role = 'viewer'
    username = login_data.username.strip()
    password = login_data.password
    proxmox_userid = None
    proxmox_down = False
    proxmox_rejected = False  # a real Proxmox 401 for this name and password
    try:
        # 'gil' -> gil@<PROXMOX_USER_REALM>; 'root@pam' as typed. None: not a valid Proxmox name
        # (e.g. a legacy app user with a space), so only the local/legacy checks below can match it.
        proxmox_userid = to_userid(username)
    except UserPayloadError:
        pass

    # 1. A real Proxmox user. The app role comes from that user's own privileges, so Proxmox
    #    enforces it (Administrator -> admin, VM power rights -> operator, else viewer).
    if proxmox_userid:
        try:
            auth_response = await run_in_threadpool(auth.login, proxmox_userid, password)
            role = await run_in_threadpool(get_user_admin_service().role_for_ticket, auth_response["ticket"])
            username = display_name(proxmox_userid)
            note_proxmox(True)
        except ProxmoxUnreachable:
            auth_response = None
            proxmox_down = True
            note_proxmox(False)
        except HTTPException as e:
            auth_response = None
            proxmox_rejected = e.status_code == 401
        except Exception:
            auth_response = None

    if auth_response is not None:
        # Remember this password (salted, slow hash) for agents-only sign-in while Proxmox is down.
        try:
            await remember_proxmox_login(app_store, proxmox_userid, username, password, role)
        except Exception as e:
            logger.warning(f"Couldn't remember the login for offline use: {type(e).__name__}")
    else:
        if proxmox_rejected:
            # Proxmox says no. If the remembered password is this one, it isn't valid in Proxmox any more.
            try:
                if await forget_if_password_matches(app_store, proxmox_userid, password):
                    logger.info(f"Remembered login dropped after a Proxmox 401: {proxmox_userid}")
            except Exception as e:
                logger.warning(f"Remembered-login check failed: {type(e).__name__}")

        # 2./3. Agents-only sign-in: a local account (any time), or the remembered login (Proxmox down only).
        session = None
        if app_auth_throttle.blocked(username):
            if proxmox_down or '@' not in username:
                await _audit_login_failure(db, username, "throttled", {"proxmox": "down" if proxmox_down else "up"})
                raise HTTPException(status_code=429, detail=OFFLINE_THROTTLED)
        else:
            try:
                local = await check_local(app_store, username, password) if '@' not in username else None
                if local:
                    session = {"username": local["username"], "userid": None, "role": local["role"], "kind": "local"}
                    try:
                        await app_store.update_local(local["id"], last_login=utcnow())
                    except Exception:
                        pass
                elif proxmox_down and proxmox_userid:
                    remembered = await check_remembered(app_store, proxmox_userid, password)
                    if remembered:
                        session = {"username": display_name(proxmox_userid), "userid": proxmox_userid,
                                   "role": remembered["role"], "kind": "offline"}
            except Exception as e:
                logger.warning(f"Agents-only sign-in check failed: {type(e).__name__}")
            if session is None and (proxmox_down or '@' not in username):
                app_auth_throttle.fail(username)

        if session is not None:
            app_auth_throttle.reset(username)
            return await _agents_only_login(login_data, db, app_store, session, proxmox_down)

        if proxmox_down:
            await _audit_login_failure(db, username, "Proxmox unreachable; no agents-only sign-in matched",
                                       {"proxmox": "down"})
            raise HTTPException(status_code=401, detail=PROXMOX_DOWN_REFUSED.format(days=remembered_max_age_days()))

        # 4. Legacy app user (app_users table): signs in through the shared PROXMOX_USER account,
        #    with the role stored in the table. User Management can move them to Proxmox users.
        if '@' not in login_data.username:
            app_user = await get_user_by_username(db, login_data.username)
            if app_user and app_user.is_active:
                if app_user.password_hash == _hash_password(password):
                    role = app_user.role  # use role from app_users table
                    legacy_login = True
                    # Authenticate via admin Proxmox account on behalf of the app user
                    proxmox_user = os.getenv('PROXMOX_USER', 'app@pve')
                    proxmox_password = os.getenv('PROXMOX_PASSWORD', '')
                    try:
                        auth_response = auth.login(proxmox_user, proxmox_password)
                    except ProxmoxUnreachable:
                        raise HTTPException(status_code=401, detail=PROXMOX_DOWN_REFUSED.format(days=remembered_max_age_days()))
                    except Exception as admin_err:
                        raise HTTPException(status_code=401, detail=f"Admin Proxmox login failed: {admin_err}")
                else:
                    raise HTTPException(status_code=401, detail="Invalid credentials")
            else:
                raise HTTPException(status_code=401, detail="Invalid credentials")
        else:
            raise HTTPException(status_code=401, detail="Proxmox authentication failed")

    if auth_response is None:
        raise HTTPException(status_code=401, detail="Authentication failed")
    # The Proxmox account the session really acts as.
    acting_user = os.getenv('PROXMOX_USER', 'app@pve') if legacy_login else proxmox_userid

    # What this user may do: every permission for admins, none for viewers, the saved list for operators.
    permissions = await permissions_for({"username": username, "role": role})

    # Create / resolve user helpers directory
    user_dir = _get_or_create_user_dir(username)

    # A legacy sign-in acts through the shared account: record whose ticket this is, so the backend's own
    # role checks (agents, remote desktop) see the app account and its role (pve_lookup.legacy_caller).
    if legacy_login:
        try:
            await _record_legacy_ticket(app_store, auth_response["ticket"], username)
        except Exception as e:
            logger.warning(f"Couldn't record the legacy sign-in: {type(e).__name__}")

    # Store session server-side
    try:
        await create_session(
            db,
            proxmox_ticket=auth_response["ticket"],
            proxmox_csrf_token=auth_response["csrf_token"],
            proxmox_username=acting_user,
        )
        await log_action(db, action="login", username=username,
                         details={"proxmox_user": acting_user, "role": role, "user_dir": user_dir, "legacy": legacy_login,
                                  "session": "proxmox"})
    except Exception as e:
        logger.warning(f"Audit log failed for login: {e}")

    # Create response with Proxmox cookies for console access
    response = JSONResponse(content={**auth_response, "role": role, "user_dir": user_dir, "username": username,
                                     "legacy": legacy_login, "session": "proxmox",
                                     "agents_only": False, "permissions": permissions})

    # Set Proxmox authentication cookies for console
    # This allows the console to work without separate Proxmox login
    proxmox_host = os.getenv('PROXMOX_HOST', 'pve.home.lab')

    response.set_cookie(
        key="PVEAuthCookie",
        value=auth_response["ticket"],
        domain=proxmox_host,
        path="/",
        secure=True,
        httponly=True,
        samesite="none",
        max_age=7200  # 2 hours
    )

    response.set_cookie(
        key="CSRFPreventionToken",
        value=auth_response["csrf_token"],
        domain=proxmox_host,
        path="/",
        secure=True,
        httponly=False,
        samesite="none",
        max_age=7200  # 2 hours
    )

    return response


async def _agents_only_login(login_data: LoginRequest, db: AsyncSession, app_store, session: dict,
                             proxmox_down: bool) -> dict:
    """An app session (no Proxmox ticket): local account, or remembered login while Proxmox is down."""
    username, role, kind = session["username"], session["role"], session["kind"]
    details = {"role": role, "session": kind, "proxmox": "down" if proxmox_down else "up"}
    issued = await issue_app_session(app_store, username=username, userid=session["userid"], role=role, kind=kind)
    try:
        await log_action(db, action="login", username=username, details=details)
    except Exception as e:
        logger.warning(f"Audit log failed for login: {e}")
    return {**issued, "role": role, "username": username, "legacy": False,
            "session": kind, "agents_only": True, "proxmox": "down" if proxmox_down else "up",
            "permissions": await permissions_for({"username": username, "role": role})}


LEGACY_TICKET_TTL = timedelta(hours=2, minutes=5)  # Proxmox tickets live 2 h


async def _record_legacy_ticket(app_store, ticket: str, username: str) -> None:
    from Modules.services.pve_lookup import legacy_ticket_hash
    now = utcnow()
    await app_store.add_legacy_session(legacy_ticket_hash(ticket), username, now, now + LEGACY_TICKET_TTL)


@app.post("/auth/renew")
async def renew_auth(
    ticket: str,
    auth: AuthService = Depends(get_auth_service),
    app_store=Depends(get_app_auth_store),
):
    """Trade a still-valid Proxmox ticket for a fresh one (tickets expire after 2 hours).

    Proxmox accepts a valid ticket in place of the password, which is how its own web UI stays
    logged in, so no stored admin credentials are involved. Fails with 401 once the ticket expired.
    An app session token (`LPVE:`, agents-only sign-in) is checked and kept alive instead; it comes
    back unchanged (30 min idle, 12 h at most).
    """
    if is_app_token(ticket):
        from Modules.services.app_auth_store import resolve_app_session
        row = await resolve_app_session(ticket)
        if row is None:
            raise HTTPException(status_code=401, detail="Session expired or signed out; sign in again")
        return {"ticket": ticket, "csrf_token": APP_CSRF_PLACEHOLDER}
    # Ticket format: PVE:<user@realm>:<hex timestamp>::<signature>
    parts = ticket.split(":")
    if len(parts) < 3 or parts[0] != "PVE" or "@" not in parts[1]:
        raise HTTPException(status_code=400, detail="Not a Proxmox ticket")
    try:
        fresh = await run_in_threadpool(auth.login, parts[1], ticket)
    except ProxmoxUnreachable:
        raise HTTPException(status_code=503, detail="Proxmox is unreachable; the session is kept until it can renew")
    except HTTPException:
        raise HTTPException(status_code=401, detail="Ticket expired or invalid; log in again")
    # A legacy sign-in keeps its app account on the new ticket (only while that account is still active).
    from Modules.services.pve_lookup import legacy_caller
    try:
        legacy = await legacy_caller(ticket, parts[1])
    except HTTPException:
        raise HTTPException(status_code=401, detail="This app account is deactivated; sign in again")
    if legacy is not None:
        try:
            await _record_legacy_ticket(app_store, fresh["ticket"], legacy["username"])
        except Exception as e:
            logger.warning(f"Couldn't carry the legacy sign-in over: {type(e).__name__}")
    # The sign-in record follows the ticket, so /auth/logout can still end it (a new ticket lives 2 h).
    try:
        await app_store.renew_proxmox_session(ticket, fresh["ticket"], fresh.get("csrf_token") or "",
                                              datetime.now(timezone.utc) + timedelta(hours=2))
    except Exception as e:
        logger.warning(f"Couldn't carry the sign-in record over: {type(e).__name__}")
    return fresh


@app.post("/auth/refresh")
async def refresh_auth(
    auth: AuthService = Depends(get_auth_service),
):
    """Re-authenticate using admin Proxmox credentials.
    Called by the frontend when a stale ticket is detected (e.g. after backend restart).
    """
    proxmox_user = os.getenv('PROXMOX_USER', 'app@pve')
    proxmox_password = os.getenv('PROXMOX_PASSWORD', '')
    try:
        auth_response = auth.login(proxmox_user, proxmox_password)
        return auth_response
    except Exception:
        raise HTTPException(status_code=401, detail="Token refresh failed")


@app.get("/vms/{node}")
async def list_vms(
    node: str,
    csrf_token: str,
    ticket: str,
    svc: VMService = Depends(get_vm_service),
):
    return await svc.get_vms(node, csrf_token, ticket)

@app.get("/task/{node}/{upid}")
async def get_task_status(
    node: str,
    upid: str,
    csrf_token: str,
    ticket: str,
    svc: TaskService = Depends(get_task_service),
):
    return svc.get_task_status(node, upid, csrf_token, ticket)

@app.get("/vm/{node}/qemu/{vmid}/status")
async def get_vm_status(
    node: str,
    vmid: int,
    csrf_token: str,
    ticket: str,
    svc: VMService = Depends(get_vm_service),
):
    data = svc.get_vm_status_current(node, vmid, csrf_token, ticket)
    # qmpstatus tells a paused VM ("paused") from a running one; status is "running" for both.
    return {"status": data.get("status", ""), "qmpstatus": data.get("qmpstatus")}

@app.get("/vm/{node}/qemu/{vmid}/config")
async def get_vm_config(
    node: str,
    vmid: int,
    csrf_token: str,
    ticket: str,
    svc: VMService = Depends(get_vm_service),
):
    try:
        config = svc.get_vm_config(node, vmid, ticket)

        # ✅ Sort NICs and Disks by their numeric suffix
        def sort_key(item):
            key = item[0]
            # Patterns to sort: net0, scsi0, virtio1, sata2, ide3
            patterns = ("net", "scsi", "virtio", "sata", "ide")
            for p in patterns:
                if key.startswith(p) and key[len(p):].isdigit():
                    return (0, p, int(key[len(p):]))
            return (1, key, 0)  # Non-matching keys go later, sorted by name

        sorted_config = dict(sorted(config.items(), key=sort_key))

        # HDD sizes for summary
        disks = []
        for key, value in sorted_config.items():
            if any(key.startswith(prefix) for prefix in ("ide", "sata", "scsi", "virtio")) and isinstance(value, str):
                if "cdrom" not in value:
                    m = re.search(r'size=(\d+[KMGT]?)', value)
                    if m:
                        disks.append(m.group(1))

        return {
            "vmid": vmid,
            "name": sorted_config.get("name", f"VM {vmid}"),
            "cores": sorted_config.get("cores", 0),
            "memory": sorted_config.get("memory", 0),
            "ostype": sorted_config.get("ostype", "unknown"),
            "hdd_sizes": ", ".join(disks) if disks else "N/A",
            "num_hdd": len(disks),
            "hdd_free": "N/A",
            "ip_address": "N/A",
            "status": svc.get_vm_status(node, vmid, csrf_token, ticket),
            "config": sorted_config,
        }
    except HTTPException as e:
        raise HTTPException(status_code=e.status_code, detail=f"Failed to fetch VM config: {e.detail}")
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Unexpected error: {e}")

@app.post("/vm/{node}/qemu/{vmid}/update_config")
async def update_vm_config(
    node: str,
    vmid: int,
    updates: VMUpdateRequest,
    csrf_token: str,
    ticket: str,
    svc: VMService = Depends(get_vm_service),
    db: AsyncSession = Depends(get_db),
):
    try:
        result = svc.update_vm_config(node, vmid, updates, csrf_token, ticket)
        try:
            await log_action(db, action="vm_config_update", node=node, vmid=vmid,
                             details={"updates": updates.model_dump(exclude_none=True)})
        except Exception as e:
            logger.warning(f"Audit log failed for vm_config_update: {e}")
        return result
    except HTTPException as e:
        raise HTTPException(status_code=e.status_code, detail=f"Failed to update VM config: {e.detail}")
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Unexpected error: {e}")

@app.get("/vm/{node}/qemu/{vmid}/snapshots")
async def list_snapshots(
    node: str,
    vmid: int,
    csrf_token: str,
    ticket: str,
    svc: SnapshotService = Depends(get_snapshot_service),
):
    return svc.get_snapshots(node, vmid, csrf_token, ticket)

@app.post("/vm/{node}/qemu/{vmid}/clone")
async def clone_vm(
    node: str,
    vmid: int,
    clone_req: VMCloneRequest,
    csrf_token: str,
    ticket: str,
    svc: VMService = Depends(get_vm_service),
    db: AsyncSession = Depends(get_db),
):
    result = svc.clone_vm(node, vmid, clone_req, csrf_token, ticket)
    if not result:
        raise HTTPException(status_code=500, detail="Clone request succeeded but Proxmox returned no task ID")
    try:
        await log_action(db, action="vm_clone", node=node, vmid=vmid,
                         details={"new_name": clone_req.name, "target": clone_req.target})
    except Exception as e:
        logger.warning(f"Audit log failed for vm_clone: {e}")
    return result

@app.post("/vm/{node}/qemu/{vmid}/snapshot")
async def create_snapshot(
    node: str,
    vmid: int,
    snap_request: SnapRequest,
    csrf_token: str,
    ticket: str,
    svc: SnapshotService = Depends(get_snapshot_service),
    db: AsyncSession = Depends(get_db),
):
    if not snap_request.snapname.strip():
        raise HTTPException(status_code=400, detail="Snapshot name cannot be empty")
    result = svc.create_snapshot(
        node,
        vmid,
        snap_request.snapname.strip(),
        snap_request.description,
        snap_request.vmstate,
        csrf_token,
        ticket,
    )
    try:
        await log_action(db, action="snapshot_create", node=node, vmid=vmid,
                         details={"snapname": snap_request.snapname.strip()})
    except Exception as e:
        logger.warning(f"Audit log failed for snapshot_create: {e}")
    return result

@app.post("/vm/{node}/qemu/{vmid}/snapshot/{snapname}/revert")
async def revert_snapshot(
    node: str,
    vmid: int,
    snapname: str,
    csrf_token: str,
    ticket: str,
    svc: SnapshotService = Depends(get_snapshot_service),
    db: AsyncSession = Depends(get_db),
):
    result = svc.revert_snapshot(node, vmid, snapname, csrf_token, ticket)
    try:
        await log_action(db, action="snapshot_revert", node=node, vmid=vmid,
                         details={"snapname": snapname})
    except Exception as e:
        logger.warning(f"Audit log failed for snapshot_revert: {e}")
    return result

@app.delete("/vm/{node}/qemu/{vmid}/snapshot/{snapname}")
async def delete_snapshot(
    node: str,
    vmid: int,
    snapname: str,
    csrf_token: str,
    ticket: str,
    svc: SnapshotService = Depends(get_snapshot_service),
    db: AsyncSession = Depends(get_db),
):
    result = svc.delete_snapshot(node, vmid, snapname, csrf_token, ticket)
    try:
        await log_action(db, action="snapshot_delete", node=node, vmid=vmid,
                         details={"snapname": snapname})
    except Exception as e:
        logger.warning(f"Audit log failed for snapshot_delete: {e}")
    return result

@app.post("/vm/{node}/qemu/{vmid}/vncproxy")
async def get_vnc_proxy(
    node: str,
    vmid: int,
    csrf_token: str,
    ticket: str,
    svc: VNCService = Depends(get_vnc_service),
):
    data = svc.get_vnc_proxy(node, vmid, csrf_token, ticket)
    return {
        "port": data["port"],
        "ticket": data["ticket"],
        "host": os.getenv("PROXMOX_HOST", "pve.home.lab"),
        "node": node,
        "vmid": vmid,
    }

@app.post("/vm/{node}/upload-iso")
async def upload_iso(
    node: str,
    csrf_token: str,
    ticket: str,
    file: UploadFile = File(...),
    svc: VMService = Depends(get_vm_service),
):
    name = os.path.basename(file.filename or "")
    # Same rule as the create payload: no path parts, commas, semicolons, '=' or spaces in the name.
    if not re.fullmatch(r"[^,;=\s/\\:]+\.iso", name, flags=re.IGNORECASE):
        raise HTTPException(status_code=400, detail="Only .iso files with a plain file name (no spaces or , ; =) are allowed")
    # Stream the spooled upload to Proxmox in a worker thread so the event loop stays free.
    return await run_in_threadpool(svc.upload_iso, node, name, file.file, csrf_token, ticket)


@app.get("/node/{node}/isos")
async def list_isos(
    node: str,
    csrf_token: str,
    ticket: str,
    svc: VMService = Depends(get_vm_service),
):
    """ISO images on every storage of the node (for the Create VM ISO dropdown)."""
    return await run_in_threadpool(svc.list_isos, node, csrf_token, ticket)


@app.get("/node/{node}/cloud-images")
async def list_cloud_images(
    node: str,
    csrf_token: str,
    ticket: str,
    svc: VMService = Depends(get_vm_service),
):
    """Cloud images the form offers, whether each is staged on the node, and whether custom scripts work."""
    return await run_in_threadpool(svc.list_cloud_images, node, csrf_token, ticket)


@app.post("/vm/{node}/check")
async def check_create_vm(
    node: str,
    vm_create: VMCreateRequest,
    csrf_token: str,
    ticket: str,
    svc: VMService = Depends(get_vm_service),
):
    """Run the create's checks without creating anything (the Create VM form calls it before it closes)."""
    await run_in_threadpool(svc.check_create, node, vm_create, csrf_token, ticket)
    return {"ok": True}


@app.post("/vm/{node}")
async def create_vm(
    node: str,
    vm_create: VMCreateRequest,
    csrf_token: str,
    ticket: str,
    svc: VMService = Depends(get_vm_service),
    db: AsyncSession = Depends(get_db),
):
    # Cloud-image mode waits for the import and resize, so keep the blocking work off the event loop.
    result = await run_in_threadpool(svc.create_vm, node, vm_create, csrf_token, ticket)
    try:
        await log_action(db, action="vm_create", node=node,
                         details={"name": vm_create.name, "cpus": vm_create.cpus, "ram": vm_create.ram,
                                  "mode": vm_create.create_mode, "source": vm_create.source})
    except Exception as e:
        logger.warning(f"Audit log failed for vm_create: {e}")
    return result

@app.post("/user/{user_dir}/vm-configs")
async def save_vm_config(
    user_dir: str,
    config: dict = Body(...),
):
    """Save a VM creation config JSON into the user's helpers directory."""
    # Basic path-traversal guard
    if not user_dir.startswith("user_") or "/" in user_dir or "\\" in user_dir or ".." in user_dir:
        raise HTTPException(status_code=400, detail="Invalid user_dir")

    dir_path = _ensure_user_dir(user_dir)
    vm_name = config.get("name", "vm")
    # Use a timestamp suffix so multiple configs for the same name don't overwrite each other
    import time
    filename = f"{vm_name}_{int(time.time())}.json"
    file_path = os.path.join(dir_path, filename)

    with open(file_path, 'w', encoding='utf-8') as f:
        json.dump(config, f, indent=2)

    logger.info(f"VM config saved: {file_path}")
    return {"saved": filename, "path": file_path}


@app.post("/vm/{node}/qemu/{vmid}/add-disk")
async def add_disk(
    node: str,
    vmid: int,
    req: VMDiskAddRequest,
    csrf_token: str,
    ticket: str,
    svc: DiskService = Depends(get_disk_service),
    db: AsyncSession = Depends(get_db),
):
    result = svc.add_disk(node, vmid, req, csrf_token, ticket)
    try:
        await log_action(db, action="disk_add", node=node, vmid=vmid,
                         details={"storage": req.storage, "size": req.size, "controller": req.controller})
    except Exception as e:
        logger.warning(f"Audit log failed for disk_add: {e}")
    return result

@app.delete("/vm/{node}/qemu/{vmid}/disk/{disk_key}")
async def delete_disk(
    node: str,
    vmid: int,
    disk_key: str,
    csrf_token: str,
    ticket: str,
    svc: DiskService = Depends(get_disk_service),
    db: AsyncSession = Depends(get_db),
):
    result = svc.delete_disk(node, vmid, disk_key, csrf_token, ticket)
    try:
        await log_action(db, action="disk_delete", node=node, vmid=vmid,
                         details={"disk_key": disk_key})
    except Exception as e:
        logger.warning(f"Audit log failed for disk_delete: {e}")
    return result

@app.post("/vm/{node}/qemu/{vmid}/activate-unused-disk/{unused_key}")
async def activate_unused_disk(
    node: str,
    vmid: int,
    unused_key: str,
    csrf_token: str,
    ticket: str,
    target_controller: str = "scsi",
    svc: DiskService = Depends(get_disk_service),
    db: AsyncSession = Depends(get_db),
):
    result = await svc.activate_unused_disk(node, vmid, unused_key, target_controller, csrf_token, ticket)
    try:
        await log_action(db, action="disk_activate", node=node, vmid=vmid,
                         details={"unused_key": unused_key, "target_controller": target_controller})
    except Exception as e:
        logger.warning(f"Audit log failed for disk_activate: {e}")
    return result

@app.delete("/vm/{node}/qemu/{vmid}")
async def delete_vm(
    node: str,
    vmid: int,
    csrf_token: str,
    ticket: str,
    svc: VMService = Depends(get_vm_service),
    db: AsyncSession = Depends(get_db),
):
    result = svc.delete_vm(node, vmid, csrf_token, ticket)
    try:
        await log_action(db, action="vm_delete", node=node, vmid=vmid)
    except Exception as e:
        logger.warning(f"Audit log failed for vm_delete: {e}")
    return result

@app.post("/vm/{node}/qemu/{vmid}/{action}")
async def control_vm(
    node: str,
    vmid: int,
    action: str,
    csrf_token: str,
    ticket: str,
    svc: VMService = Depends(get_vm_service),
    db: AsyncSession = Depends(get_db),
):
    # Convert hibernate to suspend
    if action == "hibernate":
        action = "suspend"

    # reset = hard reset (like the reset button); used by the console's power menu
    if action not in ["start", "stop", "shutdown", "reboot", "reset", "suspend", "resume"]:
        raise HTTPException(status_code=400, detail="Invalid action")
    result = svc.vm_action(node, vmid, action, csrf_token, ticket)
    try:
        await log_action(db, action=f"vm_{action}", node=node, vmid=vmid)
    except Exception as e:
        logger.warning(f"Audit log failed for vm_{action}: {e}")
    return result

@app.websocket("/ws/console/{node}/{vmid}")
async def websocket_console(
    websocket: WebSocket,
    node: str,
    vmid: int,
    port: str = Query(...),
    vncticket: str = Query(...),
    ticket: str = Query(...),
):
    """
    Relay between the in-app noVNC console and Proxmox's vncwebsocket.

    The browser first gets `port` and `vncticket` from POST /console/{node}/{vmid}/vncproxy.
    Proxmox's vncwebsocket wants both the vncticket and a PVEAuthCookie; the browser can't hold
    a cookie for the Proxmox host, so the relay adds it from the caller's ticket. noVNC asks
    for the "binary" subprotocol, and pveproxy wants it too.
    """
    await _relay_console(websocket, node, vmid, port, vncticket, ticket, "qemu")


@app.websocket("/ws/lxc-console/{node}/{vmid}")
async def websocket_lxc_console(
    websocket: WebSocket,
    node: str,
    vmid: int,
    port: str = Query(...),
    vncticket: str = Query(...),
    ticket: str = Query(...),
):
    """The same relay for an LXC container (port/vncticket from POST /lxc/{node}/{vmid}/vncproxy)."""
    await _relay_console(websocket, node, vmid, port, vncticket, ticket, "lxc")


async def _relay_console(websocket: WebSocket, node: str, vmid: int, port: str, vncticket: str, ticket: str,
                         kind: str) -> None:
    """Browser noVNC ↔ Proxmox's /nodes/{node}/{qemu|lxc}/{vmid}/vncwebsocket (adds the PVEAuthCookie)."""
    requested = [p.strip() for p in websocket.headers.get("sec-websocket-protocol", "").split(",") if p.strip()]
    await websocket.accept(subprotocol="binary" if "binary" in requested else None)

    if not port.isdigit():
        await websocket.close(code=1008, reason="Invalid VNC port")
        return

    host = os.getenv("PROXMOX_HOST", "pve.home.lab")
    remote_uri = (
        f"wss://{host}:8006/api2/json/nodes/{quote_plus(node)}/{kind}/{vmid}/vncwebsocket"
        f"?port={port}&vncticket={quote_plus(vncticket)}"
    )
    ssl_ctx = ssl.create_default_context()
    if not os.getenv("VERIFY_SSL", "false").lower().startswith("t"):
        ssl_ctx.check_hostname = False
        ssl_ctx.verify_mode = ssl.CERT_NONE

    try:
        async with websockets.connect(
            remote_uri,
            extra_headers={"Cookie": f"PVEAuthCookie={ticket}"},
            subprotocols=["binary"],
            ssl=ssl_ctx,
            max_size=None,
        ) as remote_ws:
            logger.info(f"Console relay open: node={node} {kind} {vmid}")

            async def browser_to_pve():
                while True:
                    msg = await websocket.receive()
                    if msg["type"] == "websocket.disconnect":
                        return
                    data = msg.get("bytes")
                    if data is None:
                        data = (msg.get("text") or "").encode()
                    await remote_ws.send(data)

            async def pve_to_browser():
                async for data in remote_ws:
                    await websocket.send_bytes(data if isinstance(data, bytes) else data.encode())

            tasks = [asyncio.create_task(browser_to_pve()), asyncio.create_task(pve_to_browser())]
            done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for t in pending:
                t.cancel()
            for t in done:
                if t.exception() and not isinstance(t.exception(), (WebSocketDisconnect, websockets.exceptions.ConnectionClosed)):
                    logger.warning(f"Console relay error (vmid={vmid}): {t.exception()!r}")
            logger.info(f"Console relay closed: node={node} {kind} {vmid}")
    except Exception as e:
        # e.g. InvalidStatusCode 401 (ticket expired) or a vncticket that has already been used
        logger.warning(f"Console relay could not connect to Proxmox (vmid={vmid}): {e!r}")
        try:
            await websocket.close(code=1011, reason=f"Proxmox console connection failed: {e}"[:120])
        except Exception:
            pass
        return

    try:
        await websocket.close()
    except Exception:
        pass

@app.post("/vm/{node}/qemu/{vmid}/disk/{disk_key}/expand")
async def expand_disk(
    node: str,
    vmid: int,
    disk_key: str,
    req: DiskExpandRequest,
    csrf_token: str,
    ticket: str,
    svc: DiskService = Depends(get_disk_service),
    db: AsyncSession = Depends(get_db),
):
    result = svc.expand_disk(node, vmid, disk_key, req.new_size, csrf_token, ticket)
    try:
        await log_action(db, action="disk_expand", node=node, vmid=vmid,
                         details={"disk_key": disk_key, "new_size_gb": req.new_size})
    except Exception as e:
        logger.warning(f"Audit log failed for disk_expand: {e}")
    return result

@app.get("/node/{node}/bridges")
async def list_bridges(
    node: str,
    csrf_token: str,
    ticket: str,
    svc: VMService = Depends(get_vm_service),
):
    """Return the list of Linux bridge names available on a Proxmox node (e.g. vmbr0, vmbr1)."""
    from urllib.parse import unquote
    import requests as _requests
    import urllib3 as _urllib3
    _urllib3.disable_warnings()

    _ticket = unquote(ticket)
    session = _requests.Session()
    session.verify = False
    headers = {"CSRFPreventionToken": unquote(csrf_token), "Cookie": f"PVEAuthCookie={_ticket}"}
    url = f"https://{os.getenv('PROXMOX_HOST', 'pve.home.lab')}:8006/api2/json/nodes/{node}/network"
    resp = session.get(url, headers=headers)
    if resp.status_code != 200:
        raise HTTPException(status_code=resp.status_code, detail=f"Proxmox network query failed: {resp.text}")
    ifaces = resp.json().get("data", [])
    bridges = sorted(
        iface["iface"] for iface in ifaces
        if iface.get("type") == "bridge" and iface.get("iface", "").startswith("vmbr")
    )
    if not bridges:
        bridges = ["vmbr0"]  # safe fallback
    return {"bridges": bridges}


@app.delete("/vm/{node}/qemu/{vmid}/network")
async def remove_network_interface(
    node: str,
    vmid: int,
    nic: str = Query(...),
    csrf_token: str = Query(...),
    ticket: str = Query(...),
    svc: VMService = Depends(get_vm_service),
    db: AsyncSession = Depends(get_db),
):
    if not nic:
        raise HTTPException(status_code=400, detail="NIC name is required")
    try:
        result = svc.modify_vm_network(node, vmid, net=None, delete=nic, csrf_token=csrf_token, ticket=ticket)
        try:
            await log_action(db, action="nic_remove", node=node, vmid=vmid, details={"nic": nic})
        except Exception as e:
            logger.warning(f"Audit log failed for nic_remove: {e}")
        return result
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@app.put("/vm/{node}/qemu/{vmid}/network")
async def update_network_interface(
    node: str,
    vmid: int,
    config: dict = Body(...),
    csrf_token: str = Query(...),
    ticket: str = Query(...),
    svc: VMService = Depends(get_vm_service),
    db: AsyncSession = Depends(get_db),
):
    try:
        result = svc.modify_vm_network(node, vmid, net=config, delete=None, csrf_token=csrf_token, ticket=ticket)
        try:
            await log_action(db, action="nic_update", node=node, vmid=vmid, details={"config": config})
        except Exception as e:
            logger.warning(f"Audit log failed for nic_update: {e}")
        return result
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


# ── DB-backed endpoints ───────────────────────────────────────────────────────

class VMMetadataRequest(BaseModel):
    notes: str | None = None
    tags: str | None = None

class DiskMetadataRequest(BaseModel):
    disk_uuid: str | None = None
    disk_type: str | None = None
    note: str | None = None

@app.get("/vm/{node}/{vmid}/metadata")
async def get_vm_metadata_endpoint(
    node: str,
    vmid: int,
    db: AsyncSession = Depends(get_db),
):
    meta = await get_vm_metadata(db, node, vmid)
    if meta is None:
        return {"node": node, "vmid": vmid, "notes": None, "tags": None}
    return {"node": node, "vmid": vmid, "notes": meta.notes, "tags": meta.tags, "updated_at": meta.updated_at}

@app.put("/vm/{node}/{vmid}/metadata")
async def set_vm_metadata_endpoint(
    node: str,
    vmid: int,
    body: VMMetadataRequest,
    db: AsyncSession = Depends(get_db),
):
    # This now works perfectly because body.notes is str | None 
    # and upsert_vm_metadata accepts str | None.
    meta = await upsert_vm_metadata(db, node, vmid, notes=body.notes, tags=body.tags)
    return {
        "node": node, 
        "vmid": vmid, 
        "notes": meta.notes, 
        "tags": meta.tags, 
        "updated_at": meta.updated_at
    }

@app.get("/audit-log")
async def get_audit_log_endpoint(
    # FIX: Add '| None' to allow the default value of None
    vmid: int | None = None,
    node: str | None = None,
    action: str | None = None,
    limit: int = 100,
    offset: int = 0,
    db: AsyncSession = Depends(get_db),
):
    logs = await get_audit_logs(
        db, vmid=vmid, node=node, action=action, limit=limit, offset=offset
    )
    return [
        {
            "id": entry.id,
            "action": entry.action,
            "node": entry.node,
            "vmid": entry.vmid,
            "username": entry.username_snapshot,
            "details": entry.details,
            "status": entry.status,
            "error_message": entry.error_message,
            "timestamp": entry.timestamp,
        }
        for entry in logs
    ]

@app.get("/vm/{node}/{vmid}/disk/{disk_key}/metadata")
async def get_disk_metadata_endpoint(
    node: str,
    vmid: int,
    disk_key: str,
    db: AsyncSession = Depends(get_db),
):
    meta = await get_disk_metadata(db, vmid, disk_key)
    if meta is None:
        return {"vmid": vmid, "node": node, "disk_key": disk_key, "disk_uuid": None, "disk_type": None, "note": None}
    return {
        "vmid": meta.vmid, "node": meta.node, "disk_key": meta.disk_key,
        "disk_uuid": meta.disk_uuid, "disk_type": meta.disk_type,
        "note": meta.note, "updated_at": meta.updated_at,
    }

@app.put("/vm/{node}/{vmid}/disk/{disk_key}/metadata")
async def set_disk_metadata_endpoint(
    node: str,
    vmid: int,
    disk_key: str,
    body: DiskMetadataRequest,
    db: AsyncSession = Depends(get_db),
):
    meta = await upsert_disk_metadata(db, vmid=vmid, node=node, disk_key=disk_key,
                                      disk_uuid=body.disk_uuid, disk_type=body.disk_type, note=body.note)
    return {
        "vmid": meta.vmid, "node": meta.node, "disk_key": meta.disk_key,
        "disk_uuid": meta.disk_uuid, "disk_type": meta.disk_type,
        "note": meta.note, "updated_at": meta.updated_at,
    }


# ── User management endpoints ─────────────────────────────────────────────────

import hashlib

class CreateUserRequest(BaseModel):
    username: str
    password: str
    role: str = "viewer"

class UpdateUserRequest(BaseModel):
    role: str

def _hash_password(password: str) -> str:
    return hashlib.sha256(password.encode()).hexdigest()

@app.get("/users")
async def list_users(db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(AppUser).order_by(AppUser.created_at.desc()))
    users = result.scalars().all()
    return [
        {
            "id": u.id,
            "username": u.username,
            "role": u.role,
            "is_active": u.is_active,
            "created_at": u.created_at,
            "last_login": u.last_login,
        }
        for u in users
    ]

@app.post("/users", status_code=201)
async def create_user(body: CreateUserRequest, db: AsyncSession = Depends(get_db)):
    existing = await get_user_by_username(db, body.username)
    if existing:
        raise HTTPException(status_code=409, detail=f"Username '{body.username}' already exists.")
    if body.role not in ("viewer", "operator", "admin"):
        raise HTTPException(status_code=400, detail="Role must be viewer, operator, or admin.")
    user = await create_app_user(db, body.username, _hash_password(body.password), body.role)
    return {"id": user.id, "username": user.username, "role": user.role, "is_active": user.is_active}

@app.patch("/users/{user_id}")
async def update_user_role(user_id: int, body: UpdateUserRequest, db: AsyncSession = Depends(get_db)):
    if body.role not in ("viewer", "operator", "admin"):
        raise HTTPException(status_code=400, detail="Role must be viewer, operator, or admin.")
    result = await db.execute(select(AppUser).where(AppUser.id == user_id))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found.")
    await db.execute(sa_update(AppUser).where(AppUser.id == user_id).values(role=body.role))
    return {"id": user_id, "role": body.role}

@app.delete("/users/{user_id}", status_code=204)
async def deactivate_user(user_id: int, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(AppUser).where(AppUser.id == user_id))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found.")
    await db.execute(sa_update(AppUser).where(AppUser.id == user_id).values(is_active=False))


# ── Helpers file server ───────────────────────────────────────────────────────

_HELPERS_FILES_ROOT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "helpers")

@app.get("/helpers/{category}/{filename}")
async def get_helper_file(category: str, filename: str):
    """Serve a file from the helpers/ directory (cloud-init scripts, templates, etc.)."""
    safe_cat  = os.path.basename(category)
    safe_file = os.path.basename(filename)
    path = os.path.join(_HELPERS_FILES_ROOT, safe_cat, safe_file)
    if not os.path.isfile(path):
        raise HTTPException(status_code=404, detail=f"Helper file not found: {category}/{filename}")
    with open(path, "r", encoding="utf-8") as f:
        content = f.read()
    return {"category": safe_cat, "filename": safe_file, "content": content}

@app.get("/helpers/{category}")
async def list_helper_files(category: str):
    """List available files in a helpers sub-directory."""
    safe_cat = os.path.basename(category)
    path = os.path.join(_HELPERS_FILES_ROOT, safe_cat)
    if not os.path.isdir(path):
        raise HTTPException(status_code=404, detail=f"Helper category not found: {category}")
    files = [f for f in os.listdir(path) if os.path.isfile(os.path.join(path, f))]
    return {"category": safe_cat, "files": sorted(files)}


# ── Disk-clone endpoint ───────────────────────────────────────────────────────

class DiskCloneRequest(BaseModel):
    disk_key: str = "scsi0"       # which disk key to clone (e.g. scsi0)
    target_storage: str           # Proxmox storage ID to copy into
    save_path: str = ""           # optional dest path hint (informational / future use)

@app.post("/vm/{node}/qemu/{vmid}/clone-disk")
async def clone_disk(
    node: str,
    vmid: int,
    req: DiskCloneRequest,
    csrf_token: str,
    ticket: str,
    db: AsyncSession = Depends(get_db),
):
    """
    Copy a single VM disk to a target Proxmox storage.

    Strategy:
      1. GET the VM config to resolve the source volume ID for the requested disk key.
      2. GET /cluster/nextid to obtain a free VMID for the clone shell.
      3. POST /nodes/{node}/qemu/{vmid}/clone  with full=1 and storage=<target_storage>
         so Proxmox physically copies the disk data.
      The resulting VM can be treated as a disk-only template or deleted after
      extracting the volume.
    """
    import requests as _requests

    proxmox_base = (
        f"https://{os.getenv('PROXMOX_HOST', 'pve.home.lab')}"
        f":{os.getenv('PROXMOX_PORT', '8006')}/api2/json"
    )
    session = _requests.Session()
    session.verify = False
    session.cookies.set("PVEAuthCookie", ticket)
    headers = {"CSRFPreventionToken": csrf_token}

    # 1. Verify disk key exists in VM config
    cfg_resp = session.get(f"{proxmox_base}/nodes/{node}/qemu/{vmid}/config")
    if cfg_resp.status_code != 200:
        raise HTTPException(status_code=cfg_resp.status_code, detail="Failed to fetch VM config")
    cfg = cfg_resp.json().get("data", {})
    if req.disk_key not in cfg:
        raise HTTPException(status_code=400, detail=f"Disk '{req.disk_key}' not found in VM config")

    # 2. Get next available VMID
    next_resp = session.get(f"{proxmox_base}/cluster/nextid")
    if next_resp.status_code != 200:
        raise HTTPException(status_code=500, detail="Could not obtain next VMID from Proxmox")
    new_vmid = int(next_resp.json().get("data", 0))
    if not new_vmid:
        raise HTTPException(status_code=500, detail="Invalid VMID returned by Proxmox")

    vm_name = cfg.get("name", f"vm-{vmid}")
    clone_name = f"disk-clone-{vm_name}-{req.disk_key}"[:63]  # Proxmox name limit

    # 3. Clone VM (Proxmox copies the disk to target_storage)
    clone_payload = {
        "newid":   new_vmid,
        "name":    clone_name,
        "full":    1,
        "storage": req.target_storage.strip(),
        "target":  node,
    }
    clone_resp = session.post(
        f"{proxmox_base}/nodes/{node}/qemu/{vmid}/clone",
        data=clone_payload,
        headers=headers,
    )
    if clone_resp.status_code not in (200, 201):
        raise HTTPException(
            status_code=clone_resp.status_code,
            detail=f"Proxmox disk clone failed: {clone_resp.text}",
        )

    upid = clone_resp.json().get("data", "")
    try:
        await log_action(db, action="disk_clone", node=node, vmid=vmid,
                         details={"disk_key": req.disk_key, "target_storage": req.target_storage,
                                  "new_vmid": new_vmid, "clone_name": clone_name})
    except Exception as e:
        logger.warning(f"Audit log failed for disk_clone: {e}")

    return {
        "upid":       upid,
        "new_vmid":   new_vmid,
        "clone_name": clone_name,
        "disk_key":   req.disk_key,
        "storage":    req.target_storage,
    }


# ── Storage management endpoints ──────────────────────────────────────────────

class CreateStorageRequest(BaseModel):
    storage_id: str
    path: str
    content: str        
    node: str | None = None  # Add the | None here

@app.post("/storage")
async def create_storage(
    req: CreateStorageRequest,
    csrf_token: str,
    ticket: str,
    db: AsyncSession = Depends(get_db),
):
    """Create a new directory-type storage in Proxmox."""
    import requests as _requests
    proxmox_base = (
        f"https://{os.getenv('PROXMOX_HOST', 'pve.home.lab')}"
        f":{os.getenv('PROXMOX_PORT', '8006')}/api2/json"
    )
    session = _requests.Session()
    session.verify = False
    session.cookies.set("PVEAuthCookie", ticket)
    headers = {"CSRFPreventionToken": csrf_token}

    payload: dict = {
        "storage": req.storage_id.strip(),
        "type": "dir",
        "path": req.path.strip(),
        "content": req.content,
    }
    if req.node:
        payload["nodes"] = req.node.strip()

    resp = session.post(f"{proxmox_base}/storage", data=payload, headers=headers)
    if resp.status_code not in (200, 201):
        raise HTTPException(
            status_code=resp.status_code,
            detail=f"Proxmox storage creation failed: {resp.text}",
        )

    try:
        await log_action(db, action="storage_create",
                         details={"storage_id": req.storage_id, "path": req.path,
                                  "content": req.content, "node": req.node})
    except Exception as e:
        logger.warning(f"Audit log failed for storage_create: {e}")

    return resp.json().get("data", {}) or {"storage": req.storage_id, "path": req.path}

@app.get("/storage/{node}")
async def list_storage(
    node: str,
    csrf_token: str,
    ticket: str,
):
    """List all storage pools visible to a node."""
    import requests as _requests
    proxmox_base = (
        f"https://{os.getenv('PROXMOX_HOST', 'pve.home.lab')}"
        f":{os.getenv('PROXMOX_PORT', '8006')}/api2/json"
    )
    session = _requests.Session()
    session.verify = False
    session.cookies.set("PVEAuthCookie", ticket)
    resp = session.get(f"{proxmox_base}/nodes/{node}/storage")
    if resp.status_code != 200:
        raise HTTPException(status_code=resp.status_code, detail=resp.text)
    return resp.json().get("data", [])


if __name__ == "__main__":
    # timeout_graceful_shutdown: without it Ctrl+C can hang forever at "Shutting down" (seen on Windows,
    # 2026-12-05): uvicorn waits for open connections and then for asyncio's Server.wait_closed(), which on
    # the Proactor loop may never return, and a second Ctrl+C doesn't interrupt it. The timeout bounds both
    # waits (uvicorn 0.55 wraps them in one asyncio.timeout); leftover requests are cancelled after 5 s.
    uvicorn.run(app, host="0.0.0.0", port=8000, timeout_graceful_shutdown=5)
