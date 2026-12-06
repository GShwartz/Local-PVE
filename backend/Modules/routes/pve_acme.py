"""
Datacenter Management → ACME (2026-12-06): accounts, challenge plugins and each node's certificate domains.

  GET    /pve/datacenter/acme                       → {accounts:[detail], plugins, directories, dns_apis, nodes:{node:{account, domains, certificates}}}
  GET    /pve/datacenter/acme/tos?directory=        → terms-of-service URL of a directory
  POST   /pve/datacenter/acme/accounts              → register {name, contact, directory, tos_url, eab_*} → {upid, node}
  PUT    /pve/datacenter/acme/accounts/{name}       → change the contact email → {upid, node}
  DELETE /pve/datacenter/acme/accounts/{name}       → deactivate + remove → {upid, node}
  POST   /pve/datacenter/acme/plugins               → add a challenge plugin (dns with API data, or standalone)
  PUT    /pve/datacenter/acme/plugins/{id}          → change it
  DELETE /pve/datacenter/acme/plugins/{id}
  PUT    /pve/datacenter/acme/nodes/{node}/domains  → {account, domains:[{domain, plugin}]} → node config acme/acmedomainN
  POST   /pve/datacenter/acme/nodes/{node}/order    → order/renew the node certificate → {upid}

Plugin API credentials (`data`) go to Proxmox base64-encoded and are never returned or audited: the page shows
only the key names. Account writes talk to the ACME CA (Let's Encrypt or a custom directory): they run as tasks.
"""
import asyncio
from typing import Any, Dict

from fastapi import APIRouter, Body, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from Modules.database.connection import get_db
from Modules.services import pve_dc_pure as P
from Modules.services.pve_api import PveApi, audit, seg

router = APIRouter()


def _bad(e: P.DcPayloadError) -> HTTPException:
    return HTTPException(400, str(e))


def _upid_node(upid: Any):
    """The node a task runs on (UPID:<node>:…), for the frontend's task polling."""
    parts = str(upid or "").split(":")
    return parts[1] if len(parts) > 2 and parts[0] == "UPID" else None


@router.get("/pve/datacenter/acme")
async def acme_overview(csrf_token: str, ticket: str):
    api = PveApi(ticket, csrf_token)
    names, plugins, directories, schema, nodes = await asyncio.gather(
        api.get("/cluster/acme/account", what="Read ACME accounts"),
        api.get("/cluster/acme/plugins", what="Read ACME plugins"),
        api.try_get("/cluster/acme/directories"),
        api.try_get("/cluster/acme/challenge-schema"),
        api.get("/nodes", what="Read nodes"),
    )
    details = await asyncio.gather(*(api.try_get(f"/cluster/acme/account/{seg(a['name'])}") for a in names or []))
    accounts = []
    for a, d in zip(names or [], details):
        acct = (d or {}).get("account") or {}
        accounts.append({
            "name": a.get("name"), "directory": (d or {}).get("directory"), "tos": (d or {}).get("tos"),
            "contact": [str(c).removeprefix("mailto:") for c in acct.get("contact", []) or []],
            "status": acct.get("status"), "created": acct.get("createdAt"), "location": (d or {}).get("location"),
        })
    online = sorted(n["node"] for n in nodes or [] if n.get("status") == "online")
    cfgs = await asyncio.gather(*(api.try_get(f"/nodes/{seg(n)}/config") for n in online))
    certs = await asyncio.gather(*(api.try_get(f"/nodes/{seg(n)}/certificates/info") for n in online))
    node_info = {}
    for n, cfg, cert in zip(online, cfgs, certs):
        info = P.parse_node_acme(cfg or {})
        info["certificates"] = [{
            "filename": c.get("filename"), "subject": c.get("subject"), "issuer": c.get("issuer"),
            "notbefore": c.get("notbefore"), "notafter": c.get("notafter"), "san": c.get("san") or [],
            "fingerprint": c.get("fingerprint"),
        } for c in cert or [] if isinstance(c, dict)]
        info["readable"] = cfg is not None
        node_info[n] = info
    return {
        "accounts": accounts,
        "plugins": [{"id": p.get("plugin"), "type": p.get("type"), "api": p.get("api"),
                     "data_keys": sorted(P.decode_plugin_data(p.get("data"))), "disable": bool(p.get("disable")),
                     "nodes": [x for x in str(p.get("nodes") or "").split(",") if x],
                     "validation_delay": p.get("validation-delay"), "alias": p.get("alias"),
                     "digest": p.get("digest")} for p in plugins or []],
        "directories": [{"name": d.get("name"), "url": d.get("url")} for d in directories or []],
        "dns_apis": sorted(({"id": s.get("id"), "name": s.get("name") or s.get("id"),
                             "fields": sorted((s.get("schema") or {}).get("fields", {}).keys())}
                            for s in schema or [] if isinstance(s, dict) and s.get("type") == "dns"),
                           key=lambda a: str(a["name"]).lower()),
        "nodes": node_info,
    }


@router.get("/pve/datacenter/acme/tos")
async def acme_tos(directory: str, csrf_token: str, ticket: str):
    if not directory.startswith("https://") or len(directory) > 500:
        raise HTTPException(400, "Directory must be an https:// URL.")
    tos = await PveApi(ticket, csrf_token).get("/cluster/acme/tos", {"directory": directory}, what="Read the terms of service")
    return {"tos": tos}


@router.post("/pve/datacenter/acme/accounts")
async def acme_register(csrf_token: str, ticket: str, body: Dict[str, Any] = Body(...), db: AsyncSession = Depends(get_db)):
    try:
        data = P.acme_account(body)
    except P.DcPayloadError as e:
        raise _bad(e)
    api = PveApi(ticket, csrf_token)
    upid = await api.post("/cluster/acme/account", data, what=f"Register ACME account {data['name']}")
    await audit(db, "pve_acme_account_register",
                {k: v for k, v in data.items() if k != "eab-hmac-key"}, ticket=ticket)
    return {"upid": upid, "node": _upid_node(upid)}


