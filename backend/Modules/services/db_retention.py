"""
Settings → Database: the retention clean-up and the database statistics the page shows.

Clean-up (`run_cleanup`), with the saved retention (services/db_settings_store.py):
  - audit_log rows older than `audit_days` (0 = keep forever);
  - user_sessions that expired more than `sessions_days` ago (they hold raw Proxmox tickets);
  - app_sessions created more than `sessions_days` + 12 h ago (an app session lives 12 h at most);
  - legacy_sessions that expired more than `sessions_days` ago;
  - agent_command_history (terminal history, §16) older than `history_days` (0 = keep forever).
Deletes go in batches of BATCH rows (short transactions, no long table locks). A run that deleted anything is
audited (`db_retention_cleanup`, who = the admin, or "system" for the scheduled run). The scheduled loop
(`retention_loop`, started by main.py's lifespan) runs 2 minutes after start and then every 6 hours.

Statistics (`db_stats`) are read-only; PostgreSQL-only parts (sizes, server settings) are None elsewhere.
"""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from sqlalchemy import delete, func, select, text

from Modules.database.db_models import (
    AgentCommandHistory, AppSession, AuditLog, LegacySession, LpveAgent, UserSession)
from Modules.services import db_settings_store as STORE
from Modules.services.db_sizing_pure import cleanup_cutoffs

BATCH = 5_000
FIRST_RUN_S = 120.0
EVERY_S = 6 * 3600.0
SERVER_SETTINGS = ("max_connections", "shared_buffers", "effective_cache_size", "work_mem", "maintenance_work_mem",
                   "wal_buffers", "checkpoint_completion_target", "min_wal_size", "max_wal_size", "random_page_cost",
                   "effective_io_concurrency")

log = logging.getLogger("db_retention")
_state: Dict[str, Any] = {"last_run": None, "running": False}
_lock = asyncio.Lock()


def _sf():
    from Modules.database.connection import AsyncSessionLocal
    return AsyncSessionLocal


def set_session_factory(sf) -> None:
    """For the offline check (SQLite)."""
    global _sf
    _sf = lambda: sf  # noqa: E731


def last_run() -> Optional[Dict[str, Any]]:
    return _state["last_run"]


async def _delete_batched(model, pk, cond) -> int:
    total = 0
    while True:
        async with _sf()() as s:
            ids = select(pk).where(cond).limit(BATCH).scalar_subquery()
            res = await s.execute(delete(model).where(pk.in_(ids)).execution_options(synchronize_session=False))
            await s.commit()
        n = res.rowcount or 0
        total += n
        if n < BATCH:
            return total
        await asyncio.sleep(0)  # let requests in between batches


async def run_cleanup(who: str = "system", now: Optional[datetime] = None) -> Dict[str, Any]:
    """Delete what the retention settings say; returns {at, by, deleted: {table: n}, error}."""
    if _lock.locked():
        return {"at": None, "by": who, "deleted": {}, "error": "a clean-up is already running", "busy": True}
    async with _lock:
        now = now or datetime.now(timezone.utc)
        retention = STORE.load()["retention"]
        cut = cleanup_cutoffs(retention, now)
        deleted: Dict[str, int] = {}
        error = None
        started = time.monotonic()
        try:
            if cut["audit_before"] is not None:
                deleted["audit_log"] = await _delete_batched(AuditLog, AuditLog.id, AuditLog.timestamp < cut["audit_before"])
            deleted["user_sessions"] = await _delete_batched(
                UserSession, UserSession.id, UserSession.expires_at < cut["sessions_ended_before"])
            deleted["app_sessions"] = await _delete_batched(
                AppSession, AppSession.token_hash, AppSession.created_at < cut["app_sessions_created_before"])
            deleted["legacy_sessions"] = await _delete_batched(
                LegacySession, LegacySession.ticket_hash, LegacySession.expires_at < cut["sessions_ended_before"])
            if cut["history_before"] is not None:
                deleted["agent_command_history"] = await _delete_batched(
                    AgentCommandHistory, AgentCommandHistory.id,
                    AgentCommandHistory.created_at < cut["history_before"])
        except Exception as e:  # keep what was done; report the rest
            error = f"{type(e).__name__}: {e}"[:300]
            log.warning(f"Retention clean-up failed: {error}")
        result = {"at": now.isoformat(), "by": who, "deleted": deleted, "error": error,
                  "seconds": round(time.monotonic() - started, 2),
                  "retention": dict(retention)}
        _state["last_run"] = result
        if any(deleted.values()) or (error and who != "system"):
            await _audit(who, result)
        return result


