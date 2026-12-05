"""
Remote Desktop in the browser: REST routes and the two WebSockets (docs/REMOTE_DESKTOP_DESIGN.md §16.5).

REST (every route: `ticket` (+ `csrf_token`) query params; caller = pve_lookup.resolve_caller). Access: admins, or
operators with `vm.desktop` (VM targets) / `agent.desktop` (agent targets); enable-rdp also needs `agent.system`;
only an admin closes someone else's session (services/permissions_pure.py):
  GET    /desktop/preflight?kind=agent&agent_id= | kind=vm&node=&vmid=
  POST   /desktop/sessions                       {target, takeover?}
  GET    /desktop/sessions/{session_id}
  POST   /desktop/sessions/{session_id}/heartbeat
  DELETE /desktop/sessions/{session_id}?reason=viewer_closed|idle
  POST   /desktop/enable-rdp                     {agent_id}
  POST   /desktop/pins                           {target_key, sha256}
  DELETE /desktop/pins?target_key=
WebSockets (no ticket in the URL; the token travels in the first PDU / a header):
  /ws/desktop/{session_id}        browser (IronRDP) → services/desktop_gateway.handle_browser
  /ws/agent/tunnel/{session_id}   the agent's per-session tunnel → services/desktop_gateway.handle_tunnel

App-session (`LPVE:`) admins may use the agent path only; VM targets need a Proxmox ticket (`needs_proxmox`).
The direct LAN path (VM, no agent) goes only to the VM's guest-agent IPv4s on port 3389 and, by the user's decision
(2026-12-05, overriding §16's "Connect anyway"), is refused while the QEMU guest agent lists anyone signed in or
can't tell (`users_signed_in`). Errors: `{"detail": {"code", "message", ...}}` (§16.2).
"""
from __future__ import annotations

import asyncio
from typing import Any, Dict, List, Optional
from urllib.parse import quote

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request, WebSocket
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, Field

from Modules.services import desktop_gateway as G
from Modules.services import desktop_pure as D
from Modules.services import pve_lookup
from Modules.services.agent_hub import AgentOffline, hub
from Modules.services.agent_store import get_agent_store
from Modules.services.agents_pure import ParamError, audit_details, match_vm, validate_action
from Modules.services.desktop_store import audit, get_pin_store, pin_out, sessions
from Modules.services.permissions_pure import refusal as permission_refusal
from Modules.services.permissions_store import caller_can

router = APIRouter()


def _raise(e: D.DesktopError) -> None:
    raise HTTPException(status_code=e.status, detail=jsonable_encoder(e.detail()))


def _err(status: int, code: str, message: str, **extra: Any) -> HTTPException:
    return HTTPException(status_code=status, detail=jsonable_encoder({"code": code, "message": message, **extra}))


# ── auth ─────────────────────────────────────────────────────────────────────

async def get_desktop_caller(request: Request, ticket: str = Query(""),
                             csrf_token: Optional[str] = Query(None)) -> Dict[str, Any]:
    client_host = request.client.host if request.client else None
    if D.plain_http_public(request.url.scheme, client_host):
        raise _err(403, "plain_http_public", "Remote Desktop over plain HTTP is only allowed from private addresses.")
    if not ticket:
        raise _err(401, "bad_ticket", "Missing ticket")
    try:
        caller = await pve_lookup.resolve_caller(ticket)
    except HTTPException as e:
        if e.status_code == 401:
            raise _err(401, "bad_ticket", "Invalid or expired sign-in")
        raise _err(502, "proxmox_error", "Proxmox could not be reached to check the sign-in")
    return dict(caller) | {"_ticket": ticket, "_csrf": csrf_token}


def desktop_permission(kind_or_key: Any) -> str:
    """The permission for a target kind ('vm'/'agent') or a pin key ('vm:…'/'agent:…')."""
    return "vm.desktop" if str(kind_or_key or "").startswith("vm") else "agent.desktop"


async def require_desktop_access(caller: Dict[str, Any] = Depends(get_desktop_caller)) -> Dict[str, Any]:
    """Admins, or an operator with either remote desktop permission. The target's own permission is checked
    where the target is known (check_target_permission)."""
    if not (await caller_can(caller, "vm.desktop") or await caller_can(caller, "agent.desktop")):
        raise _err(403, "forbidden", "You don't have a remote desktop permission. Ask an administrator.")
    return caller


