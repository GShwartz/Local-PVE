"""
Per-user UI preferences (frontend: ExpandedRow/Cards/useCardOrder.ts), stored in
`user_preferences` so they survive re-logins, reloads and a change of browser.

Auth: the usual `ticket` query param must be a live Proxmox ticket (checked with GET /version).
The user is the app `username` the client sends, as elsewhere in this API: app users all log
in to Proxmox as PROXMOX_USER, so the ticket alone can't tell them apart. Anyone holding a
valid ticket could therefore write another user's preferences; they are cosmetic (layout only).
An app session token (`LPVE:`, agents-only sign-in) is accepted too, but only for its own username.
"""
import json
import os
import re
from typing import Any

import requests
import urllib3
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from Modules.database.connection import get_db
from Modules.database.db_models import UserPreference

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

router = APIRouter()

PROXMOX_BASE_URL = (
    f"https://{os.getenv('PROXMOX_HOST', 'pve.home.lab')}:{os.getenv('PROXMOX_PORT', '8006')}/api2/json"
)
USERNAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._@-]{0,63}$")
KEY_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
MAX_VALUE_BYTES = 8192
MAX_KEYS_PER_USER = 50


class PreferenceValue(BaseModel):
    """`value: null` deletes the preference."""
    value: Any = None


def _check_ticket(ticket: str) -> None:
    try:
        resp = requests.get(
            f"{PROXMOX_BASE_URL}/version", cookies={"PVEAuthCookie": ticket}, verify=False, timeout=10
        )
    except requests.RequestException as e:
        raise HTTPException(status_code=502, detail=f"Proxmox unreachable: {e}")
    if resp.status_code == 401:
        raise HTTPException(status_code=401, detail="Invalid or expired ticket")
    if not resp.ok:
        raise HTTPException(status_code=502, detail=f"Proxmox returned {resp.status_code}")


async def _check_caller(ticket: str, username: str) -> None:
    """A live Proxmox ticket, or an app session whose user is `username`."""
    from Modules.services.app_auth_pure import is_app_token
    if is_app_token(ticket):
        from Modules.services.pve_lookup import resolve_caller
        caller = await resolve_caller(ticket)
        if (caller.get("username") or "").lower() != username.lower():
            raise HTTPException(status_code=403, detail="Not your preferences")
        return
    await run_in_threadpool(_check_ticket, ticket)


def _check_username(username: str) -> str:
    if not USERNAME_RE.match(username or ""):
        raise HTTPException(status_code=400, detail="Invalid username")
    return username


@router.get("/user/preferences")
async def get_preferences(
    ticket: str, username: str = Query(...), db: AsyncSession = Depends(get_db),
):
    """All of the user's preferences as {key: value}."""
    _check_username(username)
    await _check_caller(ticket, username)
    rows = (await db.execute(
        select(UserPreference.key, UserPreference.value).where(UserPreference.username == username)
    )).all()
    return {k: v for k, v in rows}


@router.put("/user/preferences/{key}")
async def put_preference(
    key: str, body: PreferenceValue, ticket: str, username: str = Query(...),
    db: AsyncSession = Depends(get_db),
):
    _check_username(username)
    if not KEY_RE.match(key):
        raise HTTPException(status_code=400, detail="Invalid preference key")
    await _check_caller(ticket, username)

    if body.value is None:
        await db.execute(delete(UserPreference).where(
            UserPreference.username == username, UserPreference.key == key))
        return {"key": key, "value": None}

    if len(json.dumps(body.value, separators=(",", ":"))) > MAX_VALUE_BYTES:
        raise HTTPException(status_code=413, detail=f"Preference value over {MAX_VALUE_BYTES} bytes")
    existing = (await db.execute(
        select(UserPreference.key).where(UserPreference.username == username)
    )).scalars().all()
    if key not in existing and len(existing) >= MAX_KEYS_PER_USER:
        raise HTTPException(status_code=400, detail="Too many preferences for this user")

    stmt = pg_insert(UserPreference).values(username=username, key=key, value=body.value)
    stmt = stmt.on_conflict_do_update(
        constraint="uq_user_preferences_username_key",
        set_={"value": stmt.excluded.value, "updated_at": func.now()},
    )
    await db.execute(stmt)
    return {"key": key, "value": body.value}
