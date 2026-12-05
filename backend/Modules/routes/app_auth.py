"""
Sign-in without Proxmox (agents only), the mode switch audit, and local agent-only accounts.
Rules: services/app_auth_pure.py; /login itself is in main.py.

- GET  /auth/status              {proxmox: up|down, offline_login_days} (no auth; the login page's note)
- GET  /auth/me                  the caller: {username, role, session: proxmox|local|offline}
- POST /auth/mode-switch         {from, to}: audit entry `mode_switch` (Admin needs the admin role; app sessions stay in Agent mode)
- POST /auth/logout              revokes an app session; for a Proxmox ticket it only forgets a legacy
                                 sign-in record (Proxmox tickets themselves can't be revoked)
- GET|POST /local-accounts, PATCH|DELETE /local-accounts/{id}, PUT /local-accounts/{id}/password   (admin)
- DELETE /remembered-logins/{userid}   forget one remembered Proxmox login (admin)

Auth: the usual `ticket` query param, either a Proxmox ticket or an app session token (`LPVE:`),
resolved by pve_lookup.resolve_caller. Every write is audited; audit failures never fail a request.
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from Modules.services import pve_lookup
from Modules.services.app_auth_pure import (
    AuthPayloadError, check_local_name, check_mode, check_new_password, check_role, is_app_token,
    remembered_max_age_days, token_hash, utcnow,
)
from Modules.services.app_auth_service import proxmox_status
from Modules.services.app_auth_store import forget_cached, get_app_auth_store
from Modules.services.pve_users import default_realm, display_name

router = APIRouter()


def _log():
    from main import logger
    return logger


async def _audit(store, action: str, username: Optional[str], details: Dict[str, Any],
                 status: str = "success", error: Optional[str] = None) -> None:
    try:
        await store.audit(action, username, details, status=status, error_message=error)
    except Exception as e:  # audit logging never fails a request
        try:
            _log().warning(f"Audit log failed for {action}: {e}")
        except Exception:
            pass


async def get_caller(ticket: str = Query(...), csrf_token: Optional[str] = Query(None)) -> Dict[str, Any]:
    return await pve_lookup.resolve_caller(ticket)


async def require_admin(caller: Dict[str, Any] = Depends(get_caller)) -> Dict[str, Any]:
    if caller.get("role") != "admin":
        raise HTTPException(status_code=403, detail="This needs an admin.")
    return caller


def _bad(e: AuthPayloadError) -> HTTPException:
    return HTTPException(status_code=400, detail=str(e))


# ── status, me, mode switch, logout ──────────────────────────────────────────

@router.get("/auth/status")
async def auth_status():
    return {"proxmox": await proxmox_status(), "offline_login_days": remembered_max_age_days()}


@router.get("/auth/me")
async def auth_me(caller=Depends(get_caller)):
    return {"username": caller.get("username"), "role": caller.get("role"), "session": caller.get("session", "proxmox")}


class ModeSwitch(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    from_mode: Optional[str] = Field(None, alias="from")
    to: str


@router.post("/auth/mode-switch")
async def mode_switch(body: ModeSwitch, caller=Depends(get_caller), store=Depends(get_app_auth_store)):
    try:
        to = check_mode(body.to)
        frm = check_mode(body.from_mode) if body.from_mode else None
    except AuthPayloadError as e:
        raise _bad(e)
    session = caller.get("session", "proxmox")
    refused = None
    if session != "proxmox" and to != "agent":
        refused = "This sign-in is for agents only (no Proxmox session)."
    elif to == "admin" and caller.get("role") != "admin":
        refused = "Admin mode needs an administrator account."
    details = {"from": frm, "to": to, "role": caller.get("role"), "session": session}
    if refused:
        await _audit(store, "mode_switch", caller.get("username"), details, status="failure", error=refused)
        raise HTTPException(status_code=403, detail=refused)
    await _audit(store, "mode_switch", caller.get("username"), details)
    return {"mode": to}


@router.post("/auth/logout")
async def logout(ticket: str = Query(...), store=Depends(get_app_auth_store)):
    if is_app_token(ticket):
        hashed = token_hash(ticket)
        await store.revoke_session(hashed)
        forget_cached(hashed)
    elif ticket:
        try:
            await store.delete_legacy_session(pve_lookup.legacy_ticket_hash(ticket))
            pve_lookup.forget_caller(ticket)
        except Exception:
            pass
    return {"ok": True}


# ── local agent-only accounts ────────────────────────────────────────────────

class LocalCreate(BaseModel):
    username: str
    password: str
    role: str = "viewer"


class LocalPatch(BaseModel):
    role: Optional[str] = None
    enabled: Optional[bool] = None


class LocalPassword(BaseModel):
    password: str


def _account_out(a: Dict[str, Any]) -> Dict[str, Any]:
    return {k: a.get(k) for k in ("id", "username", "role", "enabled", "created_at", "created_by", "last_login")}


def _is_self(caller: Dict[str, Any], account: Dict[str, Any]) -> bool:
    return caller.get("session") == "local" and (caller.get("username") or "").lower() == account["username"].lower()


async def _account_or_404(store, account_id: int) -> Dict[str, Any]:
    a = await store.get_local(account_id)
    if a is None:
        raise HTTPException(status_code=404, detail="No such local account")
    return a


async def _sign_out_everywhere(store, username: str) -> None:
    await store.revoke_user_sessions(username, kind="local")
    forget_cached()


@router.get("/local-accounts")
async def list_local_accounts(caller=Depends(require_admin), store=Depends(get_app_auth_store)):
    accounts = await store.list_local()
    remembered = await store.list_remembered()
    return {
        "accounts": [_account_out(a) for a in accounts],
        "remembered": remembered,
        "offline_login_days": remembered_max_age_days(),
        "me": caller.get("username"),
        "session": caller.get("session", "proxmox"),
    }


@router.post("/local-accounts", status_code=201)
async def create_local_account(body: LocalCreate, caller=Depends(require_admin), store=Depends(get_app_auth_store)):
    import asyncio
    from Modules.services.app_auth_pure import hash_password
    try:
        name = check_local_name(body.username)
        check_new_password(body.password)
        role = check_role(body.role)
    except AuthPayloadError as e:
        raise _bad(e)
    if await store.get_local_by_name(name):
        raise HTTPException(status_code=409, detail=f"A local account named {name} already exists.")
    clash = await store.name_in_use_elsewhere(name, default_realm())
    if clash:
        raise HTTPException(status_code=409, detail=f"Pick another name: {clash}.")
    hashed = await asyncio.to_thread(hash_password, body.password)
    created = await store.create_local({"username": name, "password_hash": hashed, "role": role, "enabled": True,
                                        "created_at": utcnow(), "created_by": caller.get("username")})
    await _audit(store, "local_account_create", caller.get("username"), {"account": name, "role": role})
    return _account_out(created)


@router.patch("/local-accounts/{account_id}")
async def update_local_account(account_id: int, body: LocalPatch, caller=Depends(require_admin),
                               store=Depends(get_app_auth_store)):
    a = await _account_or_404(store, account_id)
    fields: Dict[str, Any] = {}
    try:
        if body.role is not None:
            fields["role"] = check_role(body.role)
    except AuthPayloadError as e:
        raise _bad(e)
    if body.enabled is not None:
        fields["enabled"] = bool(body.enabled)
    if not fields:
        raise HTTPException(status_code=400, detail="Nothing to change")
    if _is_self(caller, a) and (fields.get("enabled") is False or fields.get("role", "admin") != "admin"):
        raise HTTPException(status_code=400, detail="You can't disable or demote your own account.")
    updated = await store.update_local(account_id, **fields)
    if fields.get("enabled") is False or ("role" in fields and fields["role"] != a["role"]):
        await _sign_out_everywhere(store, a["username"])  # the new role applies from their next sign-in
    await _audit(store, "local_account_update", caller.get("username"), {"account": a["username"], **fields})
    return _account_out(updated)


@router.put("/local-accounts/{account_id}/password")
async def set_local_password(account_id: int, body: LocalPassword, caller=Depends(require_admin),
                             store=Depends(get_app_auth_store)):
    import asyncio
    from Modules.services.app_auth_pure import hash_password
    a = await _account_or_404(store, account_id)
    try:
        check_new_password(body.password)
    except AuthPayloadError as e:
        raise _bad(e)
    hashed = await asyncio.to_thread(hash_password, body.password)
    await store.update_local(account_id, password_hash=hashed)
    if not _is_self(caller, a):
        await _sign_out_everywhere(store, a["username"])
    await _audit(store, "local_account_password", caller.get("username"), {"account": a["username"]})
    return {"ok": True}


@router.delete("/local-accounts/{account_id}", status_code=204)
async def delete_local_account(account_id: int, caller=Depends(require_admin), store=Depends(get_app_auth_store)):
    a = await _account_or_404(store, account_id)
    if _is_self(caller, a):
        raise HTTPException(status_code=400, detail="You can't delete your own account.")
    await store.delete_local(account_id)
    await _sign_out_everywhere(store, a["username"])
    await _audit(store, "local_account_delete", caller.get("username"), {"account": a["username"]})


@router.delete("/remembered-logins/{userid}", status_code=204)
async def forget_remembered_login(userid: str, caller=Depends(require_admin), store=Depends(get_app_auth_store)):
    if not await store.delete_remembered(userid):
        raise HTTPException(status_code=404, detail="Nothing remembered for that user")
    await store.revoke_user_sessions(display_name(userid), kind="offline")
    forget_cached()
    await _audit(store, "remembered_login_forget", caller.get("username"), {"user": userid})