async def check_target_permission(caller: Dict[str, Any], kind_or_key: Any) -> None:
    perm = desktop_permission(kind_or_key)
    if not await caller_can(caller, perm):
        raise _err(403, "forbidden", permission_refusal(perm))


def _needs_proxmox(caller: Dict[str, Any]) -> None:
    if caller.get("session") != "proxmox":
        raise _err(403, "needs_proxmox", "VM targets need a Proxmox sign-in.")


# ── Proxmox lookups (module-level so the offline check can replace them) ─────

def _vm_base(node: str, vmid: int) -> str:
    return f"{pve_lookup.PROXMOX_BASE_URL}/nodes/{quote(str(node), safe='')}/qemu/{int(vmid)}"


async def pve_vm_status(node: str, vmid: int, ticket: str) -> Dict[str, Any]:
    """GET …/status/current. 401 bad_ticket; unknown or not visible → 404 vm_not_found; else 502 proxmox_error."""
    try:
        async with pve_lookup._client() as c:
            resp = await c.get(f"{_vm_base(node, vmid)}/status/current", cookies={"PVEAuthCookie": ticket})
    except httpx.HTTPError:
        raise _err(502, "proxmox_error", "Proxmox could not be reached")
    if resp.status_code == 401:
        raise _err(401, "bad_ticket", "Invalid or expired sign-in")
    if resp.status_code in (403, 404) or (resp.status_code == 500 and "does not exist" in resp.text):
        raise _err(404, "vm_not_found", "VM not found")
    if resp.status_code != 200:
        raise _err(502, "proxmox_error", f"Proxmox answered {resp.status_code}")
    try:
        return resp.json().get("data") or {}
    except ValueError:
        raise _err(502, "proxmox_error", "Proxmox sent an unreadable answer")


async def pve_vm_users(node: str, vmid: int, ticket: str) -> Optional[List[Dict[str, Any]]]:
    """Who the QEMU guest agent says is signed in ([{user, domain, login_time}]); None on any error."""
    try:
        async with pve_lookup._client() as c:
            resp = await c.get(f"{_vm_base(node, vmid)}/agent/get-users", cookies={"PVEAuthCookie": ticket})
        if resp.status_code != 200:
            return None
        data = resp.json().get("data")
        rows = data.get("result") if isinstance(data, dict) else data
        if not isinstance(rows, list):
            return None
        out = []
        for r in rows:
            if isinstance(r, dict) and r.get("user"):
                out.append({"user": str(r.get("user"))[:128], "domain": (str(r["domain"])[:128] if r.get("domain") else None),
                            "login_time": r.get("login-time")})
        return out
    except Exception:
        return None


async def probe_rdp(ip: str, port: int = D.DIRECT_PORT, timeout: float = D.PROBE_TIMEOUT_S) -> bool:
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(ip, port), timeout)
    except Exception:
        return False
    try:
        writer.close()
    except Exception:
        pass
    return True


async def guest_ips(node: str, vmid: int, ticket: str, csrf: Optional[str]) -> List[str]:
    try:
        return await pve_lookup.guest_ipv4s(node, vmid, ticket, csrf)
    except HTTPException as e:
        if e.status_code == 401:
            raise _err(401, "bad_ticket", "Invalid or expired sign-in")
        if e.status_code == 403:
            raise _err(403, "needs_proxmox", "VM targets need a Proxmox sign-in.")
        raise _err(502, "proxmox_error", "Proxmox lookup failed")


# ── preflight ────────────────────────────────────────────────────────────────

def _agent_view(agent: Dict[str, Any]) -> Dict[str, Any]:
    caps = agent.get("capabilities") or []
    windows = (agent.get("os") or "") == "windows"
    return {"id": agent["id"], "name": agent.get("name") or agent.get("hostname") or agent["id"],
            "online": bool(agent.get("enabled") and hub.is_online(agent["id"])),
            "version": agent.get("agent_version"), "os_name": agent.get("os_name"),
            "capable": bool(windows and "rdp.tunnel" in caps)}


async def run_agent_job(agent_id: str, action: str, params: Dict[str, Any], who: Optional[str],
                        wait_s: float = D.AGENT_WAIT_S):
    """Start a job and wait; AgentOffline → 409 agent_offline; no answer → cancel + 502; error → 502 agent_error."""
    try:
        job = await hub.start_job(agent_id, action, params, requested_by=who)
    except AgentOffline:
        raise _err(409, "agent_offline", "The agent is offline.")
    await hub.wait(job, wait_s)
    if job.running:
        await hub.cancel(job)
        raise _err(502, "agent_error", f"The agent didn't answer {action} within {int(wait_s)} s.", agent_code="timeout")
    return job


