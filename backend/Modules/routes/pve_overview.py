"""
Datacenter / PVE Management: the overview that builds the sidebar's two drop-downs (2026-12-06).

GET /pve/overview → {
  datacenter: {name, cluster, quorate, version},
  nodes: [{node, status, cpu, maxcpu, mem, maxmem, uptime}],
  storages: {<node>: [{storage, type, content: [...], active, enabled, shared, used_fraction, total, used}]},
  zones: {<node>: [{zone, type, status}]},          # SDN zones; 'localnetwork' (the node's own bridges) always first
  can: {sys_audit, sys_modify}                      # the caller's privileges on '/' (for read-only hints)
}

Reads only, with the caller's ticket. Every PVE Management route lives under /pve/* (writes are admin-only:
permissions_pure maps POST/PUT/PATCH/DELETE /pve/* to 'admin'; Proxmox still checks the caller's privileges).
"""
import asyncio
from typing import Any, Dict, List

from fastapi import APIRouter

from Modules.services.pve_api import PveApi, seg

router = APIRouter()


def _content(v: Any) -> List[str]:
    return [c for c in str(v or "").split(",") if c]


def shape_storages(items: Any) -> List[Dict[str, Any]]:
    out = []
    for s in items if isinstance(items, list) else []:
        if not isinstance(s, dict) or not s.get("storage"):
            continue
        out.append({
            "storage": s["storage"], "type": s.get("type"), "content": sorted(_content(s.get("content"))),
            "active": bool(s.get("active")), "enabled": bool(s.get("enabled", 1)), "shared": bool(s.get("shared")),
            "used_fraction": s.get("used_fraction"), "total": s.get("total"), "used": s.get("used"),
        })
    return sorted(out, key=lambda s: s["storage"])


def shape_zones(items: Any) -> List[Dict[str, Any]]:
    zones = [{"zone": "localnetwork", "type": "local", "status": "available"}]
    for z in items if isinstance(items, list) else []:
        if isinstance(z, dict) and z.get("zone") and z["zone"] != "localnetwork":
            zones.append({"zone": z["zone"], "type": z.get("type"), "status": z.get("status")})
    return zones


@router.get("/pve/overview")
async def pve_overview(csrf_token: str, ticket: str):
    api = PveApi(ticket, csrf_token)
    status, nodes, version, perms = await asyncio.gather(
        api.try_get("/cluster/status"), api.get("/nodes", what="Read nodes"),
        api.try_get("/version"), api.try_get("/access/permissions", {"path": "/"}),
    )
    cluster = next((s for s in status or [] if isinstance(s, dict) and s.get("type") == "cluster"), None)
    node_rows = sorted(
        [{"node": n.get("node"), "status": n.get("status"), "cpu": n.get("cpu"), "maxcpu": n.get("maxcpu"),
          "mem": n.get("mem"), "maxmem": n.get("maxmem"), "uptime": n.get("uptime")}
         for n in nodes or [] if isinstance(n, dict) and n.get("node")],
        key=lambda n: n["node"])

    online = [n["node"] for n in node_rows if n["status"] == "online"]
    storage_lists = await asyncio.gather(*(api.try_get(f"/nodes/{seg(n)}/storage") for n in online))
    zone_lists = await asyncio.gather(*(api.try_get(f"/nodes/{seg(n)}/sdn/zones") for n in online))

    root = (perms or {}).get("/", {}) if isinstance(perms, dict) else {}
    return {
        "datacenter": {
            "name": (cluster or {}).get("name") or "Datacenter",
            "cluster": cluster is not None,
            "quorate": bool((cluster or {}).get("quorate", 1)),
            "version": (version or {}).get("version"),
        },
        "nodes": node_rows,
        "storages": {n: shape_storages(s) for n, s in zip(online, storage_lists)},
        "zones": {n: shape_zones(z) for n, z in zip(online, zone_lists)},
        "can": {"sys_audit": bool(root.get("Sys.Audit")), "sys_modify": bool(root.get("Sys.Modify"))},
    }
