"""
Datacenter Management → Storage (storage.cfg) and Backup (vzdump jobs), 2026-12-06.

Storage:
  GET    /pve/datacenter/storage                → {storages: [...shape_storage + per-node status], nodes}
  POST   /pve/datacenter/storage                → add (dir, nfs, cifs, pbs)
  PUT    /pve/datacenter/storage/{storage}      → content, nodes, enabled, shared, retention
  DELETE /pve/datacenter/storage/{storage}      → remove the definition (the data stays on disk/share)
  GET    /pve/datacenter/storage/scan/{kind}    → nfs exports / cifs shares / pbs datastores of a server (form helper)
Backup:
  GET    /pve/datacenter/backup                 → {jobs, not_backed_up, storages (backup-capable), guests, pools}
  POST   /pve/datacenter/backup                 → create a job
  PUT    /pve/datacenter/backup/{id}            → update a job
  DELETE /pve/datacenter/backup/{id}
  GET    /pve/datacenter/backup/{id}/included   → which guests the job covers
  POST   /pve/datacenter/backup/{id}/run        → run it now on every node it covers → {tasks: [{node, upid}]}

Reads with the caller's ticket (Proxmox needs Sys.Audit / Datastore.Audit). Writes: admins only
(permissions_pure), audited without secrets.
"""
import asyncio
from typing import Any, Dict, List

from fastapi import APIRouter, Body, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from Modules.database.connection import get_db
from Modules.services import pve_dc_pure as P
from Modules.services.pve_api import PveApi, audit, seg

router = APIRouter()


def _bad(e: P.DcPayloadError) -> HTTPException:
    return HTTPException(400, str(e))


def _safe(d: Dict[str, Any]) -> Dict[str, Any]:
    """Audit details without secrets."""
    return {k: v for k, v in d.items() if k not in ("password", "eab-hmac-key", "data", "keyring", "encryption-key")}


# ── Storage ──────────────────────────────────────────────────────────────────
@router.get("/pve/datacenter/storage")
async def dc_storage(csrf_token: str, ticket: str):
    api = PveApi(ticket, csrf_token)
    cfg, nodes = await asyncio.gather(api.get("/storage", what="Read the storage configuration"),
                                      api.get("/nodes", what="Read nodes"))
    online = sorted(n["node"] for n in nodes or [] if isinstance(n, dict) and n.get("status") == "online")
    status_lists = await asyncio.gather(*(api.try_get(f"/nodes/{seg(n)}/storage") for n in online))
    status: Dict[str, Dict[str, Any]] = {}
    for node, items in zip(online, status_lists):
        for s in items or []:
            if isinstance(s, dict) and s.get("storage"):
                status.setdefault(s["storage"], {})[node] = {
                    "active": bool(s.get("active")), "total": s.get("total"), "used": s.get("used"),
                    "avail": s.get("avail"), "used_fraction": s.get("used_fraction"),
                }
    storages = []
    for s in sorted(cfg or [], key=lambda x: str(x.get("storage"))):
        row = P.shape_storage(s)
        row["status"] = status.get(row["storage"], {})
        storages.append(row)
    return {"storages": storages, "nodes": [n.get("node") for n in nodes or [] if isinstance(n, dict)],
            "addable": list(P.ADDABLE), "content_options": {t: list(c) for t, c in P.STORAGE_CONTENT.items()}}


@router.post("/pve/datacenter/storage")
async def dc_storage_add(csrf_token: str, ticket: str, body: Dict[str, Any] = Body(...),
                         db: AsyncSession = Depends(get_db)):
    try:
        data = P.build_storage_create(body)
    except P.DcPayloadError as e:
        raise _bad(e)
    await PveApi(ticket, csrf_token).post("/storage", data, what=f"Add storage {data['storage']}")
    await audit(db, "pve_storage_add", _safe(data), ticket=ticket)
    return {"ok": True, "storage": data["storage"]}


