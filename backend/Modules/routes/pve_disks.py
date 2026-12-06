"""
PVE Management → Disks (list, SMART, initialize/wipe, LVM, LVM-thin, directory, ZFS). Routes under /pve/nodes/{node}/disks*.

Uses services/pve_api.PveApi with the caller's ticket (async). Writes are admin-only (permissions_pure: /pve/*)
and audited with pve_api.audit ('pve_disks_<action>').

Every write is DESTRUCTIVE, so before it reaches Proxmox the route re-reads the disk list and refuses
(services/pve_disks_pure.py):
- create LVM / thin pool / directory / ZFS and initialize with GPT: only on whole disks the list reports as
  unused (no usage, no partitions, not mounted, no Ceph OSD) → 409 otherwise, 404 for an unknown device;
- wipe: nothing on the device may be mounted, held (LVM/ZFS/device mapper), a Ceph OSD, swap, or a boot
  partition; the Proxmox system disk is never wiped → 409;
- wipe and initialize need `confirm` = the device path; removing a VG / thin pool / directory / pool needs
  `confirm` = its name → 400 otherwise. The system VG ('pve' or one on the boot disk), its thin pools and
  'rpool' are never removed (409).
Creates and removes return the task's UPID: {upid}.

GET    /pve/nodes/{node}/disks                         disks + partitions, free list, summary
GET    /pve/nodes/{node}/disks/smart?disk=             S.M.A.R.T. (health, text or attributes)
POST   /pve/nodes/{node}/disks/initgpt                 {disk, confirm, uuid?}
PUT    /pve/nodes/{node}/disks/wipedisk                {disk, confirm}
GET    /pve/nodes/{node}/disks/lvm                     volume groups (+ PVs, system flag)
POST   /pve/nodes/{node}/disks/lvm                     {device, name, add_storage}
DELETE /pve/nodes/{node}/disks/lvm/{name}              ?confirm=&cleanup_config=&cleanup_disks=
GET    /pve/nodes/{node}/disks/lvmthin                 thin pools
POST   /pve/nodes/{node}/disks/lvmthin                 {device, name, add_storage}
DELETE /pve/nodes/{node}/disks/lvmthin/{name}          ?volume_group=&confirm=&cleanup_config=&cleanup_disks=
GET    /pve/nodes/{node}/disks/directory               directory mounts
POST   /pve/nodes/{node}/disks/directory               {device, name, filesystem, add_storage}
DELETE /pve/nodes/{node}/disks/directory/{name}        ?confirm=&cleanup_config=&cleanup_disks=
GET    /pve/nodes/{node}/disks/zfs                     pools
GET    /pve/nodes/{node}/disks/zfs/{name}              pool detail (state, vdev tree)
POST   /pve/nodes/{node}/disks/zfs                     {name, raidlevel, devices[], ashift, compression, add_storage, draid_data?, draid_spares?}
DELETE /pve/nodes/{node}/disks/zfs/{name}              ?confirm=&cleanup_config=&cleanup_disks=
"""
import asyncio
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from Modules.database.connection import get_db
from Modules.services import pve_disks_pure as P
from Modules.services.pve_api import PveApi, audit, seg

router = APIRouter()


# ── Bodies ───────────────────────────────────────────────────────────────────
class DiskConfirm(BaseModel):
    disk: str = ""
    confirm: str = ""
    uuid: Optional[str] = None


class CreateOnDevice(BaseModel):
    device: str = ""
    name: str = ""
    add_storage: bool = True
    filesystem: Optional[str] = None  # directory only


class CreateZfs(BaseModel):
    name: str = ""
    raidlevel: str = ""
    devices: List[str] = []
    ashift: Optional[int] = 12
    compression: Optional[str] = "on"
    add_storage: bool = True
    draid_data: Optional[int] = None
    draid_spares: Optional[int] = None


# ── Helpers ──────────────────────────────────────────────────────────────────
def _node(node: str) -> str:
    if not P.valid_node(node):
        raise HTTPException(400, "That isn't a valid node name.")
    return node


def _raise(e: P.DiskError) -> None:
    raise HTTPException(e.status, e.message)


def _base(node: str) -> str:
    return f"/nodes/{seg(node)}/disks"


