"""
PVE Management → Ceph (install state, status, monitors/managers/OSDs/pools/CephFS, config, log). Routes under
/pve/nodes/{node}/ceph* (2026-12-06). Reads: any role (Proxmox decides). Writes: admin-only (permissions_pure:
/pve/* writes), audited as pve_ceph_<action>. Validation in services/pve_ceph_pure.py.

GET    …/ceph/state                 install state (not_installed | not_initialized | no_monitor | ok | forbidden | error),
                                    installed Ceph packages, and the shaped `ceph status` when it answers
GET    …/ceph/install-options       releases this node offers (/ceph/releases, else a per-version default),
                                    repositories, and a preview of the `pveceph install` command
POST   …/ceph/init                  {network?, cluster_network?, size?, min_size?}  (writes /etc/pve/ceph.conf)
GET    …/ceph/mon | mgr | mds       daemon lists
POST   …/ceph/mon {id?, mon_address?} | …/ceph/mgr {id?} | …/ceph/mds {id?, hotstandby?}   → {upid}
DELETE …/ceph/mon/{id} | mgr/{id} | mds/{id}                                         → {upid}
GET    …/ceph/osd                   {osds, hosts, flags}; …/ceph/osd/disks = unused disks for a new OSD
POST   …/ceph/osd                   {dev, db_dev?, db_dev_size?, wal_dev?, wal_dev_size?, encrypted?, crush_device_class?}
POST   …/ceph/osd/{id}/in | out | scrub {deep?};  DELETE …/ceph/osd/{id}?cleanup=
POST   …/ceph/service/{start|stop|restart} {service}   (e.g. osd.3, mon.pve; 'ceph' = every daemon)  → {upid}
GET    …/ceph/pool                  {pools, rules};  POST …/ceph/pool;  PUT|DELETE …/ceph/pool/{name}
GET    …/ceph/fs                    {fs, mds};  POST …/ceph/fs {name?, pg_num?, add_storage?}
GET    …/ceph/config                {raw}  (ceph.conf);  GET …/ceph/log ?start&limit (no start = the last lines)
"""
import asyncio
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from Modules.database.connection import get_db
from Modules.routes.pve_tasks import get_with_total
from Modules.services import pve_ceph_pure as C
from Modules.services.pve_api import PveApi, audit, seg

router = APIRouter()


def _base(node: str) -> str:
    return f"/nodes/{seg(node)}/ceph"


def _bad(e: ValueError) -> HTTPException:
    return HTTPException(400, str(e))


def _task(result: Any) -> Dict[str, Any]:
    """A write's answer: {upid} when Proxmox started a task, else {ok: true}."""
    u = result if isinstance(result, str) and result.startswith("UPID:") else None
    return {"upid": u} if u else {"ok": True}


# ── Install state ────────────────────────────────────────────────────────────────────────────────────
@router.get("/pve/nodes/{node}/ceph/state")
async def ceph_state(node: str, csrf_token: str, ticket: str):
    api = PveApi(ticket, csrf_token)

    async def status():
        try:
            return 200, await api.get(f"{_base(node)}/status", what="Read the Ceph status"), ""
        except HTTPException as e:
            if e.status_code == 401:
                raise
            # map_error prefixes "Read the Ceph status: "; the classifier only looks for markers.
            return e.status_code, None, str(e.detail)

    (code, data, message), versions = await asyncio.gather(status(), api.try_get(f"/nodes/{seg(node)}/apt/versions"))
    packages = C.ceph_packages(versions) if versions is not None else None
    if code == 200:
        state = "ok"
    else:
        # PveApi maps a Proxmox 500 to 502 and a 403 stays 403: classify on the original meaning.
        state = C.classify_status_error(403 if code == 403 else 500, message, packages)
    return {
        "state": state,
        "message": None if state == "ok" else message.split(": ", 1)[-1].strip(),
        "packages": packages or {},
        "version": C.installed_version(packages or {}),
        "status": C.shape_status(data) if state == "ok" else None,
    }


@router.get("/pve/nodes/{node}/ceph/install-options")
async def ceph_install_options(node: str, csrf_token: str, ticket: str, release: Optional[str] = None,
                               repository: str = "no-subscription"):
    api = PveApi(ticket, csrf_token)
    rel, version = await asyncio.gather(api.try_get(f"{_base(node)}/releases"), api.try_get("/version"))
    releases = C.shape_releases(rel) if rel else []
    source = "node" if releases else "default"
    if not releases:
        releases = C.fallback_releases((version or {}).get("version") if isinstance(version, dict) else None)
    default = next((r["release"] for r in releases if r["default"]), releases[0]["release"])
    try:
        command = C.install_command(release or default, repository, releases)
    except ValueError as e:
        raise _bad(e)
    return {"releases": releases, "releases_source": source, "default_release": default,
            "repositories": list(C.REPOSITORIES), "command": command,
            "pve_version": (version or {}).get("version") if isinstance(version, dict) else None}


