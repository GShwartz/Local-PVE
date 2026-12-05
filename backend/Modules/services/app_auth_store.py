"""
DB access for sign-in without Proxmox: tables `remembered_logins`, `local_accounts`, `app_sessions`
(audit entries go to `audit_log`), plus the Proxmox sign-in record in `user_sessions` (follows renewals,
ended by logout). Every method opens its own short session and commits. Rows come
back as plain dicts. Pure rules (hashing, expiry, tokens) are in app_auth_pure.py.

`get_app_auth_store()` is both the FastAPI dependency and what pve_lookup uses to resolve app session
tokens, so the offline checks swap the store with `set_app_auth_store()` (one place for both).
"""
from __future__ import annotations

import time
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import delete, func, select, update

from Modules.database.db_models import (
    AppSession, AppUser, AuditLog, LegacySession, LocalAccount, RememberedLogin, UserSession,
)
from Modules.services.app_auth_pure import (
    is_app_token, needs_touch, session_expiry, session_usable, token_hash, utcnow, _aware,
)

REMEMBERED_COLUMNS = [c.name for c in RememberedLogin.__table__.columns]
LOCAL_COLUMNS = [c.name for c in LocalAccount.__table__.columns]
SESSION_COLUMNS = [c.name for c in AppSession.__table__.columns]


def _row(obj: Any, columns: List[str]) -> Dict[str, Any]:
    return {c: getattr(obj, c) for c in columns}


