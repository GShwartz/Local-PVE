"""
PVE Management → local network (2026-12-06): the node's SDN zone `localnetwork` (its own Linux bridges) or a
real SDN zone. Routes under /pve/nodes/{node}/network*; pure logic in services/pve_network_pure.py.

Reads (any role; Proxmox decides with the caller's ticket):
  GET    /pve/nodes/{node}/network?zone=            zone, bridges (+ live guest ports), interfaces, pending diff, rights
  GET    /pve/nodes/{node}/network/acl?zone=        ACL entries on the zone / its bridges, plus inherited ones
  GET    /pve/nodes/{node}/network/acl/choices      users, groups, API tokens and roles for the add dialog
Writes (admin-only through permissions_pure /pve/*; audited `pve_network_<action>`):
  POST   /pve/nodes/{node}/network/interfaces       create a Linux bridge or VLAN (pending until Apply)
  PUT    /pve/nodes/{node}/network/interfaces/{if}  update one (fields left out are kept; "" / null clears)
  DELETE /pve/nodes/{node}/network/interfaces/{if}  remove one (never the gateway's interface or one guests use)
  PUT    /pve/nodes/{node}/network/apply            apply the pending configuration → {upid}
  DELETE /pve/nodes/{node}/network/pending          revert the pending configuration
  POST   /pve/nodes/{node}/network/acl?zone=        add an ACL entry on the zone (or a bridge / bridge VLAN)
  DELETE /pve/nodes/{node}/network/acl?zone=…       remove one

Proxmox writes interface changes to /etc/network/interfaces.new; GET /nodes/{n}/network reports the diff as a
top-level `changes` attribute next to `data`, which PveApi.get drops, so the overview reads that one raw.
A 400 from validation is {detail: {field, message}}.
"""
import asyncio
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Body, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from Modules.database.connection import get_db

from Modules.services import pve_network_pure as P
from Modules.services.pve_api import PveApi, audit, seg

router = APIRouter()


def _bad(e: P.NetError) -> HTTPException:
    return HTTPException(400, {"field": e.field, "message": e.message})


def _check_node(node: str) -> None:
    if not P.valid_node(node):
        raise HTTPException(400, {"field": "node", "message": "Unknown node name."})


def _check_zone(zone: str) -> None:
    if not P.valid_zone(zone):
        raise HTTPException(400, {"field": "zone", "message": "Unknown zone name."})


def _check_iface(iface: str) -> None:
    if not P.IFACE_RE.match(iface or "") or len(iface) > 15:
        raise HTTPException(400, {"field": "iface", "message": "Not a valid interface name."})


async def read_network(api: PveApi, node: str) -> Tuple[List[Dict[str, Any]], Optional[str]]:
    """GET /nodes/{node}/network with its `changes` attribute (the pending diff, or None)."""
    body = await api.get_raw(f"/nodes/{seg(node)}/network", what="Read the node's network")
    data = body.get("data") if isinstance(body.get("data"), list) else []
    changes = body.get("changes")
    return [d for d in data if isinstance(d, dict) and d.get("iface")], (changes if isinstance(changes, str) and changes.strip() else None)


async def _shaped_ifaces(api: PveApi, node: str) -> Tuple[List[Dict[str, Any]], Optional[str]]:
    raw, changes = await read_network(api, node)
    pending = set(P.pending_ifaces(changes))
    ifaces = sorted((P.shape_iface(r, pending) for r in raw), key=lambda i: i["iface"])
    return ifaces, changes


def _privs(perms: Any, path: str) -> Dict[str, Any]:
    if isinstance(perms, dict):
        p = perms.get(path)
        if isinstance(p, dict):
            return p
    return {}