class InitBody(BaseModel):
    network: Optional[str] = None
    cluster_network: Optional[str] = None
    size: Optional[int] = None
    min_size: Optional[int] = None


@router.post("/pve/nodes/{node}/ceph/init")
async def ceph_init(node: str, body: InitBody, csrf_token: str, ticket: str, db: AsyncSession = Depends(get_db)):
    try:
        data = C.init_body(body.network, body.cluster_network, body.size, body.min_size)
    except ValueError as e:
        raise _bad(e)
    res = await PveApi(ticket, csrf_token).post(f"{_base(node)}/init", data, what="Initialize Ceph")
    await audit(db, "pve_ceph_init", data, ticket=ticket, node=node)
    return _task(res)


# ── Monitors, managers, metadata servers ─────────────────────────────────────────────────────────────
# One explicit route per kind (not /ceph/{kind}, which would shadow osd, pool, fs …).
_DAEMONS = {"mon": "monitor", "mgr": "manager", "mds": "metadata server"}


class DaemonBody(BaseModel):
    id: Optional[str] = None
    mon_address: Optional[str] = None
    hotstandby: bool = False


def _daemon_routes(kind: str) -> None:
    label = _DAEMONS[kind]

    async def list_daemons(node: str, csrf_token: str, ticket: str):
        data = await PveApi(ticket, csrf_token).get(f"{_base(node)}/{kind}", what=f"Read the Ceph {label}s")
        return {"items": C.shape_daemons(data)}

    async def create_daemon(node: str, body: DaemonBody, csrf_token: str, ticket: str,
                            db: AsyncSession = Depends(get_db)):
        try:
            did = C.daemon_id(body.id or node, f"{label.capitalize()} ID")
            data: Dict[str, Any] = C.mon_body(body.mon_address) if kind == "mon" else {}
        except ValueError as e:
            raise _bad(e)
        if kind == "mds" and body.hotstandby:
            data["hotstandby"] = 1
        res = await PveApi(ticket, csrf_token).post(f"{_base(node)}/{kind}/{seg(did)}", data,
                                                    what=f"Create the Ceph {label}")
        await audit(db, f"pve_ceph_{kind}_create", {"id": did, **data}, ticket=ticket, node=node)
        return _task(res)

    async def destroy_daemon(node: str, did: str, csrf_token: str, ticket: str, db: AsyncSession = Depends(get_db)):
        try:
            did = C.daemon_id(did, f"{label.capitalize()} ID")
        except ValueError as e:
            raise _bad(e)
        res = await PveApi(ticket, csrf_token).delete(f"{_base(node)}/{kind}/{seg(did)}",
                                                      what=f"Destroy the Ceph {label}")
        await audit(db, f"pve_ceph_{kind}_destroy", {"id": did}, ticket=ticket, node=node)
        return _task(res)

    path = f"/pve/nodes/{{node}}/ceph/{kind}"
    router.add_api_route(path, list_daemons, methods=["GET"], name=f"ceph_{kind}_list")
    router.add_api_route(path, create_daemon, methods=["POST"], name=f"ceph_{kind}_create")
    router.add_api_route(path + "/{did}", destroy_daemon, methods=["DELETE"], name=f"ceph_{kind}_destroy")


for _kind in _DAEMONS:
    _daemon_routes(_kind)


# ── OSDs ─────────────────────────────────────────────────────────────────────────────────────────────
@router.get("/pve/nodes/{node}/ceph/osd")
async def ceph_osds(node: str, csrf_token: str, ticket: str):
    data = await PveApi(ticket, csrf_token).get(f"{_base(node)}/osd", what="Read the Ceph OSDs")
    return C.flatten_osd_tree(data)


@router.get("/pve/nodes/{node}/ceph/osd/disks")
async def ceph_osd_disks(node: str, csrf_token: str, ticket: str):
    """Disks with nothing on them (candidates for a new OSD), and disks that may hold a DB/WAL."""
    api = PveApi(ticket, csrf_token)
    unused, journal = await asyncio.gather(
        api.get(f"/nodes/{seg(node)}/disks/list", {"type": "unused"}, what="Read the node's disks"),
        api.try_get(f"/nodes/{seg(node)}/disks/list", {"type": "journal_disks"}),
    )

    def rows(items: Any):
        return [{"devpath": d.get("devpath"), "size": d.get("size"), "model": d.get("model"), "type": d.get("type"),
                 "serial": d.get("serial"), "wwn": d.get("wwn")}
                for d in items or [] if isinstance(d, dict) and d.get("devpath")]

    return {"unused": rows(unused), "journal": rows(journal)}