def _job_error(job: Any) -> HTTPException:
    err = job.error or {}
    code = str(err.get("code") or "failed")
    return _err(502, "agent_error", str(err.get("message") or code)[:500], agent_code=code)


async def _rdp_status(agent: Dict[str, Any], who: Optional[str]) -> Optional[Dict[str, Any]]:
    """A fresh rdp.status (never cached); None when the agent is offline."""
    try:
        job = await run_agent_job(agent["id"], "rdp.status", {}, who)
    except HTTPException as e:
        if e.status_code == 409:
            return None
        raise
    if job.status != "ok":
        if (job.error or {}).get("message") in ("agent disconnected", "agent reconnected"):
            return None
        raise _job_error(job)
    return D.normalize_rdp_status(job.result)


async def _fill_agent_route(pre: Dict[str, Any], agent: Dict[str, Any], who: Optional[str]) -> None:
    view = _agent_view(agent)
    pre["agent"] = view
    pre["_agent_windows"] = (agent.get("os") or "") == "windows"
    pre["_agent"] = agent
    if pre["_agent_windows"] and view["online"] and view["capable"]:
        rdp = await _rdp_status(agent, who)
        if rdp is None:
            view["online"] = False
        pre["rdp"] = rdp
    rdp = pre.get("rdp")
    if rdp is not None:
        pre["blocking"] = D.blocking_sessions(rdp.get("sessions") or [])
        pre["can_enable_rdp"] = bool(not rdp.get("enabled") and rdp.get("can_host")
                                     and "rdp.enable" in (agent.get("capabilities") or []))


async def _linked_agent(node: str, vmid: int, ticket: str, store: Any) -> Optional[Dict[str, Any]]:
    """The enabled agent whose MACs match this VM; online + capable ones first."""
    agents = [a for a in await store.list_agents() if a.get("enabled") and a.get("macs")]
    if not agents:
        return None
    vms = await pve_lookup.vm_mac_index(ticket)
    found = []
    for a in agents:
        m = match_vm(a.get("macs") or [], vms)
        if m and str(m.get("node")) == node and int(m.get("vmid") or 0) == vmid:
            found.append(a)
    if not found:
        return None
    found.sort(key=lambda a: (not _agent_view(a)["online"], not _agent_view(a)["capable"], a.get("name") or ""))
    return found[0]


async def build_preflight(target: Dict[str, Any], caller: Dict[str, Any], store: Any) -> Dict[str, Any]:
    """The preflight dict (§16.5.2) plus internal `_` keys (stripped by `public`)."""
    who = caller.get("username")
    ticket = caller.get("_ticket") or ""
    pre: Dict[str, Any] = {"route": "agent", "console_reason": None, "target": None, "agent": None, "rdp": None,
                           "blocking": [], "in_use": None, "direct": None, "cert": None, "can_enable_rdp": False}
    if target["kind"] == "agent":
        agent = await store.get_agent(target["agent_id"])
        if agent is None:
            raise _err(404, "agent_not_found", "Agent not found")
        pre["target"] = {"kind": "agent", "key": D.target_key(target), "name": agent.get("name") or agent.get("hostname"),
                         "agent_id": agent["id"], "hostname": agent.get("hostname")}
        await _fill_agent_route(pre, agent, who)
    else:
        _needs_proxmox(caller)
        node, vmid = target["node"], target["vmid"]
        status = await pve_vm_status(node, vmid, ticket)
        tgt = {"kind": "vm", "key": D.target_key(target), "name": status.get("name") or f"VM {vmid}",
               "node": node, "vmid": vmid}
        pre["target"] = tgt
        qmp = status.get("qmpstatus")
        running = status.get("status") == "running" and (qmp in (None, "running"))
        if not running:
            pre.update(route="console", console_reason="vm_not_running")
        else:
            linked = await _linked_agent(node, vmid, ticket, store)
            view = _agent_view(linked) if linked else None
            agent_route = bool(linked and view["online"] and view["capable"])
            if agent_route:
                await _fill_agent_route(pre, linked, who)
                if pre.get("rdp") is None:  # went offline during the check: fall through to the direct path
                    agent_route = False
                    view = pre["agent"]
                    pre.update(rdp=None, blocking=[], can_enable_rdp=False)
                    pre.pop("_agent", None)
                    pre.pop("_agent_windows", None)
                else:
                    tgt.update(key=f"agent:{linked['id']}", agent_id=linked["id"], hostname=linked.get("hostname"))
                    if pre["rdp"].get("can_host") is False:
                        pre.update(route="console", console_reason="home_edition")
            if not agent_route:
                pre["agent"] = view
                ips = await guest_ips(node, vmid, ticket, caller.get("_csrf"))
                pre["_ips"] = ips
                probe_ips = ips[:D.PROBE_MAX_IPS]
                ok = await asyncio.gather(*(probe_rdp(ip) for ip in probe_ips)) if probe_ips else []
                host = next((ip for ip, good in zip(probe_ips, ok) if good), None)
                pre["direct"] = {"ips": ips, "host": host, "port": D.DIRECT_PORT, "signed_in": None}
                if host is None:
                    pre.update(route="console", console_reason="no_rdp")
                else:
                    pre["route"] = "direct"
                    pre["direct"]["signed_in"] = await pve_vm_users(node, vmid, ticket)
    key = pre["target"]["key"]
    live = sessions.live_for_target(key)
    pre["in_use"] = live.in_use_view() if live else None
    rdp = pre.get("rdp")
    if rdp is not None and live is None:
        # The "ours" mark comes from what the RDP client says about itself (name LPVE-WEB, address 127.0.0.1),
        # which any client can fake. Without a live viewer of ours on this target, no session is ours.
        for s in rdp.get("sessions") or []:
            s["ours"] = False
        pre["blocking"] = D.blocking_sessions(rdp.get("sessions") or [], viewer_live=False)
    try:
        pre["cert"] = pin_out(await get_pin_store().get(key))
    except Exception:
        pre["cert"] = None
    pre["verdict"] = D.verdict(pre)
    return pre


