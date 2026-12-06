"""
Storage for terminal history rows (docs/AGENTS_DESIGN.md §16): table `agent_command_history`.

A `history_batch` frame is cleaned by agent_history_pure.clean_batch, then stored here. `store_batch` is idempotent:
if any row for `(agent_id, batch_id)` already exists it inserts nothing and reports 0, so a batch the agent re-sends
after a lost ack (even across a backend restart, which clears the in-memory guard) is not duplicated. `recent` feeds
the admin-only "Terminal history" card.

`get_history_store()` returns the SQL store; offline checks pass a session factory (SQLite) directly.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import func, select

from Modules.services import agent_history_pure


def _aid(agent_id: Any) -> uuid.UUID:
    """The agents table keys on Uuid; agent ids arrive as strings (WS path, JSON)."""
    return agent_id if isinstance(agent_id, uuid.UUID) else uuid.UUID(str(agent_id))


def _dt(iso: Optional[str]) -> Optional[datetime]:
    if not iso:
        return None
    try:
        return datetime.fromisoformat(iso)
    except ValueError:
        return None


class SqlHistoryStore:
    def __init__(self, session_factory=None):
        if session_factory is None:
            from Modules.database.connection import AsyncSessionLocal
            session_factory = AsyncSessionLocal
        self._sf = session_factory

    async def store_batch(self, agent_id: str, batch: Dict[str, Any]) -> int:
        """Insert the batch's rows; returns how many were stored (0 if the batch was already stored)."""
        from Modules.database.db_models import AgentCommandHistory
        items = batch.get("items") or []
        bid = batch["batch_id"]
        recorded = _dt(batch.get("reported_at"))
        aid = _aid(agent_id)
        async with self._sf() as s:
            seen = await s.execute(
                select(AgentCommandHistory.id)
                .where(AgentCommandHistory.agent_id == aid, AgentCommandHistory.batch_id == bid)
                .limit(1)
            )
            if seen.first() is not None:
                return 0
            for it in items:
                s.add(AgentCommandHistory(
                    agent_id=aid, os_user=it.get("os_user"), shell=it["shell"], source=it.get("source"),
                    command=it["command"], seq=it.get("seq"), executed_at=_dt(it.get("executed_at")),
                    batch_id=bid, recorded_at=recorded,
                ))
            await s.commit()
        return len(items)

    async def recent(self, agent_id: str, since_id: int = 0, limit: int = 200) -> List[Dict[str, Any]]:
        """Newest-first rows for an agent (id > since_id for incremental polling), each a plain dict."""
        from Modules.database.db_models import AgentCommandHistory as H
        limit = max(1, min(int(limit or 200), 1000))
        async with self._sf() as s:
            rows = (await s.execute(
                select(H).where(H.agent_id == _aid(agent_id), H.id > int(since_id or 0))
                .order_by(H.id.desc()).limit(limit)
            )).scalars().all()
        return [{
            "id": r.id, "user": r.os_user, "shell": r.shell, "source": r.source, "command": r.command,
            "seq": r.seq,
            "executed_at": r.executed_at.astimezone(timezone.utc).isoformat() if r.executed_at else None,
            "recorded_at": r.recorded_at.astimezone(timezone.utc).isoformat() if r.recorded_at else None,
            "created_at": r.created_at.astimezone(timezone.utc).isoformat() if r.created_at else None,
        } for r in rows]

    async def count(self, agent_id: str) -> int:
        from Modules.database.db_models import AgentCommandHistory as H
        async with self._sf() as s:
            return int((await s.execute(
                select(func.count()).select_from(H).where(H.agent_id == _aid(agent_id))
            )).scalar() or 0)


_store: Optional[SqlHistoryStore] = None


def get_history_store() -> SqlHistoryStore:
    global _store
    if _store is None:
        _store = SqlHistoryStore()
    return _store


def set_history_store(store) -> None:
    """For the offline check."""
    global _store
    _store = store