class OsdBody(BaseModel):
    dev: str
    db_dev: Optional[str] = None
    db_dev_size: Optional[float] = None
    wal_dev: Optional[str] = None
    wal_dev_size: Optional[float] = None
    encrypted: bool = False
    crush_device_class: Optional[str] = None


@router.post("/pve/nodes/{node}/ceph/osd")
async def ceph_osd_create(node: str, body: OsdBody, csrf_token: str, ticket: str, db: AsyncSession = Depends(get_db)):
    try:
        data = C.osd_body(body.dev, body.db_dev, body.db_dev_size, body.wal_dev, body.wal_dev_size,
                          body.encrypted, body.crush_device_class)
    except ValueError as e:
        raise _bad(e)
    res = await PveApi(ticket, csrf_token).post(f"{_base(node)}/osd", data, what="Create the OSD")
    await audit(db, "pve_ceph_osd_create", data, ticket=ticket, node=node)
    return _task(res)


class ScrubBody(BaseModel):
    deep: bool = False


@router.post("/pve/nodes/{node}/ceph/osd/{osdid}/{action}")
async def ceph_osd_action(node: str, osdid: str, action: str, csrf_token: str, ticket: str,
                          body: Optional[ScrubBody] = None, db: AsyncSession = Depends(get_db)):
    if action not in ("in", "out", "scrub"):
        raise HTTPException(404, "Not found")
    try:
        oid = C.osd_id(osdid)
    except ValueError as e:
        raise _bad(e)
    data = {"deep": 1} if (action == "scrub" and body and body.deep) else {}
    res = await PveApi(ticket, csrf_token).post(f"{_base(node)}/osd/{oid}/{action}", data,
                                                what=f"Mark OSD {oid} {action}" if action != "scrub" else f"Scrub OSD {oid}")
    await audit(db, f"pve_ceph_osd_{action}", {"osd": oid, **data}, ticket=ticket, node=node)
    return _task(res)


@router.delete("/pve/nodes/{node}/ceph/osd/{osdid}")
async def ceph_osd_destroy(node: str, osdid: str, csrf_token: str, ticket: str, cleanup: bool = False,
                           db: AsyncSession = Depends(get_db)):
    try:
        oid = C.osd_id(osdid)
    except ValueError as e:
        raise _bad(e)
    params = {"cleanup": 1} if cleanup else None
    res = await PveApi(ticket, csrf_token).delete(f"{_base(node)}/osd/{oid}", params, what=f"Destroy OSD {oid}")
    await audit(db, "pve_ceph_osd_destroy", {"osd": oid, "cleanup": bool(cleanup)}, ticket=ticket, node=node)
    return _task(res)


# ── Services (start / stop / restart a daemon) ───────────────────────────────────────────────────────
class ServiceBody(BaseModel):
    service: str


@router.post("/pve/nodes/{node}/ceph/service/{action}")
async def ceph_service(node: str, action: str, body: ServiceBody, csrf_token: str, ticket: str,
                       db: AsyncSession = Depends(get_db)):
    if action not in C.SERVICE_ACTIONS:
        raise HTTPException(404, "Not found")
    try:
        service = C.service_name(body.service)
    except ValueError as e:
        raise _bad(e)
    res = await PveApi(ticket, csrf_token).post(f"{_base(node)}/{action}", {"service": service},
                                                what=f"{action.capitalize()} {service}")
    await audit(db, f"pve_ceph_service_{action}", {"service": service}, ticket=ticket, node=node)
    return _task(res)


# ── Pools ────────────────────────────────────────────────────────────────────────────────────────────
@router.get("/pve/nodes/{node}/ceph/pool")
async def ceph_pools(node: str, csrf_token: str, ticket: str):
    api = PveApi(ticket, csrf_token)
    pools, rules = await asyncio.gather(api.get(f"{_base(node)}/pool", what="Read the Ceph pools"),
                                        api.try_get(f"{_base(node)}/rules"))
    return {"pools": C.shape_pools(pools), "rules": C.shape_rules(rules)}


class PoolBody(BaseModel):
    name: Optional[str] = None
    size: Optional[int] = None
    min_size: Optional[int] = None
    pg_num: Optional[int] = None
    pg_num_min: Optional[int] = None
    pg_autoscale_mode: Optional[str] = None
    application: Optional[str] = None
    crush_rule: Optional[str] = None
    target_size: Optional[str] = None
    target_size_ratio: Optional[float] = None
    add_storages: bool = False


