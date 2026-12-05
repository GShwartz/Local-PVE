"""
Storage for per-user permissions (table `user_permissions`), with a short in-process cache so the permission
gate doesn't hit the DB on every request. Single backend process (like agent_hub).

`get_permissions_store()` returns the SQL store; the offline checks swap in a memory store with
`set_permissions_store()`. Reads never fail a request: on a DB error a user counts as having no saved row
(so an operator gets the defaults), cached briefly; writes raise for the route to report.
"""
from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import delete, select

from Modules.services import permissions_pure as P

CACHE_TTL_S = 10.0


class SqlPermissionsStore:
    def __init__(self, session_factory=None):
        if session_factory is None:
            from Modules.database.connection import AsyncSessionLocal
            session_factory = AsyncSessionLocal
        self._sf = session_factory

    async def get(self, username: str) -> Optional[List[str]]:
        from Modules.database.db_models import UserPermission
        async with self._sf() as s:
            row = await s.get(UserPermission, username)
            return list(row.permissions or []) if row else None

    async def put(self, username: str, perms: List[str], who: Optional[str]) -> None:
        from Modules.database.db_models import UserPermission
        async with self._sf() as s:
            row = await s.get(UserPermission, username)
            now = datetime.now(timezone.utc)
            if row is None:
                s.add(UserPermission(username=username, permissions=perms, updated_by=who, updated_at=now))
            else:
                row.permissions = perms
                row.updated_by = who
                row.updated_at = now
            await s.commit()

    async def delete(self, username: str) -> bool:
        from Modules.database.db_models import UserPermission
        async with self._sf() as s:
            res = await s.execute(delete(UserPermission).where(UserPermission.username == username))
            await s.commit()
            return (res.rowcount or 0) > 0

    async def all(self) -> Dict[str, List[str]]:
        from Modules.database.db_models import UserPermission
        async with self._sf() as s:
            rows = (await s.execute(select(UserPermission))).scalars().all()
            return {r.username: list(r.permissions or []) for r in rows}


class MemoryPermissionsStore:
    """For the offline checks."""

    def __init__(self):
        self.rows: Dict[str, List[str]] = {}
        self.fail = False

    def _up(self):
        if self.fail:
            raise RuntimeError("db down")

    async def get(self, username):
        self._up()
        v = self.rows.get(username)
        return list(v) if v is not None else None

    async def put(self, username, perms, who):
        self._up()
        self.rows[username] = list(perms)

    async def delete(self, username):
        self._up()
        return self.rows.pop(username, None) is not None

    async def all(self):
        self._up()
        return {k: list(v) for k, v in self.rows.items()}


_store: Any = None
_cache: Dict[str, tuple] = {}


def get_permissions_store():
    global _store
    if _store is None:
        _store = SqlPermissionsStore()
    return _store


def set_permissions_store(store) -> None:
    global _store
    _store = store
    invalidate()


def invalidate(username: Optional[str] = None) -> None:
    if username is None:
        _cache.clear()
    else:
        _cache.pop(P.user_key(username), None)


async def stored_for(username: Any) -> Optional[List[str]]:
    """The saved list for this user, or None (no row, or the DB is unreachable)."""
    key = P.user_key(username)
    hit = _cache.get(key)
    if hit is not None and time.monotonic() - hit[0] < CACHE_TTL_S:
        return hit[1]
    try:
        value = await get_permissions_store().get(key)
    except Exception:
        value = None
    _cache[key] = (time.monotonic(), value)
    return value


async def permissions_for(caller: Dict[str, Any]) -> List[str]:
    """The effective permissions of a caller from pve_lookup.resolve_caller ({username, role, ...})."""
    role = caller.get("role")
    if role != "operator":
        return P.effective(role, None)
    return P.effective(role, await stored_for(caller.get("username")))


async def caller_can(caller: Dict[str, Any], key: Optional[str]) -> bool:
    if key is None:
        return True
    if caller.get("role") == "admin":
        return True
    if key == P.ADMIN:
        return False
    return P.allowed(caller.get("role"), await permissions_for(caller), key)
