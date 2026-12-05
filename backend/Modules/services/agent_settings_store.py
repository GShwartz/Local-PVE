"""
Storage for the agents settings (Phase 4): table `agent_settings` (scope -> JSONB value), with a short
in-process cache so every action request doesn't hit the DB. Single backend process (like agent_hub).

`get_settings_store()` returns the SQL store; the offline checks swap in a memory store with
`set_settings_store()`. Reads never fail a request: on a DB error they answer the built-in defaults
(cached briefly), and writes raise for the route to report.
"""
from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import delete, select

from Modules.services import agent_settings_pure as S

GLOBAL_SCOPE = "global"
CACHE_TTL_S = 10.0


class SqlAgentSettingsStore:
    def __init__(self, session_factory=None):
        if session_factory is None:
            from Modules.database.connection import AsyncSessionLocal
            session_factory = AsyncSessionLocal
        self._sf = session_factory

    async def get(self, scope: str) -> Optional[Dict[str, Any]]:
        from Modules.database.db_models import AgentSetting
        async with self._sf() as s:
            row = await s.get(AgentSetting, scope)
            return row.value if row else None

    async def put(self, scope: str, value: Dict[str, Any], who: Optional[str]) -> None:
        from Modules.database.db_models import AgentSetting
        async with self._sf() as s:
            row = await s.get(AgentSetting, scope)
            if row is None:
                s.add(AgentSetting(scope=scope, value=value, updated_by=who, updated_at=datetime.now(timezone.utc)))
            else:
                row.value = value
                row.updated_by = who
                row.updated_at = datetime.now(timezone.utc)
            await s.commit()

    async def delete(self, scope: str) -> bool:
        from Modules.database.db_models import AgentSetting
        async with self._sf() as s:
            res = await s.execute(delete(AgentSetting).where(AgentSetting.scope == scope))
            await s.commit()
            return (res.rowcount or 0) > 0

    async def scopes(self) -> List[str]:
        from Modules.database.db_models import AgentSetting
        async with self._sf() as s:
            return list((await s.execute(select(AgentSetting.scope))).scalars().all())


_store: Any = None
_cache: Dict[str, tuple] = {}


def get_settings_store():
    global _store
    if _store is None:
        _store = SqlAgentSettingsStore()
    return _store


def set_settings_store(store) -> None:
    """For the offline checks."""
    global _store
    _store = store
    invalidate()


def invalidate(scope: Optional[str] = None) -> None:
    if scope is None:
        _cache.clear()
    else:
        _cache.pop(scope, None)


async def _cached(scope: str) -> Any:
    hit = _cache.get(scope)
    if hit is not None and time.monotonic() - hit[0] < CACHE_TTL_S:
        return hit[1]
    try:
        value = await get_settings_store().get(scope)
    except Exception:
        value = None  # DB unreachable: built-in defaults (cached briefly too)
    _cache[scope] = (time.monotonic(), value)
    return value


async def load_global() -> Dict[str, Any]:
    """The global settings, every field filled (built-in where unset)."""
    return S.normalize_global(await _cached(GLOBAL_SCOPE))


async def load_overrides(agent_id: str) -> Dict[str, Any]:
    return S.normalize_overrides(await _cached(str(agent_id)))


async def effective_for(agent_id: str) -> Dict[str, Any]:
    return S.merge_settings(await load_global(), await load_overrides(agent_id))


async def apply_defaults(agent: Dict[str, Any], action: str, params: Any) -> Any:
    """Fill the action parameters the caller left out (never fails: built-ins on a DB error)."""
    try:
        eff = await effective_for(agent["id"])
    except Exception:
        eff = S.builtin_settings()
    return S.apply_action_defaults(action, params, agent.get("os"), eff)


async def config_for_push(agent_config: Any, agent_id: Optional[str] = None) -> Dict[str, Any]:
    """What to push to an agent: its own config + the global watcher when it has none + the effective tray policy
    (with the agent's own override when `agent_id` is given). On a DB error: built-ins (tray updates off)."""
    try:
        g = await load_global()
    except Exception:
        g = None
    try:
        o = await load_overrides(agent_id) if agent_id else None
    except Exception:
        o = None
    return S.pushed_config(agent_config, g, o)