class SqlAppAuthStore:
    def __init__(self, session_factory=None):
        if session_factory is None:
            from Modules.database.connection import AsyncSessionLocal
            session_factory = AsyncSessionLocal
        self._sf = session_factory

    # ── remembered Proxmox logins ────────────────────────────────────────────

    async def get_remembered(self, userid: str) -> Optional[Dict[str, Any]]:
        async with self._sf() as s:
            r = await s.get(RememberedLogin, userid)
            return _row(r, REMEMBERED_COLUMNS) if r else None

    async def save_remembered(self, userid: str, username: str, password_hash: str, role: str,
                              now: datetime) -> None:
        async with self._sf() as s:
            r = await s.get(RememberedLogin, userid)
            if r is None:
                s.add(RememberedLogin(userid=userid, username=username, password_hash=password_hash,
                                      role=role, last_success_at=now))
            else:
                r.username, r.password_hash, r.role, r.last_success_at = username, password_hash, role, now
            await s.commit()

    async def delete_remembered(self, userid: str) -> bool:
        async with self._sf() as s:
            res = await s.execute(delete(RememberedLogin).where(RememberedLogin.userid == userid))
            await s.commit()
            return (res.rowcount or 0) > 0

    async def list_remembered(self) -> List[Dict[str, Any]]:
        async with self._sf() as s:
            rows = (await s.execute(select(RememberedLogin).order_by(RememberedLogin.userid))).scalars().all()
            return [{c: getattr(r, c) for c in REMEMBERED_COLUMNS if c != "password_hash"} for r in rows]

    # ── local agent-only accounts ────────────────────────────────────────────

    async def list_local(self) -> List[Dict[str, Any]]:
        async with self._sf() as s:
            rows = (await s.execute(select(LocalAccount).order_by(LocalAccount.username))).scalars().all()
            return [_row(r, LOCAL_COLUMNS) for r in rows]

    async def get_local(self, account_id: int) -> Optional[Dict[str, Any]]:
        async with self._sf() as s:
            r = await s.get(LocalAccount, account_id)
            return _row(r, LOCAL_COLUMNS) if r else None

    async def get_local_by_name(self, username: str) -> Optional[Dict[str, Any]]:
        """Case-insensitive (names are unique ignoring case)."""
        async with self._sf() as s:
            r = (await s.execute(select(LocalAccount).where(
                func.lower(LocalAccount.username) == (username or "").lower()))).scalars().first()
            return _row(r, LOCAL_COLUMNS) if r else None

    async def create_local(self, fields: Dict[str, Any]) -> Dict[str, Any]:
        async with self._sf() as s:
            r = LocalAccount(**fields)
            s.add(r)
            await s.commit()
            await s.refresh(r)
            return _row(r, LOCAL_COLUMNS)

    async def update_local(self, account_id: int, **fields: Any) -> Optional[Dict[str, Any]]:
        async with self._sf() as s:
            r = await s.get(LocalAccount, account_id)
            if r is None:
                return None
            for k, v in fields.items():
                setattr(r, k, v)
            await s.commit()
            return _row(r, LOCAL_COLUMNS)

    async def delete_local(self, account_id: int) -> bool:
        async with self._sf() as s:
            res = await s.execute(delete(LocalAccount).where(LocalAccount.id == account_id))
            await s.commit()
            return (res.rowcount or 0) > 0

    async def name_in_use_elsewhere(self, username: str, realm: str) -> Optional[str]:
        """Why a new local account name would clash: a legacy app account, or a Proxmox user that signed in here."""
        from Modules.database.db_models import AppUser
        low = (username or "").lower()
        async with self._sf() as s:
            if (await s.execute(select(AppUser.id).where(func.lower(AppUser.username) == low))).first():
                return "an older app account has that name"
            if (await s.execute(select(RememberedLogin.userid).where(
                    func.lower(RememberedLogin.userid) == f"{low}@{realm.lower()}"))).first():
                return "a Proxmox user with that name signs in here"
        return None

    # ── app sessions ─────────────────────────────────────────────────────────

    async def create_session(self, fields: Dict[str, Any]) -> None:
        async with self._sf() as s:
            s.add(AppSession(**fields))
            await s.commit()

    async def get_session(self, hashed: str) -> Optional[Dict[str, Any]]:
        async with self._sf() as s:
            r = await s.get(AppSession, hashed)
            return _row(r, SESSION_COLUMNS) if r else None

    async def touch_session(self, hashed: str, now: datetime) -> None:
        async with self._sf() as s:
            await s.execute(update(AppSession).where(AppSession.token_hash == hashed).values(last_used_at=now))
            await s.commit()

    async def revoke_session(self, hashed: str) -> None:
        async with self._sf() as s:
            await s.execute(update(AppSession).where(AppSession.token_hash == hashed).values(revoked=True))
            await s.commit()

    # ── Proxmox sign-ins (`user_sessions`, written by /login) ──
    # Proxmox tickets can't be revoked; the row is the app's record of the sign-in. It follows the ticket
    # through /auth/renew so /auth/logout (which only has the current ticket) can still find and end it.

    async def renew_proxmox_session(self, old_ticket: str, new_ticket: str, new_csrf: str,
                                    expires_at: datetime) -> int:
        async with self._sf() as s:
            res = await s.execute(
                update(UserSession)
                .where(UserSession.proxmox_ticket == old_ticket, UserSession.is_active.is_(True))
                .values(proxmox_ticket=new_ticket, proxmox_csrf_token=new_csrf, expires_at=expires_at))
            await s.commit()
            return res.rowcount or 0

    async def end_proxmox_session(self, ticket: str, now: datetime) -> int:
        async with self._sf() as s:
            res = await s.execute(
                update(UserSession)
                .where(UserSession.proxmox_ticket == ticket, UserSession.is_active.is_(True))
                .values(is_active=False, expires_at=now))
            await s.commit()
            return res.rowcount or 0

    # ── legacy app_users sign-ins (tickets of the shared PROXMOX_USER account) ──

    async def add_legacy_session(self, hashed: str, username: str, now: datetime, expires_at: datetime) -> None:
        async with self._sf() as s:
            await s.execute(delete(LegacySession).where(LegacySession.expires_at <= now))
            await s.merge(LegacySession(ticket_hash=hashed, username=username, created_at=now, expires_at=expires_at))
            await s.commit()

    async def get_legacy_session(self, hashed: str, now: datetime) -> Optional[Dict[str, Any]]:
        """{username, role, active} for a live row (role and active read from app_users now), else None."""
        async with self._sf() as s:
            r = await s.get(LegacySession, hashed)
            if r is None or _aware(r.expires_at) <= now:
                return None
            u = (await s.execute(select(AppUser).where(AppUser.username == r.username))).scalar_one_or_none()
            return {"username": r.username, "role": u.role if u else None, "active": bool(u and u.is_active)}

    async def delete_legacy_session(self, hashed: str) -> None:
        async with self._sf() as s:
            await s.execute(delete(LegacySession).where(LegacySession.ticket_hash == hashed))
            await s.commit()

    async def revoke_user_sessions(self, username: str, kind: Optional[str] = None) -> int:
        async with self._sf() as s:
            q = update(AppSession).where(func.lower(AppSession.username) == (username or "").lower(),
                                         AppSession.revoked.is_(False))
            if kind:
                q = q.where(AppSession.kind == kind)
            res = await s.execute(q.values(revoked=True))
            await s.commit()
            return res.rowcount or 0

    async def purge_sessions(self, before: datetime) -> int:
        """Drop sessions last used before `before` (long dead either way)."""
        async with self._sf() as s:
            res = await s.execute(delete(AppSession).where(AppSession.last_used_at < before))
            await s.commit()
            return res.rowcount or 0

    # ── audit ────────────────────────────────────────────────────────────────

    async def audit(self, action: str, username: Optional[str], details: Optional[Dict[str, Any]] = None,
                    status: str = "success", error_message: Optional[str] = None) -> None:
        async with self._sf() as s:
            s.add(AuditLog(action=action, username_snapshot=(username or None) and username[:64],
                           details=details, status=status, error_message=error_message, timestamp=utcnow()))
            await s.commit()