@router.put("/pve/datacenter/storage/{storage}")
async def dc_storage_update(storage: str, csrf_token: str, ticket: str, body: Dict[str, Any] = Body(...),
                            db: AsyncSession = Depends(get_db)):
    try:
        sid = P.storage_id(storage)
    except P.DcPayloadError as e:
        raise _bad(e)
    api = PveApi(ticket, csrf_token)
    current = await api.get(f"/storage/{seg(sid)}", what=f"Read storage {sid}")
    try:
        data = P.build_storage_update(str((current or {}).get("type")), body)
    except P.DcPayloadError as e:
        raise _bad(e)
    await api.put(f"/storage/{seg(sid)}", data, what=f"Change storage {sid}")
    await audit(db, "pve_storage_update", {"storage": sid, **_safe(data)}, ticket=ticket)
    return {"ok": True}


@router.delete("/pve/datacenter/storage/{storage}")
async def dc_storage_remove(storage: str, csrf_token: str, ticket: str, db: AsyncSession = Depends(get_db)):
    try:
        sid = P.storage_id(storage)
    except P.DcPayloadError as e:
        raise _bad(e)
    api = PveApi(ticket, csrf_token)
    jobs = await api.try_get("/cluster/backup") or []
    users = [j.get("id") for j in jobs if isinstance(j, dict) and j.get("storage") == sid]
    if users:
        raise HTTPException(409, f"Backup job {', '.join(map(str, users))} still writes to {sid}. Change or remove it first.")
    await api.delete(f"/storage/{seg(sid)}", what=f"Remove storage {sid}")
    await audit(db, "pve_storage_remove", {"storage": sid}, ticket=ticket)
    return {"ok": True}


@router.get("/pve/datacenter/storage/scan/{kind}")
async def dc_storage_scan(kind: str, server: str, csrf_token: str, ticket: str, node: str = "",
                          username: str = "", datastore: str = ""):
    """Exports (nfs) or shares (cifs) of a server, through a node (the first online one by default)."""
    if kind not in ("nfs", "cifs"):
        raise HTTPException(400, "Scan supports nfs and cifs.")
    try:
        srv = P.host(server)
        n = P.node_name(node) if node else None
    except P.DcPayloadError as e:
        raise _bad(e)
    api = PveApi(ticket, csrf_token)
    if not n:
        nodes = await api.get("/nodes", what="Read nodes")
        online = [x["node"] for x in nodes or [] if x.get("status") == "online"]
        if not online:
            raise HTTPException(503, "No node is online.")
        n = online[0]
    params: Dict[str, Any] = {"server": srv}
    if kind == "cifs" and username:
        params["username"] = username
    items = await api.get(f"/nodes/{seg(n)}/scan/{kind}", params, what=f"Scan {srv}")
    if kind == "nfs":
        return {"items": [{"name": i.get("path"), "detail": i.get("options")} for i in items or []]}
    return {"items": [{"name": i.get("share"), "detail": i.get("description")} for i in items or []]}


# ── Backup jobs ──────────────────────────────────────────────────────────────
@router.get("/pve/datacenter/backup")
async def dc_backup(csrf_token: str, ticket: str):
    api = PveApi(ticket, csrf_token)
    jobs, missing, storages, guests, pools = await asyncio.gather(
        api.get("/cluster/backup", what="Read backup jobs"),
        api.try_get("/cluster/backup-info/not-backed-up"),
        api.try_get("/storage"),
        api.try_get("/cluster/resources", {"type": "vm"}),
        api.try_get("/pools"),
    )
    return {
        "jobs": sorted((P.shape_backup_job(j) for j in jobs or [] if isinstance(j, dict)), key=lambda j: str(j["id"])),
        "not_backed_up": [{"vmid": g.get("vmid"), "name": g.get("name"), "type": g.get("type")}
                          for g in missing or [] if isinstance(g, dict)],
        "storages": sorted(s["storage"] for s in storages or []
                           if isinstance(s, dict) and "backup" in str(s.get("content", "")).split(",")),
        "guests": sorted(({"vmid": g.get("vmid"), "name": g.get("name"), "type": g.get("type"), "node": g.get("node"),
                           "status": g.get("status"), "template": bool(g.get("template"))}
                          for g in guests or [] if isinstance(g, dict) and g.get("vmid")), key=lambda g: g["vmid"]),
        "pools": sorted(p.get("poolid") for p in pools or [] if isinstance(p, dict) and p.get("poolid")),
        "modes": list(P.BACKUP_MODES), "compress": list(P.COMPRESS),
    }