async def _list(api: PveApi, node: str, smart: bool = True) -> Dict[str, Any]:
    params: Dict[str, Any] = {"include-partitions": 1}
    if not smart:
        params["skipsmart"] = 1
    raw = await api.get(f"{_base(node)}/list", params, what="Read the disk list")
    return P.shape_list(raw)


async def _layout(api: PveApi, node: str, need_storages: bool = False):
    """Everything a create/remove check needs, read fresh (disks without SMART, VGs, thin pools, dirs, pools)."""
    b = _base(node)
    shaped, lvm, thin, dirs, zfs = await asyncio.gather(
        _list(api, node, smart=False),
        api.get(f"{b}/lvm", what="Read the volume groups"),
        api.get(f"{b}/lvmthin", what="Read the thin pools"),
        api.get(f"{b}/directory", what="Read the directory storages"),
        api.get(f"{b}/zfs", what="Read the ZFS pools"),
    )
    vgs = P.shape_lvm(lvm, shaped)
    storages: List[str] = []
    if need_storages:
        st = await api.try_get("/storage")
        storages = [s.get("storage") for s in st or [] if isinstance(s, dict) and s.get("storage")]
    return shaped, vgs, P.shape_thin(thin, vgs), P.shape_dirs(dirs), P.shape_zfs(zfs), storages


def _upid(data: Any) -> Dict[str, Any]:
    return {"upid": data if isinstance(data, str) else None}


# ── Reads ────────────────────────────────────────────────────────────────────
@router.get("/pve/nodes/{node}/disks")
async def list_disks(node: str, csrf_token: str, ticket: str):
    api = PveApi(ticket, csrf_token)
    return await _list(api, _node(node))


@router.get("/pve/nodes/{node}/disks/smart")
async def disk_smart(node: str, disk: str, csrf_token: str, ticket: str):
    try:
        dev = P.check_device(disk, "disk")
    except P.DiskError as e:
        _raise(e)
    api = PveApi(ticket, csrf_token, timeout=60)
    d = await api.get(f"{_base(_node(node))}/smart", {"disk": dev}, what=f"Read S.M.A.R.T. for {dev}") or {}
    attrs = d.get("attributes") if isinstance(d.get("attributes"), list) else []
    return {"disk": dev, "health": d.get("health") or "UNKNOWN", "type": d.get("type") or ("ata" if attrs else "text"),
            "text": d.get("text") or "", "attributes": attrs}


@router.get("/pve/nodes/{node}/disks/lvm")
async def list_lvm(node: str, csrf_token: str, ticket: str):
    api = PveApi(ticket, csrf_token)
    b = _base(_node(node))
    lvm, shaped = await asyncio.gather(api.get(f"{b}/lvm", what="Read the volume groups"), _list(api, node, smart=False))
    return P.shape_lvm(lvm, shaped)


@router.get("/pve/nodes/{node}/disks/lvmthin")
async def list_thin(node: str, csrf_token: str, ticket: str):
    api = PveApi(ticket, csrf_token)
    b = _base(_node(node))
    thin, lvm, shaped = await asyncio.gather(api.get(f"{b}/lvmthin", what="Read the thin pools"),
                                             api.try_get(f"{b}/lvm"), _list(api, node, smart=False))
    return P.shape_thin(thin, P.shape_lvm(lvm, shaped))


@router.get("/pve/nodes/{node}/disks/directory")
async def list_dirs(node: str, csrf_token: str, ticket: str):
    api = PveApi(ticket, csrf_token)
    return P.shape_dirs(await api.get(f"{_base(_node(node))}/directory", what="Read the directory storages"))


@router.get("/pve/nodes/{node}/disks/zfs")
async def list_zfs(node: str, csrf_token: str, ticket: str):
    api = PveApi(ticket, csrf_token)
    return P.shape_zfs(await api.get(f"{_base(_node(node))}/zfs", what="Read the ZFS pools"))


@router.get("/pve/nodes/{node}/disks/zfs/{name}")
async def zfs_detail(node: str, name: str, csrf_token: str, ticket: str):
    try:
        n = P.check_name(name)
    except P.DiskError as e:
        _raise(e)
    api = PveApi(ticket, csrf_token)
    return P.shape_zfs_detail(await api.get(f"{_base(_node(node))}/zfs/{seg(n)}", what=f"Read ZFS pool {n}"))


