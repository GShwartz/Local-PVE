"""
PVE Management → per-node storage views (local, local-lvm, vms, ...) (2026-12-06).

One generic view per storage of a node; its tabs follow the storage's content types
(services/pve_storage_pure.tabs_for): Summary, Backups, VM Disks, CT Volumes, ISO Images, CT Templates,
Import, Snippets, Permissions. Routes (all take `csrf_token` and `ticket` query params):

  GET    /pve/nodes/{node}/storage/{storage}                     summary: status, config, usage, tabs
  GET    /pve/nodes/{node}/storage/{storage}/rrd?timeframe=      usage history [{time, used, total}]
  GET    /pve/nodes/{node}/storage/{storage}/content?content=    rows (+ owner/usage/deletable for VM disks, CT volumes)
  GET    /pve/nodes/{node}/storage/{storage}/content/{volid}     attributes (full notes, path, protected)
  PUT    /pve/nodes/{node}/storage/{storage}/content/{volid}     {notes?, protected?}
  DELETE /pve/nodes/{node}/storage/{storage}/content/{volid}     → {upid}; refuses protected backups and disks in use
  POST   /pve/nodes/{node}/storage/{storage}/upload              multipart (content, file, checksum_algorithm?, checksum?) → {upid, filename}
  POST   /pve/nodes/{node}/storage/{storage}/query-url           {url, verify_certificates} → {filename, size, mimetype}
  POST   /pve/nodes/{node}/storage/{storage}/download-url        {url, filename, content, ...} → {upid}
  GET    /pve/nodes/{node}/storage/{storage}/catalog             LXC templates from aplinfo (downloaded marked)
  POST   /pve/nodes/{node}/storage/{storage}/catalog/download    {template} → {upid}
  POST   /pve/nodes/{node}/storage/{storage}/restore             {volid, vmid?, target_storage?, unique, start} → {upid, vmid, type}
  GET    /pve/nodes/{node}/storage/{storage}/permissions         ACL on /storage/<id> (+ inherited), users/groups/tokens/roles
  POST   /pve/nodes/{node}/storage/{storage}/permissions         {kind, ugid, role, propagate}
  DELETE /pve/nodes/{node}/storage/{storage}/permissions?kind=&ugid=&role=

Reads: any role (Proxmox decides with the caller's ticket). Writes: admin-only (permissions_pure maps every
POST/PUT/DELETE under /pve/* to admin) and audited as `pve_storage_<action>`. Uploads stream the spooled upload
to Proxmox with httpx (never read into memory whole).
"""
from __future__ import annotations

import asyncio
from typing import Any, Dict, List, Optional

import httpx
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from Modules.database.connection import get_db
from Modules.services import pve_storage_pure as P
from Modules.services.pve_api import PROXMOX_BASE_URL, PveApi, _detail, _log, audit, map_error, seg

router = APIRouter()


def _bad(e: ValueError) -> HTTPException:
    return HTTPException(400, str(e))


def _ns(node: str, storage: str) -> None:
    try:
        P.check_node(node)
        P.check_storage(storage)
    except ValueError as e:
        raise _bad(e)


def _base(node: str, storage: str) -> str:
    return f"/nodes/{seg(node)}/storage/{seg(storage)}"


def _upid(data: Any) -> Optional[str]:
    return data if isinstance(data, str) and data.startswith("UPID:") else None


# ── Summary ─────────────────────────────────────────────────────────────────
@router.get("/pve/nodes/{node}/storage/{storage}")
async def storage_summary(node: str, storage: str, csrf_token: str, ticket: str):
    _ns(node, storage)
    api = PveApi(ticket, csrf_token)
    status, config = await asyncio.gather(
        api.get(f"{_base(node, storage)}/status", what=f"Read storage {storage}"),
        api.try_get(f"/storage/{seg(storage)}"),
    )
    return P.shape_summary(storage, status or {}, config if isinstance(config, dict) else None)


@router.get("/pve/nodes/{node}/storage/{storage}/rrd")
async def storage_rrd(node: str, storage: str, csrf_token: str, ticket: str, timeframe: str = "day"):
    _ns(node, storage)
    if timeframe not in P.TIMEFRAMES:
        raise HTTPException(400, f"timeframe is one of {', '.join(P.TIMEFRAMES)}.")
    api = PveApi(ticket, csrf_token)
    rows = await api.get(f"{_base(node, storage)}/rrddata", {"timeframe": timeframe, "cf": "AVERAGE"},
                         what=f"Read the usage history of {storage}")
    return P.shape_rrd(rows)


