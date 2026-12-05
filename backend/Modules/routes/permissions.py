"""
Role-based access: the permission catalog and the per-user operator permissions (services/permissions_pure.py).

  GET    /permissions                    any signed-in role: {permissions (catalog), defaults, status_reads,
                                         me: {username, role, permissions}}
  GET    /user-permissions               admin: {users: {name: [keys]}, defaults}  (saved rows only)
  PUT    /user-permissions/{username}    admin: {permissions: [keys]} -> saved; that user's next request uses it
  DELETE /user-permissions/{username}    admin: back to the default operator permissions

Admins always have every permission and viewers none, whatever is saved. Writes are audit-logged
(`user_permissions_set`, `user_permissions_reset`); audit failures never fail a request.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from Modules.services import permissions_pure as P
from Modules.services import permissions_store as PS
from Modules.services import pve_lookup
from Modules.services.agent_store import get_agent_store

router = APIRouter()


async def _caller(ticket: str = Query(...), csrf_token: Optional[str] = Query(None)) -> Dict[str, Any]:
    return await pve_lookup.resolve_caller(ticket)


async def _admin(caller: Dict[str, Any] = Depends(_caller)) -> Dict[str, Any]:
    if caller.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Permissions: this needs an admin.")
    return caller


async def _audit(action: str, who: Optional[str], details: Dict[str, Any]) -> None:
    try:
        await get_agent_store().audit(action, who, details)
    except Exception:
        pass


def _name(username: str) -> str:
    key = P.user_key(username)
    if not key or len(key) > 128 or any(c in key for c in "\x00/\\"):
        raise HTTPException(status_code=400, detail="Bad user name")
    return key


class PermissionsBody(BaseModel):
    permissions: List[str]


@router.get("/permissions")
async def get_permissions(caller=Depends(_caller)):
    return {**P.catalog(), "me": {"username": caller.get("username"), "role": caller.get("role"),
                                  "permissions": await PS.permissions_for(caller)}}


@router.get("/user-permissions")
async def list_user_permissions(caller=Depends(_admin)):
    try:
        rows = await PS.get_permissions_store().all()
    except Exception:
        raise HTTPException(status_code=503, detail="Could not read the permissions (database unavailable).")
    return {"users": {k: P.normalize(v) for k, v in rows.items()}, "defaults": list(P.DEFAULT_OPERATOR)}


@router.put("/user-permissions/{username}")
async def put_user_permissions(username: str, body: PermissionsBody, caller=Depends(_admin)):
    key = _name(username)
    try:
        clean = P.validate(body.permissions)
    except P.PermissionPayloadError as e:
        raise HTTPException(status_code=400, detail=str(e))
    try:
        await PS.get_permissions_store().put(key, clean, caller.get("username"))
    except Exception:
        raise HTTPException(status_code=503, detail="Could not save the permissions (database unavailable).")
    PS.invalidate(key)
    await _audit("user_permissions_set", caller.get("username"), {"user": key, "permissions": clean})
    return {"username": key, "permissions": clean}


@router.delete("/user-permissions/{username}")
async def reset_user_permissions(username: str, caller=Depends(_admin)):
    key = _name(username)
    try:
        removed = await PS.get_permissions_store().delete(key)
    except Exception:
        raise HTTPException(status_code=503, detail="Could not reset the permissions (database unavailable).")
    PS.invalidate(key)
    await _audit("user_permissions_reset", caller.get("username"), {"user": key, "had_row": removed})
    return {"username": key, "permissions": list(P.DEFAULT_OPERATOR), "default": True}