# ── Initialize / wipe ────────────────────────────────────────────────────────
@router.post("/pve/nodes/{node}/disks/initgpt")
async def init_gpt(node: str, body: DiskConfirm, csrf_token: str, ticket: str, db: AsyncSession = Depends(get_db)):
    _node(node)
    try:
        dev = P.check_device(body.disk, "disk")
        P.check_confirm(body.confirm, dev)
        uuid = (body.uuid or "").strip() or None
        if uuid and not P.UUID_RE.match(uuid):
            raise P.DiskError(400, "The GPT UUID may only hold hex digits and '-' (at most 36).", "uuid")
    except P.DiskError as e:
        _raise(e)
    api = PveApi(ticket, csrf_token)
    shaped = await _list(api, node, smart=False)
    try:
        P.require_initgpt(shaped, dev)
    except P.DiskError as e:
        _raise(e)
    data = await api.post(f"{_base(node)}/initgpt", {"disk": dev, "uuid": uuid}, what=f"Initialize {dev} with GPT")
    await audit(db, "pve_disks_initgpt", {"disk": dev, "upid": data}, ticket=ticket, node=node)
    return _upid(data)


@router.put("/pve/nodes/{node}/disks/wipedisk")
async def wipe_disk(node: str, body: DiskConfirm, csrf_token: str, ticket: str, db: AsyncSession = Depends(get_db)):
    _node(node)
    try:
        dev = P.check_device(body.disk, "disk")
        P.check_confirm(body.confirm, dev)
    except P.DiskError as e:
        _raise(e)
    api = PveApi(ticket, csrf_token)
    shaped = await _list(api, node, smart=False)
    try:
        entry = P.require_wipeable(shaped, dev)
    except P.DiskError as e:
        _raise(e)
    data = await api.put(f"{_base(node)}/wipedisk", {"disk": dev}, what=f"Wipe {dev}")
    await audit(db, "pve_disks_wipe", {"disk": dev, "kind": entry.get("kind"), "upid": data}, ticket=ticket, node=node)
    return _upid(data)


# ── Create ───────────────────────────────────────────────────────────────────
async def _create_on_device(kind: str, node: str, body: CreateOnDevice, api: PveApi, db, ticket: str):
    try:
        dev = P.check_device(body.device)
        name = P.check_name(body.name)
        fs = P.check_filesystem(body.filesystem) if kind == "directory" else None
    except P.DiskError as e:
        _raise(e)
    shaped, vgs, thins, dirs, pools, storages = await _layout(api, node, need_storages=body.add_storage)
    try:
        P.require_free(shaped, [dev])
    except P.DiskError as e:
        _raise(e)
    taken = P.names_taken(kind, name, vgs, thins, dirs, pools, storages, body.add_storage)
    if taken:
        raise HTTPException(409, taken)
    form: Dict[str, Any] = {"device": dev, "name": name, "add_storage": bool(body.add_storage)}
    if fs:
        form["filesystem"] = fs
    label = {"lvm": "volume group", "lvmthin": "thin pool", "directory": "directory"}[kind]
    data = await api.post(f"{_base(node)}/{kind}", form, what=f"Create {label} {name} on {dev}")
    await audit(db, f"pve_disks_{kind}_create",
                {"device": dev, "name": name, "add_storage": bool(body.add_storage), "filesystem": fs, "upid": data},
                ticket=ticket, node=node)
    return _upid(data)


@router.post("/pve/nodes/{node}/disks/lvm")
async def create_lvm(node: str, body: CreateOnDevice, csrf_token: str, ticket: str, db: AsyncSession = Depends(get_db)):
    return await _create_on_device("lvm", _node(node), body, PveApi(ticket, csrf_token), db, ticket)


@router.post("/pve/nodes/{node}/disks/lvmthin")
async def create_thin(node: str, body: CreateOnDevice, csrf_token: str, ticket: str, db: AsyncSession = Depends(get_db)):
    return await _create_on_device("lvmthin", _node(node), body, PveApi(ticket, csrf_token), db, ticket)


@router.post("/pve/nodes/{node}/disks/directory")
async def create_dir(node: str, body: CreateOnDevice, csrf_token: str, ticket: str, db: AsyncSession = Depends(get_db)):
    return await _create_on_device("directory", _node(node), body, PveApi(ticket, csrf_token), db, ticket)