# ── Content ─────────────────────────────────────────────────────────────────
async def _disk_usage(api: PveApi, rows: List[Dict[str, Any]], all_rows: List[Dict[str, Any]]) -> None:
    """Fill `usage` on VM disk / CT volume rows: owner guest, config/snapshot references, linked-clone children."""
    resources = await api.try_get("/cluster/resources", {"type": "vm"})
    children = P.children_of(all_rows)
    if resources is None:
        for r in rows:
            r["usage"] = {"owner": None, "referenced_by": [], "snapshot_refs": [], "children": children.get(r["volid"], []),
                          "state": "unknown", "deletable": False,
                          "reason": "Couldn't read the guest list, so it can't tell whether a guest uses this volume."}
        return
    guests = P.guest_index(resources)
    owners = sorted({r["vmid"] for r in rows if r.get("vmid") in guests})

    async def config_of(vmid: int):
        g = guests[vmid]
        try:
            return vmid, await api.get(f"/nodes/{seg(g['node'])}/{g['type']}/{vmid}/config",
                                       what=f"Read the config of {vmid}"), None
        except HTTPException as e:
            if e.status_code == 401:
                raise
            return vmid, None, str(e.detail)

    configs = {vmid: (cfg, err) for vmid, cfg, err in await asyncio.gather(*(config_of(v) for v in owners))}

    snap_cache: Dict[int, Dict[str, Any]] = {}

    async def snapshot_configs(vmid: int) -> Dict[str, Any]:
        if vmid in snap_cache:
            return snap_cache[vmid]
        g = guests[vmid]
        base = f"/nodes/{seg(g['node'])}/{g['type']}/{vmid}/snapshot"
        snaps = await api.try_get(base) or []
        names = [s.get("name") for s in snaps if isinstance(s, dict) and s.get("name") and s.get("name") != "current"]
        cfgs = await asyncio.gather(*(api.try_get(f"{base}/{seg(n)}/config") for n in names))
        snap_cache[vmid] = dict(zip(names, cfgs))
        return snap_cache[vmid]

    for r in rows:
        guest = guests.get(r.get("vmid")) if r.get("vmid") is not None else None
        cfg, err = configs.get(r.get("vmid"), (None, None)) if guest else (None, None)
        refs = P.config_refs(cfg, r["volid"]) if cfg else []
        snap_refs: List[str] = []
        if guest and cfg and not refs:
            for name, scfg in (await snapshot_configs(r["vmid"])).items():
                if P.config_refs(scfg, r["volid"]):
                    snap_refs.append(name)
        r["usage"] = P.disk_state(r, guest, refs, snap_refs, children.get(r["volid"], []), err)


@router.get("/pve/nodes/{node}/storage/{storage}/content")
async def storage_content(node: str, storage: str, csrf_token: str, ticket: str, content: Optional[str] = None):
    _ns(node, storage)
    if content is not None:
        try:
            P.check_content(content)
        except ValueError as e:
            raise _bad(e)
    api = PveApi(ticket, csrf_token)
    disks = content in ("images", "rootdir")
    params = None if disks or content is None else {"content": content}
    items = await api.get(f"{_base(node, storage)}/content", params, what=f"List the content of {storage}")
    all_rows = P.shape_items(items)
    rows = P.shape_items(items, content) if content else all_rows
    if disks:
        await _disk_usage(api, rows, all_rows)
    return rows


async def _find(api: PveApi, node: str, storage: str, volid: str) -> tuple:
    items = await api.get(f"{_base(node, storage)}/content", what=f"List the content of {storage}")
    all_rows = P.shape_items(items)
    row = next((r for r in all_rows if r["volid"] == volid), None)
    if row is None:
        raise HTTPException(404, f"{volid} isn't on storage {storage} (any more).")
    return row, all_rows


def _volid(volume: str, storage: str) -> str:
    try:
        return P.check_volid(volume, storage)
    except ValueError as e:
        raise _bad(e)


@router.get("/pve/nodes/{node}/storage/{storage}/content/{volume:path}")
async def volume_attributes(node: str, storage: str, volume: str, csrf_token: str, ticket: str):
    _ns(node, storage)
    volid = _volid(volume, storage)
    api = PveApi(ticket, csrf_token)
    data = await api.get(f"{_base(node, storage)}/content/{seg(volid)}", what=f"Read {P.volume_name(volid)}")
    return {"volid": volid, "name": P.volume_name(volid), **(data if isinstance(data, dict) else {})}


