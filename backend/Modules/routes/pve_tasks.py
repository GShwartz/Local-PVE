"""
PVE Management → Task History (node task list, task log, stop). Routes under /pve/nodes/{node}/tasks* (2026-12-06).

GET    /pve/nodes/{node}/tasks              ?start&limit&type&user&vmid&errors&running&status&since&until
                                            → {tasks: [shaped rows], start, limit, total, has_more, running}
GET    /pve/cluster/tasks                   → {tasks: [...]}  (the cluster's recent tasks, every node)
GET    /pve/nodes/{node}/tasks/{upid}/log   ?start&limit  → {lines: [{n, t}], start, total}
                                            (no start = the last `limit` lines)
GET    /pve/nodes/{node}/tasks/{upid}       → task status (running/ok/warning/error, exit status, description)
DELETE /pve/nodes/{node}/tasks/{upid}       → stop a running task (admin; audited pve_task_stop)

A UPID names its own node: log/status/stop go to that node (a cluster task can run elsewhere), and a UPID that
isn't a valid one is a 400. UPIDs use the `:path` converter, since a task id could hold '/' once decoded.
Proxmox sends `total` next to `data` for these lists; PveApi.request returns only `data`, so `get_with_total`
reads both (same client, auth, test hooks and error mapping as PveApi).
"""
from typing import Any, Dict, Mapping, Optional, Tuple

import httpx
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from Modules.database.connection import get_db
from Modules.services import pve_api
from Modules.services import pve_tasks_pure as P
from Modules.services.pve_api import PveApi, audit, seg

router = APIRouter()


async def get_with_total(api: PveApi, path: str, params: Optional[Mapping[str, Any]] = None,
                         what: str = "Read from Proxmox") -> Tuple[Any, Optional[int]]:
    """GET → (data, total). Proxmox puts `total` beside `data` for task lists and logs."""
    url = f"{pve_api.PROXMOX_BASE_URL}{path}"
    try:
        async with api._client() as c:
            resp = await c.get(url, params=pve_api.clean(params) or None, headers=api._headers(False))
    except httpx.TimeoutException:
        raise HTTPException(504, f"{what}: Proxmox didn't answer in time.")
    except httpx.HTTPError as e:
        raise HTTPException(502, f"{what}: Proxmox is unreachable ({e.__class__.__name__}).")
    if resp.status_code != 200:
        raise pve_api.map_error(resp.status_code, pve_api._detail(resp), what)
    try:
        body = resp.json()
    except ValueError:
        return None, None
    if not isinstance(body, dict):
        return None, None
    total = body.get("total")
    try:
        total = int(total) if total is not None else None
    except (TypeError, ValueError):
        total = None
    return body.get("data"), total


def _upid(upid: str) -> Dict[str, Any]:
    p = P.parse_upid(upid)
    if not p:
        raise HTTPException(400, "That isn't a Proxmox task ID (UPID).")
    return p


@router.get("/pve/nodes/{node}/tasks")
async def list_tasks(node: str, csrf_token: str, ticket: str, start: int = 0, limit: int = 50,
                     type: Optional[str] = None, user: Optional[str] = None, vmid: Optional[str] = None,
                     errors: bool = False, running: bool = False, status: Optional[str] = None,
                     since: Optional[int] = None, until: Optional[int] = None):
    try:
        f = P.task_filters(start=start, limit=limit, typefilter=type, userfilter=user, vmid=vmid, errors=errors,
                           source="active" if running else None, statusfilter=status, since=since, until=until)
    except ValueError as e:
        raise HTTPException(400, str(e))
    api = PveApi(ticket, csrf_token)
    # One extra row tells whether there's a next page when Proxmox sends no total (source=active doesn't).
    q = {**f, "limit": f["limit"] + 1}
    data, total = await get_with_total(api, f"/nodes/{seg(node)}/tasks", q, what="Read the task history")
    rows = [r for r in (P.shape_task(t) for t in (data or [])) if r]
    page = P.page_info(f["start"], f["limit"], rows, total)
    rows = rows[: f["limit"]]
    return {"tasks": rows, **page, "running": sum(1 for r in rows if r["state"] == "running")}


@router.get("/pve/cluster/tasks")
async def cluster_tasks(csrf_token: str, ticket: str):
    api = PveApi(ticket, csrf_token)
    data = await api.get("/cluster/tasks", what="Read the cluster's recent tasks")
    rows = [r for r in (P.shape_task(t) for t in (data or [])) if r]
    rows.sort(key=lambda r: -(r["starttime"] or 0))
    return {"tasks": rows, "running": sum(1 for r in rows if r["state"] == "running")}


# Declared before the status route: `{upid:path}` would otherwise swallow '/log'.
@router.get("/pve/nodes/{node}/tasks/{upid:path}/log")
async def task_log(node: str, upid: str, csrf_token: str, ticket: str, start: Optional[int] = None, limit: int = 500):
    p = _upid(upid)
    if not 1 <= limit <= 5000:
        raise HTTPException(400, "limit must be between 1 and 5000")
    if start is not None and start < 0:
        raise HTTPException(400, "start must be 0 or more")
    api = PveApi(ticket, csrf_token)
    path = f"/nodes/{seg(p['node'])}/tasks/{seg(upid)}/log"
    total = None
    if start is None:  # tail: learn the length first
        _, total = await get_with_total(api, path, {"start": 0, "limit": 1}, what="Read the task log")
    first = P.log_window(total, start, limit)
    data, total2 = await get_with_total(api, path, {"start": first, "limit": limit}, what="Read the task log")
    lines = P.log_lines(data)
    return {"lines": lines, "start": first, "total": total2 if total2 is not None else total, "node": p["node"]}


@router.get("/pve/nodes/{node}/tasks/{upid:path}")
async def task_status(node: str, upid: str, csrf_token: str, ticket: str):
    p = _upid(upid)
    api = PveApi(ticket, csrf_token)
    s = await api.get(f"/nodes/{seg(p['node'])}/tasks/{seg(upid)}/status", what="Read the task status")
    return P.shape_status(s, upid)


@router.delete("/pve/nodes/{node}/tasks/{upid:path}")
async def stop_task(node: str, upid: str, csrf_token: str, ticket: str, db: AsyncSession = Depends(get_db)):
    p = _upid(upid)
    api = PveApi(ticket, csrf_token)
    await api.delete(f"/nodes/{seg(p['node'])}/tasks/{seg(upid)}", what="Stop the task")
    await audit(db, "pve_task_stop", {"upid": upid, "type": p["type"], "id": p["id"],
                                      "description": P.describe(p["type"], p["id"]), "task_user": p["user"]},
                ticket=ticket, node=p["node"])
    return {"ok": True, "upid": upid}
