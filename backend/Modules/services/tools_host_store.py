"""
DB access for Integrations → Portainer tools host (table `tools_hosts`; audit entries in `audit_log`).
Rows come back as plain dicts. Never holds a password (services/tools_host_pure.py public_access/parse_result).
`MemoryToolsHostStore` stands in for the offline check.
"""
from __future__ import annotations

import copy
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import delete, select

COLUMNS = ("id", "host", "state_dir", "status", "info", "access", "settings", "last_run", "created_at",
           "updated_at", "updated_by")


def _now() -> datetime:
    return datetime.now(timezone.utc)


class SqlToolsHostStore:
    def __init__(self, session_factory=None):
        if session_factory is None:
            from Modules.database.connection import AsyncSessionLocal
            session_factory = AsyncSessionLocal
        self._sf = session_factory

    @staticmethod
    def _row(obj: Any) -> Dict[str, Any]:
        return {c: getattr(obj, c) for c in COLUMNS}

    async def list(self) -> List[Dict[str, Any]]:
        from Modules.database.db_models import ToolsHost
        async with self._sf() as s:
            rows = (await s.execute(select(ToolsHost).order_by(ToolsHost.host))).scalars().all()
            return [self._row(r) for r in rows]

    async def get(self, rec_id: str) -> Optional[Dict[str, Any]]:
        from Modules.database.db_models import ToolsHost
        async with self._sf() as s:
            r = await s.get(ToolsHost, rec_id)
            return self._row(r) if r else None

    async def find(self, host: str, state_dir: str) -> Optional[Dict[str, Any]]:
        from Modules.database.db_models import ToolsHost
        async with self._sf() as s:
            r = (await s.execute(select(ToolsHost).where(ToolsHost.host == host, ToolsHost.state_dir == state_dir))
                 ).scalars().first()
            return self._row(r) if r else None

    async def save(self, rec: Dict[str, Any]) -> Dict[str, Any]:
        from Modules.database.db_models import ToolsHost
        async with self._sf() as s:
            obj = await s.get(ToolsHost, rec["id"]) if rec.get("id") else None
            if obj is None:
                obj = ToolsHost(id=rec.get("id") or str(uuid.uuid4()))
                s.add(obj)
            for k in ("host", "state_dir", "status", "info", "access", "settings", "last_run", "updated_by"):
                if k in rec:
                    setattr(obj, k, rec[k])
            obj.updated_at = _now()
            await s.commit()
            await s.refresh(obj)
            return self._row(obj)

    async def delete(self, rec_id: str) -> bool:
        from Modules.database.db_models import ToolsHost
        async with self._sf() as s:
            res = await s.execute(delete(ToolsHost).where(ToolsHost.id == rec_id))
            await s.commit()
            return bool(res.rowcount)

    async def audit(self, action: str, username: Optional[str], details: Dict[str, Any], status: str = "success",
                    error_message: Optional[str] = None) -> None:
        from Modules.database.db_models import AuditLog
        async with self._sf() as s:
            s.add(AuditLog(action=action, username_snapshot=(username or None) and username[:64], details=details,
                           status=status, error_message=error_message and error_message[:500],
                           timestamp=_now()))
            await s.commit()


class MemoryToolsHostStore:
    def __init__(self) -> None:
        self.rows: Dict[str, Dict[str, Any]] = {}
        self.audits: List[Dict[str, Any]] = []

    async def list(self) -> List[Dict[str, Any]]:
        return [copy.deepcopy(r) for r in sorted(self.rows.values(), key=lambda r: r["host"])]

    async def get(self, rec_id: str) -> Optional[Dict[str, Any]]:
        r = self.rows.get(rec_id)
        return copy.deepcopy(r) if r else None

    async def find(self, host: str, state_dir: str) -> Optional[Dict[str, Any]]:
        for r in self.rows.values():
            if r["host"] == host and r["state_dir"] == state_dir:
                return copy.deepcopy(r)
        return None

    async def save(self, rec: Dict[str, Any]) -> Dict[str, Any]:
        rid = rec.get("id") or str(uuid.uuid4())
        row = self.rows.get(rid) or {c: None for c in COLUMNS} | {"id": rid, "created_at": _now()}
        row.update({k: copy.deepcopy(v) for k, v in rec.items() if k in COLUMNS and k != "id"})
        row["updated_at"] = _now()
        self.rows[rid] = row
        return copy.deepcopy(row)

    async def delete(self, rec_id: str) -> bool:
        return self.rows.pop(rec_id, None) is not None

    async def audit(self, action: str, username: Optional[str], details: Dict[str, Any], status: str = "success",
                    error_message: Optional[str] = None) -> None:
        self.audits.append({"action": action, "username": username, "details": details, "status": status,
                            "error": error_message})


_store: Optional[Any] = None


def get_tools_host_store():
    """FastAPI dependency (overridden in the offline check)."""
    global _store
    if _store is None:
        _store = SqlToolsHostStore()
    return _store
