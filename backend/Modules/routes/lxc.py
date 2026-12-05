"""
Create LXC Container (the sidebar's "Create LXC Container" dialog).

GET  /lxc/{node}/templates          container templates on the node's storages (+ the storages that take them)
GET  /lxc/{node}/storages           storages for the root disk
GET  /lxc/{node}/catalog            the Proxmox template catalog (pveam), container templates only
POST /lxc/{node}/catalog/download   download one catalog template into a storage → task UPID   (ct.create)
POST /lxc/{node}                    create one container → {upid, vmid}                          (ct.create)

The dashboard's Containers table (reads are open to every role; Proxmox shows each user what their ACLs allow):
GET    /lxc/{node}                                   every container, one row each
GET    /lxc/{node}/{vmid}/status                     {status, lock, uptime, name}
GET    /lxc/{node}/{vmid}/config                     settings summary (lxc_pure.config_summary)
POST   /lxc/{node}/{vmid}/{start|shutdown|stop|reboot} → {upid}                                    (ct.power)
DELETE /lxc/{node}/{vmid}                            stopped containers only → {upid}             (ct.delete)
GET    /lxc/{node}/{vmid}/snapshots
POST   /lxc/{node}/{vmid}/snapshot                   {name, description} → {upid}                 (ct.snapshots)
POST   /lxc/{node}/{vmid}/snapshot/{name}/revert     → {upid}                                     (ct.snapshots)
DELETE /lxc/{node}/{vmid}/snapshot/{name}            → {upid}                                     (ct.snapshots)
POST   /lxc/{node}/{vmid}/vncproxy                   {port, ticket} for WS /ws/lxc-console/...    (ct.console)

The writes are mapped in permissions_pure (PermissionGate enforces them); Proxmox applies the caller's own ACLs.
Audit: lxc_template_download, lxc_create (no password, no keys), ct_<action>, ct_delete, ct_snapshot_*.
Order matters: the fixed paths (templates, storages, catalog...) are declared before /lxc/{node}/{vmid}/...,
and vmid is an int path converter, so "catalog" never reaches a container route.
"""
from typing import Optional

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from Modules.database.connection import get_db
from Modules.models import LxcCreateRequest, LxcSnapshotCreate, LxcTemplateDownload
from Modules.services.db_service import log_action
from Modules.services.lxc_service import LxcService

router = APIRouter()


def get_lxc_service() -> LxcService:
    from main import log_file
    return LxcService(log_file=log_file)


async def _audit(db: AsyncSession, action: str, node: str, vmid: Optional[int], details: dict) -> None:
    try:
        await log_action(db, action=action, node=node, vmid=vmid, details=details)
    except Exception as e:  # audit logging never fails a request
        from main import logger
        logger.warning(f"Audit log failed for {action}: {e}")


@router.get("/lxc/{node}/templates")
async def list_templates(node: str, csrf_token: str, ticket: str, svc: LxcService = Depends(get_lxc_service)):
    return await run_in_threadpool(svc.templates, node, csrf_token, ticket)


@router.get("/lxc/{node}/storages")
async def list_storages(node: str, csrf_token: str, ticket: str, svc: LxcService = Depends(get_lxc_service)):
    return await run_in_threadpool(svc.storages, node, csrf_token, ticket)


@router.get("/lxc/{node}/catalog")
async def list_catalog(node: str, csrf_token: str, ticket: str, svc: LxcService = Depends(get_lxc_service)):
    return await run_in_threadpool(svc.catalog, node, csrf_token, ticket)


@router.post("/lxc/{node}/catalog/download")
async def download_template(node: str, req: LxcTemplateDownload, csrf_token: str, ticket: str,
                            svc: LxcService = Depends(get_lxc_service), db: AsyncSession = Depends(get_db)):
    upid = await run_in_threadpool(svc.download, node, req, csrf_token, ticket)
    await _audit(db, "lxc_template_download", node, None, {"storage": req.storage, "template": req.template})
    return {"upid": upid}


@router.post("/lxc/{node}")
async def create_container(node: str, req: LxcCreateRequest, csrf_token: str, ticket: str,
                           svc: LxcService = Depends(get_lxc_service), db: AsyncSession = Depends(get_db)):
    result = await run_in_threadpool(svc.create, node, req, csrf_token, ticket)
    await _audit(db, "lxc_create", node, result["vmid"], result["summary"])
    return {"upid": result["upid"], "vmid": result["vmid"]}