@router.post("/pve/nodes/{node}/disks/zfs")
async def create_zfs(node: str, body: CreateZfs, csrf_token: str, ticket: str, db: AsyncSession = Depends(get_db)):
    _node(node)
    try:
        form = P.check_zfs(body.model_dump() if hasattr(body, "model_dump") else body.dict())
    except P.DiskError as e:
        _raise(e)
    api = PveApi(ticket, csrf_token)
    shaped, vgs, thins, dirs, pools, storages = await _layout(api, node, need_storages=body.add_storage)
    devices = form["devices"].split(",")
    try:
        P.require_free(shaped, devices, "devices")
    except P.DiskError as e:
        _raise(e)
    taken = P.names_taken("zfs", form["name"], vgs, thins, dirs, pools, storages, body.add_storage)
    if taken:
        raise HTTPException(409, taken)
    data = await api.post(f"{_base(node)}/zfs", form, what=f"Create ZFS pool {form['name']}")
    await audit(db, "pve_disks_zfs_create", {**form, "upid": data}, ticket=ticket, node=node)
    return _upid(data)


# ── Remove ───────────────────────────────────────────────────────────────────
async def _remove(kind: str, node: str, name: str, confirm: str, cleanup_config: bool, cleanup_disks: bool,
                  api: PveApi, db, ticket: str, vg: Optional[str] = None):
    try:
        n = P.check_name(name)
        if kind == "lvmthin":
            vg = P.check_name(vg, "volume_group")
            P.check_confirm(confirm, n, "thin pool's name")
        else:
            P.check_confirm(confirm, n, "name")
    except P.DiskError as e:
        _raise(e)
    shaped, vgs, thins, dirs, pools, _ = await _layout(api, node)
    status, msg = P.delete_refusal(kind, n, vgs, thins, dirs, pools, vg)
    if msg:
        raise HTTPException(status, msg)
    params: Dict[str, Any] = {"cleanup-config": bool(cleanup_config), "cleanup-disks": bool(cleanup_disks)}
    if kind == "lvmthin":
        params["volume-group"] = vg
    label = {"lvm": "volume group", "lvmthin": "thin pool", "directory": "directory", "zfs": "ZFS pool"}[kind]
    data = await api.delete(f"{_base(node)}/{kind}/{seg(n)}", params, what=f"Remove {label} {n}")
    await audit(db, f"pve_disks_{kind}_delete",
                {"name": n, "volume_group": vg, "cleanup_config": bool(cleanup_config),
                 "cleanup_disks": bool(cleanup_disks), "upid": data}, ticket=ticket, node=node)
    return _upid(data)


@router.delete("/pve/nodes/{node}/disks/lvm/{name}")
async def delete_lvm(node: str, name: str, csrf_token: str, ticket: str, confirm: str = "",
                     cleanup_config: bool = False, cleanup_disks: bool = False, db: AsyncSession = Depends(get_db)):
    return await _remove("lvm", _node(node), name, confirm, cleanup_config, cleanup_disks,
                         PveApi(ticket, csrf_token), db, ticket)


@router.delete("/pve/nodes/{node}/disks/lvmthin/{name}")
async def delete_thin(node: str, name: str, csrf_token: str, ticket: str, volume_group: str = "", confirm: str = "",
                      cleanup_config: bool = False, cleanup_disks: bool = False, db: AsyncSession = Depends(get_db)):
    return await _remove("lvmthin", _node(node), name, confirm, cleanup_config, cleanup_disks,
                         PveApi(ticket, csrf_token), db, ticket, vg=volume_group)


@router.delete("/pve/nodes/{node}/disks/directory/{name}")
async def delete_dir(node: str, name: str, csrf_token: str, ticket: str, confirm: str = "",
                     cleanup_config: bool = False, cleanup_disks: bool = False, db: AsyncSession = Depends(get_db)):
    return await _remove("directory", _node(node), name, confirm, cleanup_config, cleanup_disks,
                         PveApi(ticket, csrf_token), db, ticket)


@router.delete("/pve/nodes/{node}/disks/zfs/{name}")
async def delete_zfs(node: str, name: str, csrf_token: str, ticket: str, confirm: str = "",
                     cleanup_config: bool = False, cleanup_disks: bool = False, db: AsyncSession = Depends(get_db)):
    return await _remove("zfs", _node(node), name, confirm, cleanup_config, cleanup_disks,
                         PveApi(ticket, csrf_token), db, ticket)