def public(pre: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in pre.items() if not k.startswith("_")}


# ── bodies ───────────────────────────────────────────────────────────────────

class SessionCreate(BaseModel):
    target: Dict[str, Any]
    takeover: bool = False
    ack_unknown_sessions: bool = False  # §16's "Connect anyway": refused when true (user's decision 2026-12-05)


class EnableRdp(BaseModel):
    agent_id: str = Field(..., max_length=64)


class PinTrust(BaseModel):
    target_key: str = Field(..., max_length=160)
    sha256: str = Field(..., max_length=64)


# ── routes ───────────────────────────────────────────────────────────────────

@router.get("/desktop/preflight")
async def preflight(kind: str = Query(""), agent_id: Optional[str] = Query(None), node: Optional[str] = Query(None),
                    vmid: Optional[str] = Query(None), caller=Depends(require_desktop_access),
                    store=Depends(get_agent_store)):
    try:
        target = D.parse_target({"kind": kind, "agent_id": agent_id, "node": node, "vmid": vmid})
    except D.DesktopError as e:
        _raise(e)
    await check_target_permission(caller, target["kind"])
    return public(await build_preflight(target, caller, store))


def _ws_url(request: Request, session_id: str) -> str:
    scheme = "wss" if request.url.scheme == "https" else "ws"
    host = request.headers.get("host") or request.url.netloc
    return f"{scheme}://{host}/ws/desktop/{session_id}"