# ── Dashboard: Containers table ──
@router.get("/lxc/{node}")
async def list_containers(node: str, csrf_token: str, ticket: str, svc: LxcService = Depends(get_lxc_service)):
    return await svc.list_containers(node, csrf_token, ticket)


@router.get("/lxc/{node}/{vmid:int}/status")
async def container_status(node: str, vmid: int, csrf_token: str, ticket: str,
                           svc: LxcService = Depends(get_lxc_service)):
    return await run_in_threadpool(svc.status, node, vmid, csrf_token, ticket)


@router.get("/lxc/{node}/{vmid:int}/config")
async def container_config(node: str, vmid: int, csrf_token: str, ticket: str,
                           svc: LxcService = Depends(get_lxc_service)):
    return await run_in_threadpool(svc.details, node, vmid, csrf_token, ticket)


@router.get("/lxc/{node}/{vmid:int}/snapshots")
async def container_snapshots(node: str, vmid: int, csrf_token: str, ticket: str,
                              svc: LxcService = Depends(get_lxc_service)):
    return await run_in_threadpool(svc.snapshots, node, vmid, csrf_token, ticket)


@router.post("/lxc/{node}/{vmid:int}/snapshot")
async def container_snapshot_create(node: str, vmid: int, req: LxcSnapshotCreate, csrf_token: str, ticket: str,
                                    svc: LxcService = Depends(get_lxc_service), db: AsyncSession = Depends(get_db)):
    upid = await run_in_threadpool(svc.snapshot_create, node, vmid, req.name, req.description, csrf_token, ticket)
    await _audit(db, "ct_snapshot_create", node, vmid, {"snapshot": req.name.strip()})
    return {"upid": upid}


@router.post("/lxc/{node}/{vmid:int}/snapshot/{name}/revert")
async def container_snapshot_revert(node: str, vmid: int, name: str, csrf_token: str, ticket: str,
                                    svc: LxcService = Depends(get_lxc_service), db: AsyncSession = Depends(get_db)):
    upid = await run_in_threadpool(svc.snapshot_rollback, node, vmid, name, csrf_token, ticket)
    await _audit(db, "ct_snapshot_revert", node, vmid, {"snapshot": name})
    return {"upid": upid}


@router.delete("/lxc/{node}/{vmid:int}/snapshot/{name}")
async def container_snapshot_delete(node: str, vmid: int, name: str, csrf_token: str, ticket: str,
                                    svc: LxcService = Depends(get_lxc_service), db: AsyncSession = Depends(get_db)):
    upid = await run_in_threadpool(svc.snapshot_delete, node, vmid, name, csrf_token, ticket)
    await _audit(db, "ct_snapshot_delete", node, vmid, {"snapshot": name})
    return {"upid": upid}


@router.post("/lxc/{node}/{vmid:int}/vncproxy")
async def container_vncproxy(node: str, vmid: int, csrf_token: str, ticket: str,
                             svc: LxcService = Depends(get_lxc_service)):
    """The console page (kind=lxc) connects to WS /ws/lxc-console/{node}/{vmid} with this port and ticket."""
    return await run_in_threadpool(svc.vncproxy, node, vmid, csrf_token, ticket)


@router.post("/lxc/{node}/{vmid:int}/{action}")
async def container_power(node: str, vmid: int, action: str, csrf_token: str, ticket: str,
                          svc: LxcService = Depends(get_lxc_service), db: AsyncSession = Depends(get_db)):
    upid = await run_in_threadpool(svc.power, node, vmid, action, csrf_token, ticket)
    await _audit(db, f"ct_{action}", node, vmid, {})
    return {"upid": upid}


@router.delete("/lxc/{node}/{vmid:int}")
async def container_delete(node: str, vmid: int, csrf_token: str, ticket: str,
                           svc: LxcService = Depends(get_lxc_service), db: AsyncSession = Depends(get_db)):
    upid = await run_in_threadpool(svc.delete, node, vmid, csrf_token, ticket)
    await _audit(db, "ct_delete", node, vmid, {})
    return {"upid": upid}