class VolumeUpdate(BaseModel):
    notes: Optional[str] = None
    protected: Optional[bool] = None


@router.put("/pve/nodes/{node}/storage/{storage}/content/{volume:path}")
async def volume_update(node: str, storage: str, volume: str, body: VolumeUpdate, csrf_token: str, ticket: str,
                        db: AsyncSession = Depends(get_db)):
    _ns(node, storage)
    volid = _volid(volume, storage)
    kind = "backup" if P.parse_volid(volid)[1].startswith("backup/") else "other"
    try:
        data = P.update_body(body.notes, body.protected, kind if body.protected is not None else None)
    except ValueError as e:
        raise _bad(e)
    api = PveApi(ticket, csrf_token)
    await api.put(f"{_base(node, storage)}/content/{seg(volid)}", data, what=f"Update {P.volume_name(volid)}")
    details: Dict[str, Any] = {"storage": storage, "volid": volid}
    if body.protected is not None:
        details["protected"] = body.protected
    if body.notes is not None:
        details["notes_length"] = len(body.notes)
    await audit(db, "pve_storage_update", details, ticket=ticket, node=node)
    return {"ok": True}


@router.delete("/pve/nodes/{node}/storage/{storage}/content/{volume:path}")
async def volume_delete(node: str, storage: str, volume: str, csrf_token: str, ticket: str,
                        db: AsyncSession = Depends(get_db)):
    _ns(node, storage)
    volid = _volid(volume, storage)
    api = PveApi(ticket, csrf_token)
    row, all_rows = await _find(api, node, storage, volid)
    if row["content"] == "backup" and row["protected"]:
        raise HTTPException(409, f"{row['name']} is protected. Remove the protection first.")
    if row["content"] in ("images", "rootdir"):
        await _disk_usage(api, [row], all_rows)
        if not row["usage"]["deletable"]:
            raise HTTPException(409, f"{row['name']} can't be deleted: {row['usage']['reason']}")
    data = await api.delete(f"{_base(node, storage)}/content/{seg(volid)}", what=f"Delete {row['name']}")
    await audit(db, "pve_storage_delete", {"storage": storage, "volid": volid, "content": row["content"],
                                           "size": row["size"]}, ticket=ticket, node=node, vmid=row.get("vmid"))
    return {"upid": _upid(data), "volid": volid}


# ── Uploads and downloads ───────────────────────────────────────────────────
async def _check_accepts(api: PveApi, node: str, storage: str, content: str) -> None:
    status = await api.get(f"{_base(node, storage)}/status", what=f"Read storage {storage}")
    if content not in P.content_list((status or {}).get("content")):
        raise HTTPException(400, f"Storage {storage} doesn't hold this content type ({content}). "
                                 "Enable it in Datacenter → Storage first.")


@router.post("/pve/nodes/{node}/storage/{storage}/upload")
async def storage_upload(
    node: str, storage: str, csrf_token: str, ticket: str,
    content: str = Form(...),
    file: UploadFile = File(...),
    filename: Optional[str] = Form(None),
    checksum_algorithm: Optional[str] = Form(None),
    checksum: Optional[str] = Form(None),
    db: AsyncSession = Depends(get_db),
):
    _ns(node, storage)
    try:
        name = P.check_upload_name(content, filename or file.filename or "")
        alg, ck = P.check_checksum(checksum_algorithm, checksum)
        size = file.size
        if size is None:
            file.file.seek(0, 2)
            size = file.file.tell()
        P.check_size(size)
    except ValueError as e:
        raise _bad(e)
    api = PveApi(ticket, csrf_token)
    await _check_accepts(api, node, storage, content)

    form: Dict[str, Any] = {"content": content}
    if alg:
        form["checksum-algorithm"], form["checksum"] = alg, ck
    url = f"{PROXMOX_BASE_URL}{_base(node, storage)}/upload"
    what = f"Upload {name}"
    file.file.seek(0)
    try:
        # The spooled upload is streamed in chunks; no read/write timeout for multi-GB files.
        async with api._client() as c:
            resp = await c.post(url, headers=api._headers(True), data=form,
                                files={"filename": (name, file.file, "application/octet-stream")},
                                timeout=httpx.Timeout(None, connect=10.0))
    except httpx.HTTPError as e:
        _log().warning(f"{what}: upload to {node}/{storage} failed: {e}")
        raise HTTPException(502, f"{what}: Proxmox is unreachable ({e.__class__.__name__}).")
    finally:
        await file.close()
    if resp.status_code != 200:
        raise map_error(resp.status_code, _detail(resp), what)
    try:
        data = resp.json().get("data")
    except ValueError:
        data = None
    await audit(db, "pve_storage_upload", {"storage": storage, "content": content, "filename": name, "size": size,
                                           "checksum_algorithm": alg}, ticket=ticket, node=node)
    return {"upid": _upid(data), "filename": name, "volid": f"{storage}:{content}/{name}", "size": size}