@router.post("/pve/datacenter/backup")
async def dc_backup_create(csrf_token: str, ticket: str, body: Dict[str, Any] = Body(...),
                           db: AsyncSession = Depends(get_db)):
    try:
        data = P.build_backup_job(body, create=True)
    except P.DcPayloadError as e:
        raise _bad(e)
    await PveApi(ticket, csrf_token).post("/cluster/backup", data, what="Create the backup job")
    await audit(db, "pve_backup_job_create", data, ticket=ticket)
    return {"ok": True}


@router.put("/pve/datacenter/backup/{job_id}")
async def dc_backup_update(job_id: str, csrf_token: str, ticket: str, body: Dict[str, Any] = Body(...),
                           db: AsyncSession = Depends(get_db)):
    jid = _job_id(job_id)
    try:
        data = P.build_backup_job(body, create=False)
    except P.DcPayloadError as e:
        raise _bad(e)
    await PveApi(ticket, csrf_token).put(f"/cluster/backup/{seg(jid)}", data, what="Change the backup job")
    await audit(db, "pve_backup_job_update", {"id": jid, **data}, ticket=ticket)
    return {"ok": True}


def _job_id(job_id: str) -> str:
    if not job_id or len(job_id) > 80 or not all(c.isalnum() or c in "-_" for c in job_id):
        raise HTTPException(400, "Unknown backup job.")
    return job_id


@router.delete("/pve/datacenter/backup/{job_id}")
async def dc_backup_delete(job_id: str, csrf_token: str, ticket: str, db: AsyncSession = Depends(get_db)):
    jid = _job_id(job_id)
    await PveApi(ticket, csrf_token).delete(f"/cluster/backup/{seg(jid)}", what="Remove the backup job")
    await audit(db, "pve_backup_job_delete", {"id": jid}, ticket=ticket)
    return {"ok": True}


@router.get("/pve/datacenter/backup/{job_id}/included")
async def dc_backup_included(job_id: str, csrf_token: str, ticket: str):
    jid = _job_id(job_id)
    tree = await PveApi(ticket, csrf_token).get(f"/cluster/backup/{seg(jid)}/included_volumes",
                                                what="Read the job's guests")
    guests: List[Dict[str, Any]] = []
    for g in (tree or {}).get("children", []) if isinstance(tree, dict) else []:
        guests.append({
            "vmid": g.get("id"), "name": g.get("name"), "type": g.get("type"),
            "volumes": [{"id": v.get("id"), "name": v.get("name"), "included": bool(v.get("included")),
                         "reason": v.get("reason")} for v in g.get("children", []) or []],
        })
    return {"guests": guests}


@router.post("/pve/datacenter/backup/{job_id}/run")
async def dc_backup_run(job_id: str, csrf_token: str, ticket: str, db: AsyncSession = Depends(get_db)):
    """Run now, like Proxmox's 'Run now': one vzdump per node that hosts a guest of the job."""
    jid = _job_id(job_id)
    api = PveApi(ticket, csrf_token)
    job = await api.get(f"/cluster/backup/{seg(jid)}", what="Read the backup job")
    tree = await api.get(f"/cluster/backup/{seg(jid)}/included_volumes", what="Read the job's guests")
    ids = {int(g["id"]) for g in (tree or {}).get("children", []) if str(g.get("id", "")).isdigit()}
    if not ids:
        raise HTTPException(409, "This job covers no guests right now.")
    res = await api.get("/cluster/resources", {"type": "vm"}, what="Read guests")
    by_node: Dict[str, List[int]] = {}
    for g in res or []:
        if g.get("vmid") in ids and g.get("node"):
            by_node.setdefault(g["node"], []).append(int(g["vmid"]))
    base = {k: job[k] for k in ("storage", "mode", "compress", "mailto", "mailnotification", "notes-template",
                                "prune-backups", "protected", "notification-mode") if job.get(k) not in (None, "")}
    tasks = []
    for node, vmids in sorted(by_node.items()):
        upid = await api.post(f"/nodes/{seg(node)}/vzdump", {**base, "vmid": ",".join(map(str, sorted(vmids)))},
                              what=f"Start the backup on {node}")
        tasks.append({"node": node, "upid": upid, "vmids": sorted(vmids)})
    await audit(db, "pve_backup_job_run", {"id": jid, "tasks": [{"node": t["node"], "vmids": t["vmids"]} for t in tasks]},
                ticket=ticket)
    return {"tasks": tasks}
