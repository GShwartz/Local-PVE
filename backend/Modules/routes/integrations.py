"""
Integrations → Portainer tools host (`ticket` query param, like every route):

  GET    /integrations/tools-host                 page data: bundle, defaults, deployed hosts, recent runs (any role)
  POST   /integrations/tools-host/runs            start a run (admin): {mode: deploy|dry_run|remove, access, settings?,
                                                   logins?, deployment_id?, purge?} -> the run
  GET    /integrations/tools-host/runs/{id}       the run and its log lines after ?since=<seq> (admin)
  POST   /integrations/tools-host/runs/{id}/cancel                                          (admin)
  DELETE /integrations/tools-host/deployments/{id}  forget a host (the host itself is left alone; admin)
  GET    /integrations/tools-host/deployments/{id}/root-ca.crt  the host's CA root (public certificate; any role)

access: {kind: "ssh", host, port?, username, password? | private_key? (+ passphrase?), sudo_password?}
        or {kind: "agent", agent_id} (an online Linux agent; runs as root).
logins: {portainer: {username, password}, silo: {...}, ansible: {...}}: one per deployed tool (the user's choice),
        typed for the run, never stored or logged.
Validation: services/tools_host_pure.py (400 {detail: {field, message}}). Runs: services/tools_host_runner.py.
State-changing routes are admin-only here and in main.PermissionGate (permissions_pure: /integrations/*).
"""
from __future__ import annotations

import asyncio
import ipaddress
import os
import socket
from typing import Any, Dict, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from fastapi.responses import Response

from Modules.services import pve_lookup
from Modules.services import tools_host_bundle as B
from Modules.services import tools_host_pure as P
from Modules.services import tools_host_runner as R
from Modules.services.agent_store import get_agent_store
from Modules.services.tools_host_store import get_tools_host_store

router = APIRouter()
BASE = "/integrations/tools-host"


async def _caller(ticket: str = Query(...)) -> Dict[str, Any]:
    return await pve_lookup.resolve_caller(ticket)


async def _admin(caller: Dict[str, Any] = Depends(_caller)) -> Dict[str, Any]:
    if caller.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Tools host: this needs an administrator.")
    return caller


def _bad(e: P.FormError) -> HTTPException:
    return HTTPException(status_code=400, detail={"field": e.field, "message": e.message})


_pve_ip_cache: Dict[str, Any] = {}


async def _pve_ip_default() -> str:
    """The Proxmox host's IPv4 for the pve.<domain> record: PROXMOX_IP, else PROXMOX_HOST (resolved)."""
    for name in ("PROXMOX_IP", "PROXMOX_HOST"):
        v = (os.environ.get(name) or "").strip()
        if not v:
            continue
        try:
            return str(ipaddress.IPv4Address(v))
        except ValueError:
            pass
        if name == "PROXMOX_HOST":
            if v in _pve_ip_cache:
                return _pve_ip_cache[v]
            try:
                infos = await asyncio.wait_for(asyncio.to_thread(socket.getaddrinfo, v, None, socket.AF_INET), 3)
                ip = infos[0][4][0] if infos else ""
            except Exception:
                ip = ""
            _pve_ip_cache[v] = ip
            return ip
    return ""


def _ssh_available() -> bool:
    try:
        from Modules.routes import ssh as ssh_mod
        return ssh_mod.asyncssh is not None
    except Exception:
        return False


def _deployment_out(rec: Dict[str, Any]) -> Dict[str, Any]:
    info = dict(rec.get("info") or {})
    has_ca = bool(info.pop("ca_root_pem", ""))
    busy = None
    for r in R.manager.list():
        if r.running and r.deployment_id == rec["id"]:
            busy = r.id
    return {"id": rec["id"], "host": rec["host"], "state_dir": rec["state_dir"], "status": rec["status"],
            "info": info | {"links": P.links(info) if rec["status"] == "deployed" else [], "has_ca_root": has_ca},
            "access": rec.get("access"), "settings": rec.get("settings"), "last_run": rec.get("last_run"),
            "updated_at": rec.get("updated_at"), "updated_by": rec.get("updated_by"), "running_run": busy}


@router.get(BASE)
async def page(caller=Depends(_caller), store=Depends(get_tools_host_store)):
    try:
        deployments = [_deployment_out(r) for r in await store.list()]
        db_error = None
    except Exception as e:
        deployments, db_error = [], f"could not read the saved hosts: {e}"[:300]
    admin = caller.get("role") == "admin"
    return {
        "bundle": B.describe(),
        "ssh_available": _ssh_available(),
        "defaults": P.DEFAULTS | {"pve_ip": await _pve_ip_default()},
        "components": [{"id": c, "label": P.COMPONENT_LABELS[c], "needs": list(P.NEEDS.get(c, ()))}
                       for c in P.COMPONENTS],
        "logins": [{"id": t, "label": P.LOGIN_LABELS[t], "min_password": P.MIN_PASSWORD[t]} for t in P.LOGIN_TOOLS],
        "gitea_reserved": sorted(P.GITEA_RESERVED),
        "deployments": deployments,
        "db_error": db_error,
        "runs": [r.summary() for r in R.manager.list()] if admin else [],
        "can_run": admin,
    }