@router.post("/pve/nodes/{node}/ceph/pool")
async def ceph_pool_create(node: str, body: PoolBody, csrf_token: str, ticket: str, db: AsyncSession = Depends(get_db)):
    try:
        data = C.pool_body(body.model_dump(), create=True)
    except ValueError as e:
        raise _bad(e)
    res = await PveApi(ticket, csrf_token).post(f"{_base(node)}/pool", data, what="Create the pool")
    await audit(db, "pve_ceph_pool_create", data, ticket=ticket, node=node)
    return _task(res)


@router.put("/pve/nodes/{node}/ceph/pool/{name}")
async def ceph_pool_edit(node: str, name: str, body: PoolBody, csrf_token: str, ticket: str,
                         db: AsyncSession = Depends(get_db)):
    try:
        pname = C.pool_name(name)
        data = C.pool_body({**body.model_dump(), "add_storages": False}, create=False)
    except ValueError as e:
        raise _bad(e)
    res = await PveApi(ticket, csrf_token).put(f"{_base(node)}/pool/{seg(pname)}", data, what=f"Edit pool {pname}")
    await audit(db, "pve_ceph_pool_edit", {"pool": pname, **data}, ticket=ticket, node=node)
    return _task(res)


@router.delete("/pve/nodes/{node}/ceph/pool/{name}")
async def ceph_pool_destroy(node: str, name: str, csrf_token: str, ticket: str, remove_storages: bool = False,
                            force: bool = False, db: AsyncSession = Depends(get_db)):
    try:
        pname = C.pool_name(name)
    except ValueError as e:
        raise _bad(e)
    params = {"remove_storages": 1 if remove_storages else None, "force": 1 if force else None}
    res = await PveApi(ticket, csrf_token).delete(f"{_base(node)}/pool/{seg(pname)}", params,
                                                  what=f"Destroy pool {pname}")
    await audit(db, "pve_ceph_pool_destroy", {"pool": pname, "remove_storages": remove_storages, "force": force},
                ticket=ticket, node=node)
    return _task(res)


# ── CephFS ───────────────────────────────────────────────────────────────────────────────────────────
@router.get("/pve/nodes/{node}/ceph/fs")
async def ceph_fs(node: str, csrf_token: str, ticket: str):
    api = PveApi(ticket, csrf_token)
    fs, mds = await asyncio.gather(api.get(f"{_base(node)}/fs", what="Read CephFS"), api.try_get(f"{_base(node)}/mds"))
    return {"fs": C.shape_fs(fs), "mds": C.shape_daemons(mds)}


class FsBody(BaseModel):
    name: Optional[str] = None
    pg_num: Optional[int] = None
    add_storage: bool = False


@router.post("/pve/nodes/{node}/ceph/fs")
async def ceph_fs_create(node: str, body: FsBody, csrf_token: str, ticket: str, db: AsyncSession = Depends(get_db)):
    try:
        data = C.fs_body(body.name, body.pg_num, body.add_storage)
    except ValueError as e:
        raise _bad(e)
    name = data.pop("name")
    res = await PveApi(ticket, csrf_token).post(f"{_base(node)}/fs/{seg(name)}", data, what="Create CephFS")
    await audit(db, "pve_ceph_fs_create", {"name": name, **data}, ticket=ticket, node=node)
    return _task(res)


# ── Config and log ───────────────────────────────────────────────────────────────────────────────────
@router.get("/pve/nodes/{node}/ceph/config")
async def ceph_config(node: str, csrf_token: str, ticket: str):
    raw = await PveApi(ticket, csrf_token).get(f"{_base(node)}/cfg/raw", what="Read ceph.conf")
    return {"raw": raw if isinstance(raw, str) else ""}


@router.get("/pve/nodes/{node}/ceph/log")
async def ceph_log(node: str, csrf_token: str, ticket: str, start: Optional[int] = None, limit: int = 300):
    if not 1 <= limit <= 5000:
        raise HTTPException(400, "limit must be between 1 and 5000")
    if start is not None and start < 0:
        raise HTTPException(400, "start must be 0 or more")
    api = PveApi(ticket, csrf_token)
    path = f"{_base(node)}/log"
    total = None
    first = start
    if start is None:  # the newest lines: learn the length first (when Proxmox sends a total)
        _, total = await get_with_total(api, path, {"start": 0, "limit": 1}, what="Read the Ceph log")
        first = max(0, total - limit) if total is not None else 0
    data, total2 = await get_with_total(api, path, {"start": first, "limit": limit}, what="Read the Ceph log")
    return {"lines": C.log_lines(data), "start": first, "total": total2 if total2 is not None else total}