@router.post("/desktop/sessions", status_code=201)
async def create_session(body: SessionCreate, request: Request, caller=Depends(require_desktop_access),
                         store=Depends(get_agent_store)):
    who = caller.get("username")
    try:
        target = D.parse_target(body.target)
    except D.DesktopError as e:
        _raise(e)
    await check_target_permission(caller, target["kind"])
    if body.ack_unknown_sessions:
        raise _err(400, "bad_target", "ack_unknown_sessions is not accepted: the direct path is refused while anyone "
                                      "is signed in. Install the Local-PVE agent on the VM instead.")
    pre = await build_preflight(target, caller, store)
    if target["kind"] == "vm" and target.get("host"):
        ips = pre.get("_ips")
        if ips is None:
            ips = await guest_ips(target["node"], target["vmid"], caller.get("_ticket") or "", caller.get("_csrf"))
        if target["host"] not in ips:
            raise _err(403, "bad_host", "That address is not one of the VM's guest-agent IPv4s.")
    code = D.verdict(pre, takeover=body.takeover)
    if code != "ok":
        _raise(D.verdict_error(code, pre))

    # From here to create(): no await, so two POSTs can't both pass the one-viewer check.
    key = pre["target"]["key"]
    old = sessions.live_for_target(key)
    if old is not None and not body.takeover:
        _raise(D.verdict_error("in_use", pre | {"in_use": old.in_use_view()}))
    mine = [s for s in sessions.live_for_creator(who) if s is not old]
    if len(mine) >= D.MAX_PER_CALLER:
        raise _err(429, "too_many_sessions", f"You already have {D.MAX_PER_CALLER} remote desktop sessions open.")
    if old is not None:
        sessions.mark_closed(old, "taken_over", f"taken over by {who}")
    tgt = pre["target"]
    route = pre["route"]
    agent = pre.get("_agent") if route == "agent" else None
    if route == "agent":
        host, port = None, (pre.get("rdp") or {}).get("port") or D.DIRECT_PORT
    else:
        host, port = target.get("host") or (pre.get("direct") or {}).get("host"), D.DIRECT_PORT
    s = sessions.create(
        route=route, target=tgt, target_key=key, created_by=who, caller_session=caller.get("session") or "proxmox",
        agent_id=agent["id"] if agent else None, agent_name=(agent.get("name") if agent else None),
        host=host, port=port, node=tgt.get("node"), vmid=tgt.get("vmid"), takeover=old is not None,
        audit_store=store,
    )
    token = sessions.new_connect_token(s)
    if old is not None:
        await sessions.audit_close(old)
        await audit(store, "desktop_takeover", who, {"target_key": key, "old_session_id": old.id,
                                                     "old_user": old.created_by, "new_session_id": s.id},
                    node=s.node, vmid=s.vmid)
    pre["in_use"] = None
    return {"session_id": s.id, "token": token, "ws_url": _ws_url(request, s.id),
            "expires_in": int(D.CONNECT_TOKEN_TTL_S), "route": route, "target": tgt, "preflight": public(pre)}


def _session_or_404(session_id: str):
    s = sessions.get(session_id) if D.valid_session_id(session_id) else None
    if s is None:
        raise _err(404, "session_not_found", "Session not found (records are kept 15 min after they end)")
    return s


@router.get("/desktop/sessions/{session_id}")
async def get_session(session_id: str, caller=Depends(require_desktop_access)):
    return _session_or_404(session_id).to_dict()


def _same_caller(s: Any, caller: Dict[str, Any]) -> bool:
    """Same username, and a local account only continues a local account's session (and Proxmox/offline sign-ins
    only their own)."""
    if not s.created_by or caller.get("username") != s.created_by:
        return False
    return (s.caller_session == "local") == (caller.get("session") == "local")


@router.post("/desktop/sessions/{session_id}/heartbeat")
async def heartbeat(session_id: str, caller=Depends(get_desktop_caller)):
    s = _session_or_404(session_id)
    if not _same_caller(s, caller):
        raise _err(403, "forbidden", "Only the person who opened this session can keep it alive.")
    perm = desktop_permission((s.target or {}).get("kind"))
    if not await caller_can(caller, perm):
        await sessions.close(s, "revoked", "the caller no longer has the remote desktop permission")
        raise _err(403, "forbidden", permission_refusal(perm))
    if s.open:
        import time
        s.last_heartbeat = time.monotonic()
    return {"state": s.state, "reason": s.reason}


@router.delete("/desktop/sessions/{session_id}")
async def delete_session(session_id: str, reason: str = Query("viewer_closed"), caller=Depends(require_desktop_access)):
    if reason not in D.DELETE_REASONS:
        raise _err(400, "bad_target", "reason must be viewer_closed or idle")
    s = _session_or_404(session_id)
    if caller.get("role") != "admin" and not _same_caller(s, caller):
        raise _err(403, "forbidden", "Only an administrator can close someone else's session.")
    await sessions.close(s, reason, None if s.created_by == caller.get("username")
                         else f"closed by {caller.get('username')}")
    return {"state": "closed", "reason": s.reason}