class QueryUrl(BaseModel):
    url: str
    verify_certificates: bool = True


@router.post("/pve/nodes/{node}/storage/{storage}/query-url")
async def storage_query_url(node: str, storage: str, body: QueryUrl, csrf_token: str, ticket: str):
    """File name, size and type of a URL, as the node sees it (no change; POST so it is admin-only)."""
    _ns(node, storage)
    try:
        url = P.check_url(body.url)
    except ValueError as e:
        raise _bad(e)
    api = PveApi(ticket, csrf_token)
    data = await api.get(f"/nodes/{seg(node)}/query-url-metadata",
                         {"url": url, "verify-certificates": 1 if body.verify_certificates else 0},
                         what="Query the URL") or {}
    name = P.normalize_filename(data.get("filename") or "") or P.filename_from_url(url)
    return {"filename": name, "size": data.get("size"), "mimetype": data.get("mimetype")}


class DownloadUrl(BaseModel):
    url: str
    filename: str
    content: str
    checksum_algorithm: Optional[str] = None
    checksum: Optional[str] = None
    verify_certificates: bool = True
    compression: Optional[str] = None


@router.post("/pve/nodes/{node}/storage/{storage}/download-url")
async def storage_download_url(node: str, storage: str, body: DownloadUrl, csrf_token: str, ticket: str,
                               db: AsyncSession = Depends(get_db)):
    _ns(node, storage)
    try:
        data = P.download_body(body.content, body.url, body.filename, body.checksum_algorithm, body.checksum,
                               body.verify_certificates, body.compression)
    except ValueError as e:
        raise _bad(e)
    api = PveApi(ticket, csrf_token)
    await _check_accepts(api, node, storage, body.content)
    res = await api.post(f"{_base(node, storage)}/download-url", data, what=f"Download {data['filename']}")
    await audit(db, "pve_storage_download_url", {"storage": storage, "content": body.content, "url": data["url"],
                                                 "filename": data["filename"]}, ticket=ticket, node=node)
    return {"upid": _upid(res), "filename": data["filename"]}


# ── Template catalog ────────────────────────────────────────────────────────
@router.get("/pve/nodes/{node}/storage/{storage}/catalog")
async def storage_catalog(node: str, storage: str, csrf_token: str, ticket: str):
    _ns(node, storage)
    api = PveApi(ticket, csrf_token)
    catalog, have = await asyncio.gather(
        api.get(f"/nodes/{seg(node)}/aplinfo", what="Read the template catalog"),
        api.try_get(f"{_base(node, storage)}/content", {"content": "vztmpl"}),
    )
    names = [r["name"] for r in P.shape_items(have or [], "vztmpl")]
    rows = P.shape_catalog(catalog, names)
    return {"templates": rows,
            "note": None if rows else "The catalog is empty. Run `pveam update` on the node to fetch it."}


class CatalogDownload(BaseModel):
    template: str


@router.post("/pve/nodes/{node}/storage/{storage}/catalog/download")
async def storage_catalog_download(node: str, storage: str, body: CatalogDownload, csrf_token: str, ticket: str,
                                   db: AsyncSession = Depends(get_db)):
    _ns(node, storage)
    try:
        template = P.check_template(body.template)
    except ValueError as e:
        raise _bad(e)
    api = PveApi(ticket, csrf_token)
    res = await api.post(f"/nodes/{seg(node)}/aplinfo", {"storage": storage, "template": template},
                         what=f"Download {template}")
    await audit(db, "pve_storage_template_download", {"storage": storage, "template": template},
                ticket=ticket, node=node)
    return {"upid": _upid(res), "template": template}


# ── Restore a backup to a new guest ─────────────────────────────────────────
class Restore(BaseModel):
    volid: str
    vmid: Optional[int] = None
    target_storage: Optional[str] = None
    unique: bool = True
    start: bool = False