# ── Reads ────────────────────────────────────────────────────────────────────
@router.get("/pve/nodes/{node}/network")
async def network_overview(node: str, csrf_token: str, ticket: str, zone: str = P.LOCAL_ZONE):
    _check_node(node)
    _check_zone(zone)
    api = PveApi(ticket, csrf_token)
    local = zone == P.LOCAL_ZONE
    zpath = f"/sdn/zones/{zone}"
    tasks = [
        _shaped_ifaces(api, node),
        api.try_get(f"/nodes/{seg(node)}/sdn/zones/{seg(zone)}/bridges"),
        api.try_get("/access/permissions", {"path": f"/nodes/{node}"}),
        api.try_get("/access/permissions", {"path": zpath}),
    ]
    if not local:
        tasks += [
            api.try_get(f"/nodes/{seg(node)}/sdn/zones"),
            api.try_get(f"/nodes/{seg(node)}/sdn/zones/{seg(zone)}/content"),
            api.try_get(f"/cluster/sdn/zones/{seg(zone)}"),
        ]
    res = await asyncio.gather(*tasks)
    (ifaces, changes), zone_bridges, node_perms, zone_perms = res[:4]

    if local:
        zinfo: Dict[str, Any] = {"zone": zone, "type": "local", "status": "available", "local": True, "config": None}
        bridges = P.shape_bridges(ifaces, zone_bridges)
        vnets: List[Dict[str, Any]] = []
    else:
        zones, content, zconf = res[4:]
        row = next((z for z in zones or [] if isinstance(z, dict) and z.get("zone") == zone), None)
        zinfo = {
            "zone": zone, "type": (zconf or {}).get("type") if isinstance(zconf, dict) else None,
            "status": (row or {}).get("status"), "local": False,
            "config": {k: v for k, v in zconf.items() if k not in ("digest",)} if isinstance(zconf, dict) else None,
        }
        bridges = P.shape_bridges([], zone_bridges)
        vnets = P.shape_vnets(content)

    used = {p for i in ifaces if i["type"] in P.BRIDGE_TYPES for p in i["ports"]}
    used |= {s for i in ifaces for s in i["slaves"]}
    np, zp = _privs(node_perms, f"/nodes/{node}"), _privs(zone_perms, zpath)
    return {
        "node": node,
        "zone": zinfo,
        "bridges": bridges,
        "bridges_readable": isinstance(zone_bridges, list),
        "interfaces": ifaces,
        "free_ports": [i["iface"] for i in ifaces if i["type"] in ("eth", "bond", "vlan") and i["iface"] not in used],
        "vnets": vnets,
        "pending": {"changes": bool(changes), "diff": changes, "ifaces": P.pending_ifaces(changes)},
        "next_bridge": P.next_bridge_name(i["iface"] for i in ifaces),
        "can": {
            "modify_network": bool(np.get("Sys.Modify")),
            "sdn_audit": bool(zp.get("SDN.Audit") or np.get("SDN.Audit")),
            "modify_permissions": bool(zp.get("Permissions.Modify")),
        },
    }


@router.get("/pve/nodes/{node}/network/acl")
async def network_acl(node: str, csrf_token: str, ticket: str, zone: str = P.LOCAL_ZONE):
    _check_node(node)
    _check_zone(zone)
    api = PveApi(ticket, csrf_token)
    items = await api.get("/access/acl", what="Read permissions")
    return {"zone": zone, "path": f"/sdn/zones/{zone}", "entries": P.acl_entries_for(items, zone)}


@router.get("/pve/nodes/{node}/network/acl/choices")
async def network_acl_choices(node: str, csrf_token: str, ticket: str):
    _check_node(node)
    api = PveApi(ticket, csrf_token)
    users, groups, roles = await asyncio.gather(
        api.try_get("/access/users", {"full": 1}), api.try_get("/access/groups"), api.try_get("/access/roles"))
    return P.shape_choices(users, groups, roles)


# ── Interface writes ─────────────────────────────────────────────────────────
@router.post("/pve/nodes/{node}/network/interfaces")
async def create_interface(node: str, csrf_token: str, ticket: str, body: Dict[str, Any] = Body(...),
                           db: AsyncSession = Depends(get_db)):
    _check_node(node)
    api = PveApi(ticket, csrf_token)
    ifaces, _ = await _shaped_ifaces(api, node)
    try:
        data, _delete = P.build_iface_payload(body, ifaces)
    except P.NetError as e:
        raise _bad(e)
    await api.post(f"/nodes/{seg(node)}/network", data, what=f"Create {data['iface']}")
    await audit(db, "pve_network_create", {"iface": data["iface"], "type": data["type"], "settings": data},
                ticket=ticket, node=node)
    return {"iface": data["iface"], "pending": True}


@router.put("/pve/nodes/{node}/network/interfaces/{iface}")
async def update_interface(node: str, iface: str, csrf_token: str, ticket: str, body: Dict[str, Any] = Body(...),
                           db: AsyncSession = Depends(get_db)):
    _check_node(node)
    _check_iface(iface)
    api = PveApi(ticket, csrf_token)
    ifaces, _ = await _shaped_ifaces(api, node)
    existing = next((i for i in ifaces if i["iface"] == iface), None)
    if existing is None:
        raise HTTPException(404, f"{iface} doesn't exist on node {node}.")
    if not existing["editable"]:
        raise HTTPException(400, {"field": "type", "message": f"{iface} is a {existing['type']} interface; only Linux bridges and VLANs are edited here."})
    try:
        data, delete = P.build_iface_payload(body, ifaces, existing)
    except P.NetError as e:
        raise _bad(e)
    if delete:
        data["delete"] = ",".join(delete)
    await api.put(f"/nodes/{seg(node)}/network/{seg(iface)}", data, what=f"Update {iface}")
    await audit(db, "pve_network_update", {"iface": iface, "settings": data}, ticket=ticket, node=node)
    return {"iface": iface, "pending": True, "deleted": delete}