@router.put("/pve/datacenter/acme/accounts/{name}")
async def acme_account_update(name: str, csrf_token: str, ticket: str, body: Dict[str, Any] = Body(...),
                              db: AsyncSession = Depends(get_db)):
    try:
        acct = P.config_id(name, "Account name")
        contact = str(body.get("contact") or "").strip()
        if not P._EMAIL_RE.match(contact):
            raise P.DcPayloadError("Contact must be an email address.")
    except P.DcPayloadError as e:
        raise _bad(e)
    upid = await PveApi(ticket, csrf_token).put(f"/cluster/acme/account/{seg(acct)}", {"contact": contact},
                                                what=f"Change ACME account {acct}")
    await audit(db, "pve_acme_account_update", {"name": acct, "contact": contact}, ticket=ticket)
    return {"upid": upid, "node": _upid_node(upid)}


@router.delete("/pve/datacenter/acme/accounts/{name}")
async def acme_account_delete(name: str, csrf_token: str, ticket: str, db: AsyncSession = Depends(get_db)):
    try:
        acct = P.config_id(name, "Account name")
    except P.DcPayloadError as e:
        raise _bad(e)
    upid = await PveApi(ticket, csrf_token).delete(f"/cluster/acme/account/{seg(acct)}",
                                                   what=f"Deactivate ACME account {acct}")
    await audit(db, "pve_acme_account_delete", {"name": acct}, ticket=ticket)
    return {"upid": upid, "node": _upid_node(upid)}


@router.post("/pve/datacenter/acme/plugins")
async def acme_plugin_add(csrf_token: str, ticket: str, body: Dict[str, Any] = Body(...), db: AsyncSession = Depends(get_db)):
    try:
        data = P.acme_plugin(body, create=True)
    except P.DcPayloadError as e:
        raise _bad(e)
    await PveApi(ticket, csrf_token).post("/cluster/acme/plugins", data, what=f"Add ACME plugin {data['id']}")
    await audit(db, "pve_acme_plugin_add", {k: v for k, v in data.items() if k != "data"}, ticket=ticket)
    return {"ok": True}


@router.put("/pve/datacenter/acme/plugins/{plugin_id}")
async def acme_plugin_update(plugin_id: str, csrf_token: str, ticket: str, body: Dict[str, Any] = Body(...),
                             db: AsyncSession = Depends(get_db)):
    try:
        pid = P.config_id(plugin_id, "Plugin ID")
        data = P.acme_plugin(body, create=False)
    except P.DcPayloadError as e:
        raise _bad(e)
    await PveApi(ticket, csrf_token).put(f"/cluster/acme/plugins/{seg(pid)}", data, what=f"Change ACME plugin {pid}")
    await audit(db, "pve_acme_plugin_update", {"id": pid, **{k: v for k, v in data.items() if k != "data"}}, ticket=ticket)
    return {"ok": True}


@router.delete("/pve/datacenter/acme/plugins/{plugin_id}")
async def acme_plugin_delete(plugin_id: str, csrf_token: str, ticket: str, db: AsyncSession = Depends(get_db)):
    try:
        pid = P.config_id(plugin_id, "Plugin ID")
    except P.DcPayloadError as e:
        raise _bad(e)
    if pid == "standalone":
        raise HTTPException(409, "The built-in 'standalone' plugin can't be removed.")
    await PveApi(ticket, csrf_token).delete(f"/cluster/acme/plugins/{seg(pid)}", what=f"Remove ACME plugin {pid}")
    await audit(db, "pve_acme_plugin_delete", {"id": pid}, ticket=ticket)
    return {"ok": True}


@router.put("/pve/datacenter/acme/nodes/{node}/domains")
async def acme_node_domains(node: str, csrf_token: str, ticket: str, body: Dict[str, Any] = Body(...),
                            db: AsyncSession = Depends(get_db)):
    try:
        n = P.node_name(node)
        domains = P.acme_domains(body.get("domains") or [])
        account = P.config_id(body.get("account") or "default", "Account")
    except P.DcPayloadError as e:
        raise _bad(e)
    api = PveApi(ticket, csrf_token)
    cfg = await api.get(f"/nodes/{seg(n)}/config", what=f"Read {n}'s configuration") or {}
    data: Dict[str, Any] = {"acme": f"account={account}", **domains}
    stale = [f"acmedomain{i}" for i in range(len(domains), 6) if cfg.get(f"acmedomain{i}")]
    if stale:
        data["delete"] = ",".join(stale)
    if cfg.get("digest"):
        data["digest"] = cfg["digest"]
    await api.put(f"/nodes/{seg(n)}/config", data, what=f"Save {n}'s certificate domains")
    await audit(db, "pve_acme_domains", {"node": n, "account": account, "domains": list(domains.values())},
                ticket=ticket, node=n)
    return {"ok": True}


@router.post("/pve/datacenter/acme/nodes/{node}/order")
async def acme_order(node: str, csrf_token: str, ticket: str, db: AsyncSession = Depends(get_db)):
    try:
        n = P.node_name(node)
    except P.DcPayloadError as e:
        raise _bad(e)
    upid = await PveApi(ticket, csrf_token).post(f"/nodes/{seg(n)}/certificates/acme/certificate", {"force": 1},
                                                 what=f"Order a certificate for {n}")
    await audit(db, "pve_acme_order", {"node": n}, ticket=ticket, node=n)
    return {"upid": upid, "node": n}