@router.post(f"{BASE}/runs", status_code=201)
async def start_run(body: Dict[str, Any] = Body(...), caller=Depends(_admin), store=Depends(get_tools_host_store),
                    agents=Depends(get_agent_store)):
    mode = body.get("mode")
    if mode not in P.MODES:
        raise HTTPException(status_code=400, detail={"field": "mode", "message": "mode must be deploy, dry_run or remove"})
    existing = None
    dep_id = body.get("deployment_id")
    if dep_id is not None:
        if not isinstance(dep_id, str) or len(dep_id) > 64:
            raise HTTPException(status_code=400, detail={"field": "deployment_id", "message": "Invalid id"})
        existing = await store.get(dep_id)
        if existing is None:
            raise HTTPException(status_code=404, detail="That host is not in the list any more")
    already_done = list(((existing or {}).get("info") or {}).get("done") or [])
    try:
        access = P.validate_access(body.get("access"))
        if mode == "remove":
            raw_dir = (body.get("settings") or {}).get("state_dir") if isinstance(body.get("settings"), dict) else None
            settings = {"state_dir": P.validate_settings({"state_dir": raw_dir or (existing or {}).get("state_dir"),
                                                          "components": ["dns"]})["state_dir"], "components": []}
            logins: Dict[str, Dict[str, str]] = {}
        else:
            settings = P.validate_settings(body.get("settings"), already_done)
            logins = P.validate_logins(body.get("logins"), settings["components"])
    except P.FormError as e:
        raise _bad(e)

    agent = None
    agent_name = None
    if access["kind"] == "agent":
        from Modules.services.agent_hub import hub
        agent = await agents.get_agent(access["agent_id"])
        if agent is None:
            raise HTTPException(status_code=400, detail={"field": "access.agent_id", "message": "Agent not found"})
        agent_name = agent.get("name") or agent.get("hostname")
        if agent.get("os") != "linux":
            raise HTTPException(status_code=400, detail={"field": "access.agent_id",
                                                         "message": "Only a Linux agent can set up a tools host"})
        if not agent.get("enabled") or not hub.is_online(access["agent_id"]):
            raise HTTPException(status_code=409, detail={"field": "access.agent_id", "message": "The agent is offline"})
    elif not _ssh_available():
        raise HTTPException(status_code=503, detail="SSH is not available: the backend lacks asyncssh")

    try:
        bundle = B.build()
    except (B.BundleMissing, OSError) as e:
        raise HTTPException(status_code=503, detail=str(e))

    run = R.Run(mode, access, P.public_access(access, agent_name), settings,
                P.secrets_of(access, logins), caller.get("username"), existing["id"] if existing else None,
                purge=bool(body.get("purge")) and mode == "remove")
    other = R.manager.busy(run.target)
    if other is not None:
        raise HTTPException(status_code=409, detail=f"A run on that host is still going (started by {other.requested_by})")
    if R.manager.running_count() >= R.MAX_RUNNING:
        raise HTTPException(status_code=429, detail="Too many runs at once: wait for one to finish")
    script = P.run_script(bundle["b64"], bundle["sha256"], P.login_env(logins),
                          P.bootstrap_args(mode, settings, purge=run.purge, state_dir=settings.get("state_dir")))
    run.note({"deploy": "Deploying", "dry_run": "Dry run (checks and the plan, changes nothing)",
              "remove": "Removing" + (" and purging" if run.purge else "")}[mode]
             + f": {', '.join(settings.get('components') or []) or 'everything this script set up'}.")
    R.manager.add(run)
    run.task = asyncio.create_task(R.drive(run, script, store, agent))
    del script, logins
    return run.to_dict()


def _run_or_404(run_id: str) -> R.Run:
    run = R.manager.get(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Run not found (runs are kept a few hours, and not over a backend restart)")
    return run


@router.get(f"{BASE}/runs/{{run_id}}")
async def get_run(run_id: str, since: int = Query(0, ge=0), caller=Depends(_admin)):
    return _run_or_404(run_id).to_dict(since)


@router.post(f"{BASE}/runs/{{run_id}}/cancel")
async def cancel_run(run_id: str, caller=Depends(_admin)):
    run = _run_or_404(run_id)
    if not await R.manager.cancel(run):
        raise HTTPException(status_code=409, detail="The run has already ended")
    return run.summary()


@router.delete(f"{BASE}/deployments/{{dep_id}}")
async def forget(dep_id: str, caller=Depends(_admin), store=Depends(get_tools_host_store)):
    rec = await store.get(dep_id)
    if rec is None:
        raise HTTPException(status_code=404, detail="Not found")
    if any(r.running and r.deployment_id == dep_id for r in R.manager.list()):
        raise HTTPException(status_code=409, detail="A run on that host is still going")
    await store.delete(dep_id)
    try:
        await store.audit("tools_host_forget", caller.get("username"), {"host": rec["host"], "status": rec["status"]})
    except Exception:
        pass
    return {"ok": True}


@router.get(f"{BASE}/deployments/{{dep_id}}/root-ca.crt")
async def root_ca(dep_id: str, caller=Depends(_caller), store=Depends(get_tools_host_store)):
    rec = await store.get(dep_id)
    pem = ((rec or {}).get("info") or {}).get("ca_root_pem") if rec else None
    if not pem:
        raise HTTPException(status_code=404, detail="No CA root saved for that host")
    name = f"{(rec.get('info') or {}).get('domain') or 'tools-host'}-root-ca.crt"
    return Response(pem, media_type="application/x-pem-file",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})
