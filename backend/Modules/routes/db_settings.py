"""
Settings → Database (admin only; `ticket` query param, Proxmox ticket or app session token):

  GET  /db-settings            {settings, active_pool, next_pool, env_pool, limits, stats, recommendation,
                                last_cleanup, restart_needed, file}
  POST /db-settings/estimate   {estimate, pool?, retention?} -> recommendation (nothing saved)
  PUT  /db-settings            {estimate?, pool?, retention?} -> saved (audited `db_settings`); the pool applies
                               on the next backend start, retention on the next clean-up
  POST /db-settings/cleanup    run the retention clean-up now (audited when it deleted anything)

The math is in services/db_sizing_pure.py, the file in services/db_settings_store.py, the clean-up and the
statistics in services/db_retention.py. PostgreSQL server settings are only recommended (the app's database user
isn't a superuser): the page shows the commands to apply them on the database machine.
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from Modules.services import db_retention as R
from Modules.services import db_settings_store as STORE
from Modules.services import db_sizing_pure as Z
from Modules.services import pve_lookup

router = APIRouter()


async def _admin(ticket: str = Query(...), csrf_token: Optional[str] = Query(None)) -> Dict[str, Any]:
    caller = await pve_lookup.resolve_caller(ticket)
    if caller.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Database settings: this needs an admin.")
    return caller


def _active_pool() -> Dict[str, int]:
    from Modules.database.connection import ACTIVE_POOL
    return dict(ACTIVE_POOL)


def _limits() -> Dict[str, Any]:
    def lim(fields):
        return {k: {"min": v[0], "max": v[1], "default": v[2]} for k, v in fields.items()}
    return {"estimate": lim(Z.ESTIMATE_FIELDS), "pool": lim(Z.POOL_FIELDS), "retention": lim(Z.RETENTION_FIELDS),
            "audit_days_min": Z.AUDIT_DAYS_MIN}


async def _recommend(est, pool, retention, fresh: bool = False) -> Dict[str, Any]:
    stats = await R.db_stats(fresh=fresh)
    return Z.recommend(est, pool, retention, audit_row_bytes=stats.get("audit_row_bytes"),
                       server={"settings": stats.get("settings") or {}})


async def _audit(who: Optional[str], details: Dict[str, Any]) -> None:
    try:
        from Modules.database.db_models import AuditLog
        async with R._sf()() as s:
            s.add(AuditLog(username_snapshot=who, action="db_settings", details=details, status="success"))
            await s.commit()
    except Exception:
        pass


async def _view(fresh: bool = False) -> Dict[str, Any]:
    settings = STORE.load()
    active, nxt = _active_pool(), STORE.effective_pool()
    stats = await R.db_stats(fresh=fresh)
    return {
        "settings": settings,
        "active_pool": active,
        "next_pool": nxt,
        "env_pool": STORE.env_pool_overrides(),
        "restart_needed": active != nxt,
        "limits": _limits(),
        "stats": stats,
        "recommendation": await _recommend(settings["estimate"], settings["pool"], settings["retention"]),
        "last_cleanup": R.last_run(),
        "schedule": {"first_run_s": R.FIRST_RUN_S, "every_s": R.EVERY_S},
        "file": STORE.settings_path(),
    }


@router.get("/db-settings")
async def get_db_settings(fresh: bool = Query(False), caller=Depends(_admin)):
    return await _view(fresh)


class EstimateBody(BaseModel):
    estimate: Optional[Dict[str, Any]] = None
    pool: Optional[Dict[str, Any]] = None
    retention: Optional[Dict[str, Any]] = None


@router.post("/db-settings/estimate")
async def estimate(body: EstimateBody, caller=Depends(_admin)):
    try:
        merged = Z.validate_settings({"estimate": body.estimate or {}, "pool": body.pool or {},
                                      "retention": body.retention or {}}, STORE.load())
    except Z.SizingError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return await _recommend(merged["estimate"], merged["pool"], merged["retention"])


@router.put("/db-settings")
async def put_db_settings(body: EstimateBody, caller=Depends(_admin)):
    current = STORE.load()
    sent = {k: v for k, v in (("estimate", body.estimate), ("pool", body.pool), ("retention", body.retention))
            if v is not None}
    try:
        merged = Z.validate_settings(sent, current)
    except Z.SizingError as e:
        raise HTTPException(status_code=400, detail=str(e))
    try:
        STORE.save(merged, caller.get("username"))
    except OSError as e:
        raise HTTPException(status_code=500, detail=f"Couldn't write the settings file: {type(e).__name__}")
    changed = {sec: {"from": current[sec], "to": merged[sec]} for sec in ("estimate", "pool", "retention")
               if current[sec] != merged[sec]}
    if changed:
        await _audit(caller.get("username"), {"changed": changed})
    return await _view()


@router.post("/db-settings/cleanup")
async def cleanup_now(caller=Depends(_admin)):
    result = await R.run_cleanup(caller.get("username") or "admin")
    if result.get("busy"):
        raise HTTPException(status_code=409, detail=result["error"])
    return {"result": result, "stats": await R.db_stats(fresh=True)}