@router.delete("/pve/nodes/{node}/network/interfaces/{iface}")
async def delete_interface(node: str, iface: str, csrf_token: str, ticket: str, db: AsyncSession = Depends(get_db)):
    _check_node(node)
    _check_iface(iface)
    api = PveApi(ticket, csrf_token)
    ifaces, _ = await _shaped_ifaces(api, node)
    existing = next((i for i in ifaces if i["iface"] == iface), None)
    if existing is None:
        raise HTTPException(404, f"{iface} doesn't exist on node {node}.")
    why = P.delete_guard(existing)
    if why:
        raise HTTPException(400, {"field": "iface", "message": why})
    users = [b for b in ifaces if b["type"] in P.BRIDGE_TYPES and iface in b["ports"]]
    if users:
        raise HTTPException(409, {"field": "iface", "message": f"{iface} is a port of {users[0]['iface']}; remove it from that bridge first."})
    if existing["type"] in P.BRIDGE_TYPES:
        live = await api.try_get(f"/nodes/{seg(node)}/sdn/zones/{P.LOCAL_ZONE}/bridges")
        row = next((b for b in P.shape_bridges([existing], live) if b["iface"] == iface), None)
        if row and row["guests"]:
            g = row["guests"][0]
            raise HTTPException(409, {"field": "iface", "message": f"Guest {g['vmid']} is connected to {iface} right now; move or stop it first."})
    await api.delete(f"/nodes/{seg(node)}/network/{seg(iface)}", what=f"Remove {iface}")
    await audit(db, "pve_network_delete", {"iface": iface, "type": existing["type"]}, ticket=ticket, node=node)
    return {"iface": iface, "pending": True}


@router.put("/pve/nodes/{node}/network/apply")
async def apply_network(node: str, csrf_token: str, ticket: str, db: AsyncSession = Depends(get_db)):
    _check_node(node)
    api = PveApi(ticket, csrf_token)
    _, changes = await read_network(api, node)
    upid = await api.put(f"/nodes/{seg(node)}/network", {}, what="Apply the network configuration")
    await audit(db, "pve_network_apply", {"pending_ifaces": P.pending_ifaces(changes), "upid": upid},
                ticket=ticket, node=node)
    return {"upid": upid}


@router.delete("/pve/nodes/{node}/network/pending")
async def revert_network(node: str, csrf_token: str, ticket: str, db: AsyncSession = Depends(get_db)):
    _check_node(node)
    api = PveApi(ticket, csrf_token)
    _, changes = await read_network(api, node)
    await api.delete(f"/nodes/{seg(node)}/network", what="Revert the pending network changes")
    await audit(db, "pve_network_revert", {"pending_ifaces": P.pending_ifaces(changes)}, ticket=ticket, node=node)
    return {"reverted": True}


# ── Permission writes ────────────────────────────────────────────────────────
@router.post("/pve/nodes/{node}/network/acl")
async def add_acl(node: str, csrf_token: str, ticket: str, zone: str = P.LOCAL_ZONE,
                  body: Dict[str, Any] = Body(...), db: AsyncSession = Depends(get_db)):
    _check_node(node)
    _check_zone(zone)
    try:
        data = P.build_acl_payload(body, zone)
    except P.NetError as e:
        raise _bad(e)
    api = PveApi(ticket, csrf_token)
    await api.put("/access/acl", data, what="Add the permission")
    await audit(db, "pve_network_acl_add", {k: v for k, v in data.items()}, ticket=ticket, node=node)
    return {"path": data["path"], "added": True}


@router.delete("/pve/nodes/{node}/network/acl")
async def remove_acl(node: str, csrf_token: str, ticket: str, kind: str, ugid: str, roles: str,
                     zone: str = P.LOCAL_ZONE, bridge: Optional[str] = None, vlan: Optional[str] = None,
                     db: AsyncSession = Depends(get_db)):
    _check_node(node)
    _check_zone(zone)
    try:
        data = P.build_acl_payload({"kind": kind, "ugid": ugid, "roles": roles, "bridge": bridge, "vlan": vlan},
                                   zone, remove=True)
    except P.NetError as e:
        raise _bad(e)
    api = PveApi(ticket, csrf_token)
    await api.put("/access/acl", data, what="Remove the permission")
    await audit(db, "pve_network_acl_remove", {k: v for k, v in data.items()}, ticket=ticket, node=node)
    return {"path": data["path"], "removed": True}
