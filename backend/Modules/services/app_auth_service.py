"""
Sign-in without Proxmox (agents only): the steps /login takes besides the Proxmox ticket call, and the
Proxmox reachability probe behind GET /auth/status. Rules and hashing: app_auth_pure.py; DB: app_auth_store.py.

- remember_proxmox_login: after every successful Proxmox sign-in, keep a salted scrypt hash of that
  password and the role (per Proxmox userid). Skipped when OFFLINE_LOGIN_DAYS=0.
- forget_if_password_matches: on a Proxmox 401 whose password matches the remembered hash, the
  remembered password is no longer valid in Proxmox (changed, user disabled or deleted): drop it.
- check_remembered: only called while Proxmox is unreachable; the hash must match and be younger than
  OFFLINE_LOGIN_DAYS.
- check_local: local agent-only accounts (enabled ones), with or without Proxmox.
Failed offline/local checks are throttled per name (FailureThrottle). Passwords are never logged.
"""
from __future__ import annotations

import asyncio
import time
from typing import Any, Dict, Optional

import httpx

from Modules.services.app_auth_pure import (
    APP_CSRF_PLACEHOLDER, FailureThrottle, hash_password, new_app_token, remembered_max_age_days,
    remembered_usable, utcnow, verify_password,
)

throttle = FailureThrottle()

# A fixed hash to verify against when no row exists, so a miss costs as long as a wrong password.
_DUMMY_HASH: Optional[str] = None


def _dummy_hash() -> str:
    global _DUMMY_HASH
    if _DUMMY_HASH is None:
        _DUMMY_HASH = hash_password("lpve-dummy-password")
    return _DUMMY_HASH


async def _verify(password: str, stored: Optional[str]) -> bool:
    return await asyncio.to_thread(verify_password, password, stored or _dummy_hash())


async def remember_proxmox_login(store, userid: str, username: str, password: str, role: str) -> None:
    if remembered_max_age_days() <= 0 or not userid or not password:
        return
    hashed = await asyncio.to_thread(hash_password, password)
    await store.save_remembered(userid, username, hashed, role, utcnow())


async def forget_if_password_matches(store, userid: str, password: str) -> bool:
    row = await store.get_remembered(userid)
    if row and await _verify(password, row["password_hash"]):
        await store.delete_remembered(userid)
        return True
    return False


async def check_remembered(store, userid: Optional[str], password: str) -> Optional[Dict[str, Any]]:
    row = await store.get_remembered(userid) if userid else None
    ok = await _verify(password, row["password_hash"] if row else None)
    if ok and remembered_usable(row, utcnow()):
        return row
    return None


async def check_local(store, name: str, password: str) -> Optional[Dict[str, Any]]:
    row = await store.get_local_by_name(name)
    ok = await _verify(password, row["password_hash"] if row else None)
    if ok and row and row.get("enabled"):
        return row
    return None


async def issue_session(store, *, username: str, userid: Optional[str], role: str, kind: str) -> Dict[str, Any]:
    """A new app session; returns the fields /login sends for it (ticket = the `LPVE:` token)."""
    token, hashed = new_app_token()
    now = utcnow()
    await store.create_session({"token_hash": hashed, "username": username, "userid": userid, "role": role,
                                "kind": kind, "created_at": now, "last_used_at": now, "revoked": False})
    return {"ticket": token, "csrf_token": APP_CSRF_PLACEHOLDER}


# ── Proxmox reachability (GET /auth/status, the login page's note) ──────────

_status: Dict[str, Any] = {"value": None, "until": 0.0}
STATUS_TTL_S = 10.0


def note_proxmox(up: bool) -> None:
    """/login learned it first-hand: keep the probe's answer in step."""
    _status.update(value="up" if up else "down", until=time.monotonic() + STATUS_TTL_S)


async def proxmox_status() -> str:
    """'up' if Proxmox answers HTTP at all (a 401 counts), 'down' on connection error, timeout or a gateway error."""
    if _status["value"] and _status["until"] > time.monotonic():
        return _status["value"]
    from Modules.services.auth_service import UNREACHABLE_STATUSES
    from Modules.services.pve_lookup import PROXMOX_BASE_URL, _verify as _verify_tls
    try:
        async with httpx.AsyncClient(verify=_verify_tls(), timeout=httpx.Timeout(4.0)) as c:
            resp = await c.get(f"{PROXMOX_BASE_URL}/version")
        up = resp.status_code not in UNREACHABLE_STATUSES
    except httpx.HTTPError:
        up = False
    note_proxmox(up)
    return _status["value"]