async def _audit(who: str, result: Dict[str, Any]) -> None:
    try:
        async with _sf()() as s:
            s.add(AuditLog(username_snapshot=who, action="db_retention_cleanup",
                           details={"deleted": result["deleted"], "retention": result["retention"]},
                           status="failure" if result["error"] else "success", error_message=result["error"]))
            await s.commit()
    except Exception:
        pass


async def retention_loop() -> None:
    await asyncio.sleep(FIRST_RUN_S)
    while True:
        try:
            await run_cleanup("system")
        except Exception as e:  # never let the loop die
            log.warning(f"Retention clean-up error: {type(e).__name__}")
        await asyncio.sleep(EVERY_S)


# ── statistics ───────────────────────────────────────────────────────────────

_stats_cache: Dict[str, Any] = {"at": 0.0, "value": None}
STATS_TTL_S = 30.0


async def db_stats(fresh: bool = False) -> Dict[str, Any]:
    if not fresh and _stats_cache["value"] is not None and time.monotonic() - _stats_cache["at"] < STATS_TTL_S:
        return _stats_cache["value"]
    out: Dict[str, Any] = {"engine": None, "version": None, "size_bytes": None, "tables": [], "settings": {},
                           "agents": None, "audit_rows": None, "audit_rows_per_day_30d": None,
                           "audit_row_bytes": None, "error": None}
    try:
        async with _sf()() as s:
            dialect = s.bind.dialect.name if s.bind is not None else None
            out["engine"] = dialect
            out["agents"] = (await s.execute(select(func.count()).select_from(LpveAgent))).scalar_one()
            out["audit_rows"] = (await s.execute(select(func.count()).select_from(AuditLog))).scalar_one()
            since = datetime.now(timezone.utc).timestamp() - 30 * 86400
            recent = (await s.execute(select(func.count()).select_from(AuditLog).where(
                AuditLog.timestamp >= datetime.fromtimestamp(since, timezone.utc)))).scalar_one()
            out["audit_rows_per_day_30d"] = round(recent / 30.0, 1)
            if dialect == "postgresql":
                out["version"] = (await s.execute(text("SHOW server_version"))).scalar_one()
                out["size_bytes"] = (await s.execute(text("SELECT pg_database_size(current_database())"))).scalar_one()
                rows = (await s.execute(text(
                    "SELECT relname, n_live_tup, pg_total_relation_size(relid) FROM pg_stat_user_tables "
                    "ORDER BY pg_total_relation_size(relid) DESC"))).all()
                out["tables"] = [{"name": r[0], "rows": int(r[1]), "bytes": int(r[2])} for r in rows]
                settings = (await s.execute(text(
                    "SELECT name, setting, unit FROM pg_settings WHERE name = ANY(:names)"),
                    {"names": list(SERVER_SETTINGS)})).all()
                out["settings"] = {r[0]: _pg_value(r[1], r[2]) for r in settings}
                audit = next((t for t in out["tables"] if t["name"] == "audit_log"), None)
                if audit and audit["rows"] >= 200:
                    out["audit_row_bytes"] = int(audit["bytes"] / audit["rows"])
    except Exception as e:
        out["error"] = f"{type(e).__name__}"
    _stats_cache.update(at=time.monotonic(), value=out)
    return out


def _pg_value(setting: str, unit: Optional[str]) -> str:
    """pg_settings value in the same notation as the recommendations (8kB pages → MB/GB)."""
    if not unit:
        return setting
    mult = {"8kB": 8 * 1024, "kB": 1024, "MB": 1024 * 1024, "B": 1}.get(unit)
    try:
        n = int(setting)
    except ValueError:
        return setting
    if mult is None or n < 0:
        return setting
    b = n * mult
    mb = b // (1024 * 1024)
    if b % (1024 * 1024):
        return f"{b // 1024}kB"
    return f"{mb // 1024}GB" if mb and mb % 1024 == 0 else f"{mb}MB"
