"""
User Management with real Proxmox users (frontend: UserManagement/UserManagementView.tsx).

Every call uses the caller's own ticket, so Proxmox itself decides whether they may manage
users (an admin, i.e. User.Modify + Permissions.Modify). Users live in the realm
PROXMOX_USER_REALM (default "pve") and sign in with their plain name. Legacy app users (the
app_users table, signing in through the shared PROXMOX_USER account) are listed alongside so
an admin can move them over; moving one deactivates its legacy row.
"""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from Modules.database.connection import get_db
from Modules.database.db_models import AppUser, AuditLog
from Modules.services.db_service import log_action
from Modules.services.pve_users import default_realm, display_name, userid_from_ticket
from Modules.services.user_admin_service import UserAdminService

router = APIRouter()


class CreatePveUserRequest(BaseModel):
    username: str
    password: str
    role: str
    comment: Optional[str] = None
    legacy_id: Optional[int] = None  # an app_users row this user replaces (deactivated on success)


class UpdatePveUserRequest(BaseModel):
    role: Optional[str] = None
    enabled: Optional[bool] = None
    comment: Optional[str] = None


class PasswordRequest(BaseModel):
    password: str
    confirmation: str  # the caller's own current password; Proxmox asks for it


def get_user_admin_service() -> UserAdminService:
    from main import log_file
    return UserAdminService(log_file=log_file)


async def _require_admin(svc: UserAdminService, ticket: str) -> None:
    """Proxmox filters what a non-admin can see (an empty list would mislead), so say why."""
    if await run_in_threadpool(svc.role_for_ticket, ticket) != "admin":
        raise HTTPException(status_code=403, detail="Managing users needs an admin: a Proxmox user with the Administrator role.")


async def _audit(db: AsyncSession, action: str, ticket: str, details: dict) -> None:
    try:
        actor = userid_from_ticket(ticket)
        await log_action(db, action=action, username=display_name(actor) if actor else None, details=details)
    except Exception as e:  # audit logging never fails a request
        from main import logger
        logger.warning(f"Audit log failed for {action}: {e}")


async def _forget_offline(username: str) -> None:
    """A role, enabled or password change (or a delete) makes the remembered login stale: drop it and end
    the user's agents-only offline sessions (services/app_auth_pure.py). Never fails the request."""
    try:
        from Modules.services.app_auth_store import forget_cached, get_app_auth_store
        store = get_app_auth_store()
        userid = f"{username}@{default_realm()}"
        await store.delete_remembered(userid)
        await store.revoke_user_sessions(display_name(userid), kind="offline")
        forget_cached()
    except Exception as e:
        from main import logger
        logger.warning(f"Couldn't drop the remembered login of {username}: {type(e).__name__}")


@router.get("/proxmox-users")
async def list_pve_users(
    csrf_token: str, ticket: str,
    svc: UserAdminService = Depends(get_user_admin_service), db: AsyncSession = Depends(get_db),
):
    await _require_admin(svc, ticket)
    users = await run_in_threadpool(svc.list_users, csrf_token, ticket)
    setup = await run_in_threadpool(svc.setup_status, csrf_token, ticket)
    last = dict((await db.execute(
        select(AuditLog.username_snapshot, func.max(AuditLog.timestamp))
        .where(AuditLog.action == "login").group_by(AuditLog.username_snapshot)
    )).all())
    for u in users:
        u["last_login"] = last.get(u["username"])
    legacy = (await db.execute(select(AppUser).where(AppUser.is_active.is_(True)).order_by(AppUser.username))).scalars().all()
    return {
        "realm": default_realm(),
        "users": users,
        "setup": setup,
        "me": display_name(userid_from_ticket(ticket) or ""),
        "legacy": [{"id": u.id, "username": u.username, "role": u.role, "created_at": u.created_at,
                    "last_login": last.get(u.username)} for u in legacy],
    }


@router.post("/proxmox-users", status_code=201)
async def create_pve_user(
    body: CreatePveUserRequest, csrf_token: str, ticket: str,
    svc: UserAdminService = Depends(get_user_admin_service), db: AsyncSession = Depends(get_db),
):
    created = await run_in_threadpool(svc.create_user, body.username, body.password, body.role, body.comment,
                                      csrf_token, ticket)
    if body.legacy_id is not None:
        await db.execute(update(AppUser).where(AppUser.id == body.legacy_id).values(is_active=False))
    await _audit(db, "user_create", ticket, {"user": created["userid"], "role": body.role,
                                             **({"replaces_legacy_id": body.legacy_id} if body.legacy_id else {})})
    return created


@router.post("/proxmox-users/setup")
async def setup_pve_users(
    csrf_token: str, ticket: str,
    svc: UserAdminService = Depends(get_user_admin_service), db: AsyncSession = Depends(get_db),
):
    await _require_admin(svc, ticket)
    done = await run_in_threadpool(svc.ensure_setup, csrf_token, ticket)
    if done:
        await _audit(db, "user_setup", ticket, {"created": done})
    return {"created": done}


@router.patch("/proxmox-users/{username}")
async def update_pve_user(
    username: str, body: UpdatePveUserRequest, csrf_token: str, ticket: str,
    svc: UserAdminService = Depends(get_user_admin_service), db: AsyncSession = Depends(get_db),
):
    await run_in_threadpool(svc.update_user, username, body.role, body.enabled, body.comment, csrf_token, ticket)
    await _audit(db, "user_update", ticket, {"user": username, **body.model_dump(exclude_none=True)})
    if body.role is not None or body.enabled is not None:
        await _forget_offline(username)
    return {"ok": True}


@router.put("/proxmox-users/{username}/password")
async def set_pve_user_password(
    username: str, body: PasswordRequest, csrf_token: str, ticket: str,
    svc: UserAdminService = Depends(get_user_admin_service), db: AsyncSession = Depends(get_db),
):
    await run_in_threadpool(svc.set_password, username, body.password, body.confirmation, csrf_token, ticket)
    await _audit(db, "user_password", ticket, {"user": username})
    await _forget_offline(username)
    return {"ok": True}


@router.delete("/proxmox-users/{username}", status_code=204)
async def delete_pve_user(
    username: str, csrf_token: str, ticket: str,
    svc: UserAdminService = Depends(get_user_admin_service), db: AsyncSession = Depends(get_db),
):
    await run_in_threadpool(svc.delete_user, username, csrf_token, ticket)
    await _audit(db, "user_delete", ticket, {"user": username})
    await _forget_offline(username)