@router.post("/desktop/enable-rdp")
async def enable_rdp(body: EnableRdp, caller=Depends(require_desktop_access), store=Depends(get_agent_store)):
    who = caller.get("username")
    try:
        target = D.parse_target({"kind": "agent", "agent_id": body.agent_id})
    except D.DesktopError as e:
        _raise(e)
    await check_target_permission(caller, "agent")
    if not await caller_can(caller, "agent.system"):  # it changes the machine's RDP settings
        raise _err(403, "forbidden", permission_refusal("agent.system"))
    agent = await store.get_agent(target["agent_id"])
    if agent is None:
        raise _err(404, "agent_not_found", "Agent not found")
    caps = agent.get("capabilities") or []
    # rdp.tunnel too: older agents drop `firewall` and would open 3389 to the network.
    if (agent.get("os") or "") != "windows" or "rdp.enable" not in caps or "rdp.tunnel" not in caps:
        raise _err(400, "not_supported", "Update the agent to 2.6.0 or later on Windows to use Remote Desktop.")
    if not agent.get("enabled") or not hub.is_online(agent["id"]):
        raise _err(409, "agent_offline", "The agent is offline.")
    try:
        params = validate_action("rdp.enable", {"include_current_user": False, "firewall": False}, agent.get("os"), caps)
    except ParamError as e:
        raise _err(400, "not_supported", str(e))
    details = audit_details(agent["id"], "rdp.enable", params)
    try:
        job = await hub.start_job(agent["id"], "rdp.enable", params, requested_by=who)
    except AgentOffline:
        await audit(store, "agent_action", who, details, status="failure", error="agent offline")
        raise _err(409, "agent_offline", "The agent is offline.")
    await audit(store, "agent_action", who, details | {"job_id": job.id})
    await hub.wait(job, D.AGENT_WAIT_S)
    if job.running:
        await hub.cancel(job)
    ok = job.status == "ok"
    err = job.error or {}
    await audit(store, "desktop_enable_rdp", who,
                {"agent_id": agent["id"], "agent_name": agent.get("name"), "firewall": False,
                 "include_current_user": False, "job_id": job.id},
                status="success" if ok else "failure", error=None if ok else str(err.get("code") or job.status))
    if not ok:
        if job.status == "cancelled" and not err.get("code"):
            raise _err(502, "agent_error", "The agent didn't answer within 20 s.", agent_code="timeout")
        raise _job_error(job)
    return D.normalize_rdp_status(job.result)


def _check_key(key: str, caller: Dict[str, Any]) -> None:
    if not D.valid_target_key(key):
        raise _err(400, "bad_target", "target_key must be agent:<uuid> or vm:<node>/<vmid>")
    if key.startswith("vm:"):
        _needs_proxmox(caller)


@router.post("/desktop/pins")
async def trust_pin(body: PinTrust, caller=Depends(require_desktop_access), store=Depends(get_agent_store)):
    key = body.target_key
    _check_key(key, caller)
    await check_target_permission(caller, key)
    if not D.valid_sha256(body.sha256):
        raise _err(400, "bad_target", "sha256 must be 64 hex characters")
    sha = body.sha256.lower()
    seen = sessions.observed_cert(key, sha)
    if seen is None:
        raise _err(409, "cert_not_observed", "The gateway hasn't seen that certificate for this target in the last 10 minutes.")
    pins = get_pin_store()
    try:
        old = await pins.get(key)
        pin = await pins.put(key, sha, seen.get("subject"), caller.get("username"))
    except Exception:
        raise _err(502, "store_error", "The certificate pin store is unavailable")
    sessions.forget_observed(key, sha)
    vm_node = vm_id = None
    if key.startswith("vm:"):
        vm_node, _, v = key[3:].partition("/")
        vm_id = int(v)
    await audit(store, "desktop_cert_trust", caller.get("username"),
                {"target_key": key, "old_sha256": (old or {}).get("sha256"), "new_sha256": sha}, node=vm_node, vmid=vm_id)
    return pin_out(pin, with_key=True)


@router.delete("/desktop/pins")
async def delete_pin(target_key: str = Query(""), caller=Depends(require_desktop_access), store=Depends(get_agent_store)):
    _check_key(target_key, caller)
    await check_target_permission(caller, target_key)
    try:
        deleted = await get_pin_store().delete(target_key)
    except Exception:
        raise _err(502, "store_error", "The certificate pin store is unavailable")
    sessions.forget_observed(target_key)
    await audit(store, "desktop_pin_delete", caller.get("username"), {"target_key": target_key})
    return {"deleted": bool(deleted)}


# ── WebSockets ───────────────────────────────────────────────────────────────

@router.websocket("/ws/desktop/{session_id}")
async def desktop_socket(ws: WebSocket, session_id: str, store=Depends(get_agent_store)):
    await G.handle_browser(ws, session_id, store)


@router.websocket("/ws/agent/tunnel/{session_id}")
async def agent_tunnel_socket(ws: WebSocket, session_id: str, store=Depends(get_agent_store)):
    await G.handle_tunnel(ws, session_id, store)