@router.post("/pve/nodes/{node}/storage/{storage}/restore")
async def storage_restore(node: str, storage: str, body: Restore, csrf_token: str, ticket: str,
                          db: AsyncSession = Depends(get_db)):
    """Restore to a NEW guest id only (never `force`: an existing guest is never overwritten)."""
    _ns(node, storage)
    volid = _volid(body.volid, storage)
    if body.vmid is not None:
        try:
            P.check_vmid(body.vmid)
        except ValueError as e:
            raise _bad(e)
    api = PveApi(ticket, csrf_token)
    row, _ = await _find(api, node, storage, volid)
    if row["content"] != "backup":
        raise HTTPException(400, f"{row['name']} isn't a backup.")
    if body.vmid is None:
        vmid = await api.get("/cluster/nextid", what="Pick a free ID")
    else:
        # Proxmox answers "VM <id> already exists" (→ 409) when the id is taken.
        vmid = await api.get("/cluster/nextid", {"vmid": body.vmid}, what=f"Check ID {body.vmid}")
    try:
        kind, data = P.restore_body(row.get("guest_type") or "", volid, int(vmid), body.target_storage,
                                    body.unique, body.start)
    except (ValueError, TypeError) as e:
        raise _bad(ValueError(str(e)))
    res = await api.post(f"/nodes/{seg(node)}/{kind}", data, what=f"Restore {row['name']}")
    await audit(db, "pve_storage_restore", {"storage": storage, "volid": volid, "type": kind,
                                            "target_storage": body.target_storage, "unique": body.unique,
                                            "start": body.start}, ticket=ticket, node=node, vmid=data["vmid"])
    return {"upid": _upid(res), "vmid": data["vmid"], "type": kind}


# ── Permissions (ACL on /storage/<id>) ──────────────────────────────────────
@router.get("/pve/nodes/{node}/storage/{storage}/permissions")
async def storage_permissions(node: str, storage: str, csrf_token: str, ticket: str):
    _ns(node, storage)
    api = PveApi(ticket, csrf_token)
    acl, users, groups, roles = await asyncio.gather(
        api.get("/access/acl", what="Read the permissions"),
        api.try_get("/access/users", {"full": 1}),
        api.try_get("/access/groups"),
        api.try_get("/access/roles"),
    )
    user_ids, token_ids = [], []
    for u in users or []:
        if not isinstance(u, dict) or not u.get("userid"):
            continue
        user_ids.append(u["userid"])
        for t in u.get("tokens") or []:
            if isinstance(t, dict) and t.get("tokenid"):
                token_ids.append(f"{u['userid']}!{t['tokenid']}")
    return {
        "path": P.acl_path(storage),
        **P.shape_acl(acl, storage),
        "users": sorted(user_ids),
        "tokens": sorted(token_ids),
        "groups": sorted(g["groupid"] for g in groups or [] if isinstance(g, dict) and g.get("groupid")),
        "roles": sorted(r["roleid"] for r in roles or [] if isinstance(r, dict) and r.get("roleid")),
    }


class AclEntry(BaseModel):
    kind: str = Field(..., description="user | group | token")
    ugid: str
    role: str
    propagate: bool = True


@router.post("/pve/nodes/{node}/storage/{storage}/permissions")
async def storage_permission_add(node: str, storage: str, body: AclEntry, csrf_token: str, ticket: str,
                                 db: AsyncSession = Depends(get_db)):
    _ns(node, storage)
    try:
        data = P.acl_body(storage, body.kind, body.ugid, body.role, body.propagate)
    except ValueError as e:
        raise _bad(e)
    api = PveApi(ticket, csrf_token)
    await api.put("/access/acl", data, what="Add the permission")
    await audit(db, "pve_storage_acl_add", {"path": data["path"], "kind": body.kind, "ugid": body.ugid,
                                            "role": body.role, "propagate": body.propagate}, ticket=ticket, node=node)
    return {"ok": True}


@router.delete("/pve/nodes/{node}/storage/{storage}/permissions")
async def storage_permission_remove(node: str, storage: str, kind: str, ugid: str, role: str, csrf_token: str,
                                    ticket: str, db: AsyncSession = Depends(get_db)):
    _ns(node, storage)
    try:
        data = P.acl_body(storage, kind, ugid, role, delete=True)
    except ValueError as e:
        raise _bad(e)
    data.pop("propagate", None)
    api = PveApi(ticket, csrf_token)
    await api.put("/access/acl", data, what="Remove the permission")
    await audit(db, "pve_storage_acl_remove", {"path": data["path"], "kind": kind, "ugid": ugid, "role": role},
                ticket=ticket, node=node)
    return {"ok": True}
