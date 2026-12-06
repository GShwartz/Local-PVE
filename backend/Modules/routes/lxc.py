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

Create LXC can also deploy a Dockerfile (body `docker`, services/lxc_docker_pure.py + lxc_docker_runner.py):
GET /lxc/{node}/{vmid}/docker?since= reads that deploy and its log (who started it, or an admin).

The writes are mapped in permissions_pure (PermissionGate enforces them); Proxmox applies the caller's own ACLs.
Audit: lxc_template_download, lxc_create (no password, no keys), ct_<action>, ct_delete, ct_snapshot_*.
Order matters: the fixed paths (templates, storages, catalog...) are declared before /lxc/{node}/{vmid}/...,
and vmid is an int path converter, so "catalog" never reaches a container route.
"""
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from Modules.database.connection import get_db
from Modules.models import LxcCreateRequest, LxcSnapshotCreate, LxcTemplateDownload
from Modules.services.db_service import log_action
from Modules.services import lxc_docker_pure as D
from Modules.services import lxc_docker_runner as R
from Modules.services import pve_lookup
from Modules.services.lxc_create_payload import LxcPayloadError, build_lxc_payload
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


def _docker_plan(req: LxcCreateRequest) -> Dict[str, Any]:
    """Checks for "Deploy a Dockerfile" before anything is created; the request as it goes to Proxmox (nesting,
    keyctl when unprivileged, start, plus the one-time key next to the user's keys) and the deploy's parts."""
    try:
        build_lxc_payload(req, 0)  # the user's own password/keys must already sign in without ours
    except LxcPayloadError as e:
        raise HTTPException(status_code=400, detail=str(e))
    family, why = D.template_family(req.template)
    if family is None:
        raise HTTPException(status_code=400, detail=why)
    try:
        spec = D.validate_spec(req.docker or {}, req.hostname)
    except D.DockerSpecError as e:
        raise HTTPException(status_code=400, detail=f"Docker: {e.message}")
    if not R.available():
        raise HTTPException(status_code=503, detail="The backend can't deploy Dockerfiles: asyncssh is missing "
                                                    "(pip install -r requirements.txt, then restart it).")
    if R.running_count() >= R.MAX_RUNNING:
        raise HTTPException(status_code=429, detail="Too many Dockerfile deploys are running; try again in a few minutes.")
    key, public, comment = R.new_key()
    keys = "\n".join(k for k in ((req.ssh_keys or "").strip(), public) if k)
    to_create = req.model_copy(update={**D.create_overrides(req.unprivileged), "ssh_keys": keys, "docker": None})
    return {"req": to_create, "spec": spec, "family": family, "key": key, "comment": comment}


async def _audit_deploy(deploy: "R.Deploy") -> None:
    """The deploy's outcome, in its own DB session (the request that started it is long gone)."""
    from Modules.database.connection import AsyncSessionLocal
    async with AsyncSessionLocal() as s:
        await log_action(s, action="lxc_docker_deploy", node=deploy.node, vmid=deploy.vmid, username=deploy.requested_by,
                         details={**deploy.summary, "hostname": deploy.hostname, "ip": deploy.ip,
                                  "step": deploy.step},
                         status="success" if deploy.status == "ok" else "failure",
                         error_message=(deploy.error or "")[:500] or None)
        await s.commit()


@router.post("/lxc/{node}")
async def create_container(node: str, req: LxcCreateRequest, csrf_token: str, ticket: str,
                           svc: LxcService = Depends(get_lxc_service), db: AsyncSession = Depends(get_db)):
    plan = _docker_plan(req) if req.docker is not None else None
    result = await run_in_threadpool(svc.create, node, plan["req"] if plan else req, csrf_token, ticket)
    details = dict(result["summary"])
    out: Dict[str, Any] = {"upid": result["upid"], "vmid": result["vmid"]}
    if plan:
        try:
            caller = await pve_lookup.resolve_caller(ticket)
        except Exception:
            caller = {}
        deploy = R.start(node, result["vmid"], req.hostname, plan["spec"], plan["family"], plan["key"], plan["comment"],
                         result["upid"], caller.get("username"),
                         probe=R.ProxmoxProbe(svc.base, node, ticket, csrf_token, transport=svc.transport),
                         on_end=_audit_deploy)
        details["docker"] = D.summary(plan["spec"])
        out["deploy_id"] = deploy.id
    await _audit(db, "lxc_create", node, result["vmid"], details)
    return out


@router.get("/lxc/{node}/{vmid:int}/docker")
async def container_docker_deploy(node: str, vmid: int, ticket: str, since: int = 0):
    """The container's Dockerfile deploy and its log after ?since=<seq> (who started it, or an admin)."""
    deploy = R.for_container(node, vmid)
    if deploy is None:
        raise HTTPException(status_code=404, detail="No Dockerfile deploy for this container "
                                                    "(the backend keeps them 6 hours, and not across restarts).")
    caller = await pve_lookup.resolve_caller(ticket)
    if caller.get("role") != "admin" and (caller.get("username") or "").lower() != (deploy.requested_by or "").lower():
        raise HTTPException(status_code=403, detail="Only the person who created the container, or an admin, "
                                                    "can read its deploy log.")
    return deploy.public(max(0, since))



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
