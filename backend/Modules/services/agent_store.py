"""
DB access for the Local-PVE agents (tables `agents`, `agent_enrollment_tokens`; audit entries in
`audit_log`). Every method opens its own short session and commits, so the long-lived agent and
SSH WebSockets never hold a pooled connection. Rows come back as plain dicts (ids as str).

Routes get the store through `get_agent_store` (a FastAPI dependency), so the offline checks can
swap in an in-memory store.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import delete, select, update

from Modules.database.db_models import AgentEnrollmentToken, AuditLog, LpveAgent

AGENT_COLUMNS = [c.name for c in LpveAgent.__table__.columns]
TOKEN_COLUMNS = [c.name for c in AgentEnrollmentToken.__table__.columns]


def _uuid(value: str) -> Optional[uuid.UUID]:
    try:
        return uuid.UUID(str(value))
    except (ValueError, TypeError):
        return None


def _row(obj: Any, columns: List[str]) -> Dict[str, Any]:
    d = {c: getattr(obj, c) for c in columns}
    d["id"] = str(d["id"])
    return d


class SqlAgentStore:
    def __init__(self, session_factory=None):
        if session_factory is None:
            from Modules.database.connection import AsyncSessionLocal
            session_factory = AsyncSessionLocal
        self._sf = session_factory

    # ── agents ───────────────────────────────────────────────────────────────

    async def list_agents(self) -> List[Dict[str, Any]]:
        async with self._sf() as s:
            rows = (await s.execute(select(LpveAgent).order_by(LpveAgent.name))).scalars().all()
            return [_row(r, AGENT_COLUMNS) for r in rows]

    async def get_agent(self, agent_id: str) -> Optional[Dict[str, Any]]:
        uid = _uuid(agent_id)
        if uid is None:
            return None
        async with self._sf() as s:
            r = await s.get(LpveAgent, uid)
            return _row(r, AGENT_COLUMNS) if r else None

    async def update_agent(self, agent_id: str, **fields: Any) -> Optional[Dict[str, Any]]:
        uid = _uuid(agent_id)
        if uid is None:
            return None
        async with self._sf() as s:
            r = await s.get(LpveAgent, uid)
            if r is None:
                return None
            for k, v in fields.items():
                if k in AGENT_COLUMNS and k != "id":
                    setattr(r, k, v)
            await s.commit()
            return _row(r, AGENT_COLUMNS)

    async def touch_agent(self, agent_id: str, last_seen: datetime) -> None:
        uid = _uuid(agent_id)
        if uid is None:
            return
        async with self._sf() as s:
            await s.execute(update(LpveAgent).where(LpveAgent.id == uid).values(last_seen=last_seen))
            await s.commit()

    async def delete_agent(self, agent_id: str) -> bool:
        uid = _uuid(agent_id)
        if uid is None:
            return False
        async with self._sf() as s:
            res = await s.execute(delete(LpveAgent).where(LpveAgent.id == uid))
            await s.commit()
            return (res.rowcount or 0) > 0

    async def enroll(self, token_hash: str, now: datetime, agent: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Use one of the token's uses and create the agent, in one transaction. None if the token
        is unknown, revoked, expired or used up."""
        async with self._sf() as s:
            res = await s.execute(
                update(AgentEnrollmentToken)
                .where(
                    AgentEnrollmentToken.token_hash == token_hash,
                    AgentEnrollmentToken.revoked.is_(False),
                    AgentEnrollmentToken.expires_at > now,
                    AgentEnrollmentToken.uses < AgentEnrollmentToken.max_uses,
                )
                .values(uses=AgentEnrollmentToken.uses + 1)
                .returning(AgentEnrollmentToken.id, AgentEnrollmentToken.created_by)
            )
            hit = res.first()
            if hit is None:
                await s.rollback()
                return None
            fields = {k: v for k, v in agent.items() if k in AGENT_COLUMNS}
            fields["id"] = _uuid(fields["id"])
            fields.setdefault("enrolled_by", hit.created_by)
            row = LpveAgent(**fields)
            s.add(row)
            await s.commit()
            await s.refresh(row)
            out = _row(row, AGENT_COLUMNS)
            out["token_id"] = str(hit.id)
            return out

    # ── enrollment tokens ────────────────────────────────────────────────────

    async def list_tokens(self) -> List[Dict[str, Any]]:
        async with self._sf() as s:
            rows = (await s.execute(
                select(AgentEnrollmentToken).order_by(AgentEnrollmentToken.created_at.desc())
            )).scalars().all()
            return [_row(r, TOKEN_COLUMNS) for r in rows]

    async def create_token(self, fields: Dict[str, Any]) -> Dict[str, Any]:
        async with self._sf() as s:
            row = AgentEnrollmentToken(**{k: v for k, v in fields.items() if k in TOKEN_COLUMNS})
            s.add(row)
            await s.commit()
            await s.refresh(row)
            return _row(row, TOKEN_COLUMNS)

    async def revoke_token(self, token_id: str) -> Optional[Dict[str, Any]]:
        uid = _uuid(token_id)
        if uid is None:
            return None
        async with self._sf() as s:
            r = await s.get(AgentEnrollmentToken, uid)
            if r is None:
                return None
            r.revoked = True
            await s.commit()
            return _row(r, TOKEN_COLUMNS)

    # ── audit ────────────────────────────────────────────────────────────────

    async def audit(self, action: str, username: Optional[str], details: Optional[Dict[str, Any]] = None,
                    node: Optional[str] = None, vmid: Optional[int] = None, status: str = "success",
                    error_message: Optional[str] = None) -> None:
        async with self._sf() as s:
            s.add(AuditLog(action=action, username_snapshot=(username or None) and username[:64],
                           node=node, vmid=vmid, details=details, status=status,
                           error_message=error_message, timestamp=datetime.now(timezone.utc)))
            await s.commit()


_store: Optional[SqlAgentStore] = None


def get_agent_store() -> SqlAgentStore:
    """FastAPI dependency (overridden in the offline checks)."""
    global _store
    if _store is None:
        _store = SqlAgentStore()
    return _store