_store: Optional[Any] = None


def get_app_auth_store():
    """FastAPI dependency and module-level accessor (the offline checks call set_app_auth_store)."""
    global _store
    if _store is None:
        _store = SqlAppAuthStore()
    return _store


def set_app_auth_store(store) -> None:
    global _store
    _store = store
    _cache.clear()


# ── resolving a session token (used by pve_lookup.resolve_caller) ────────────

# token hash -> (monotonic expiry, row). Short, and cleared on revoke, so a logout or a disabled
# account takes effect at once in this process.
_cache: Dict[str, Tuple[float, Dict[str, Any]]] = {}
CACHE_TTL_S = 15.0


def forget_cached(hashed: Optional[str] = None) -> None:
    if hashed is None:
        _cache.clear()
    else:
        _cache.pop(hashed, None)


async def resolve_app_session(token: str) -> Optional[Dict[str, Any]]:
    """The live session row for an `LPVE:` token (last_used_at refreshed at most once a minute), else None."""
    if not is_app_token(token):
        return None
    hashed = token_hash(token)
    now = utcnow()
    hit = _cache.get(hashed)
    if hit and hit[0] > time.monotonic() and session_usable(hit[1], now):
        row = hit[1]
    else:
        row = await get_app_auth_store().get_session(hashed)
        if not session_usable(row, now):
            _cache.pop(hashed, None)
            return None
    if needs_touch(row, now):
        await get_app_auth_store().touch_session(hashed, now)
        row = dict(row, last_used_at=now)
    _cache[hashed] = (time.monotonic() + CACHE_TTL_S, row)
    if len(_cache) > 1000:
        _cache.pop(next(iter(_cache)))
    return row


def session_out(row: Dict[str, Any]) -> Dict[str, Any]:
    return {"username": row["username"], "userid": row.get("userid"), "role": row["role"], "kind": row["kind"],
            "expires_at": session_expiry(_aware(row["created_at"]), _aware(row["last_used_at"])).isoformat()}
