"""
Async Proxmox lookups for the agents and SSH routes, all with the caller's own ticket:
- `resolve_caller(ticket)`: live-ticket check + app role (UserAdminService.role_for_ticket),
  cached 60 s per ticket. A bad ticket -> HTTP 401.
- `vm_mac_index(ticket)`: every QEMU VM the caller can see, with its NIC MACs, cached 60 s per
  Proxmox user (for agent <-> VM matching); a failed read is cached only 10 s.
- `vm_ip_index(ticket)`: guest-agent IPv4s of the running VMs (GET only, 4 s per VM), cached 60 s per
  user; the fallback link for agents whose MACs match no VM (routes/agents.py asks only then).
- `guest_ipv4s(node, vmid, ticket, csrf_token)`: the VM's IPv4s from the QEMU guest agent.

App sessions (sign-in without Proxmox: local agent-only accounts, remembered logins while Proxmox
is down; services/app_auth_pure.py): an `LPVE:` token in the ticket slot resolves to its app session
(`session: local|offline`), never reaches Proxmox, and the VM lookups below return nothing for it.
Proxmox-ticket callers carry `session: proxmox`.

Legacy `app_users` sign-ins act through the shared PROXMOX_USER account, so their ticket's own privileges
(operator for app@pve) say nothing about the account. /login records such tickets in `legacy_sessions`
(sha256 only; /auth/renew carries the row over); a recorded ticket resolves to the app account and its
current `app_users` role (`legacy: True`), a deactivated account to 401. Unrecorded shared-account tickets
keep the role of their own privileges.

httpx async (no blocking calls on the event loop); the sync role lookup runs in a thread.
"""
from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import os
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote

import httpx
from fastapi import HTTPException

from Modules.services.agents_pure import vm_config_macs, vm_guest_agent_enabled
from Modules.services.app_auth_pure import is_app_token
from Modules.services.pve_users import display_name, userid_from_ticket

PROXMOX_BASE_URL = (
    f"https://{os.getenv('PROXMOX_HOST', 'pve.home.lab')}:{os.getenv('PROXMOX_PORT', '8006')}/api2/json"
)
CACHE_TTL_S = 60.0
_CACHE_MAX = 1000


def _verify() -> bool:
    return os.getenv("VERIFY_SSL", "false").lower().startswith("t")


def _client(timeout: float = 10.0) -> httpx.AsyncClient:
    return httpx.AsyncClient(verify=_verify(), timeout=timeout)


def _key(ticket: str) -> str:
    return hashlib.sha256((ticket or "").encode()).hexdigest()


def _prune(cache: Dict[str, Tuple[float, Any]]) -> None:
    if len(cache) > _CACHE_MAX:
        now = time.monotonic()
        for k in [k for k, (exp, _) in cache.items() if exp <= now]:
            del cache[k]
        while len(cache) > _CACHE_MAX:
            cache.pop(next(iter(cache)))


# ── caller ───────────────────────────────────────────────────────────────────

_callers: Dict[str, Tuple[float, Dict[str, Any]]] = {}


async def check_ticket(ticket: str) -> None:
    """401 unless the ticket is live (GET /version), or a live app session token."""
    if not ticket:
        raise HTTPException(status_code=401, detail="Missing ticket")
    if is_app_token(ticket):
        await _resolve_app(ticket)
        return
    try:
        async with _client() as c:
            resp = await c.get(f"{PROXMOX_BASE_URL}/version", cookies={"PVEAuthCookie": ticket})
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"Proxmox unreachable: {e}")
    if resp.status_code == 401:
        raise HTTPException(status_code=401, detail="Invalid or expired ticket")
    if resp.status_code != 200:
        raise HTTPException(status_code=502, detail=f"Proxmox returned {resp.status_code}")


def _role_for_ticket(ticket: str) -> str:
    from Modules.services.user_admin_service import UserAdminService
    from main import log_file
    return UserAdminService(log_file=log_file).role_for_ticket(ticket)


async def _resolve_app(ticket: str) -> Dict[str, Any]:
    from Modules.services.app_auth_store import resolve_app_session
    row = await resolve_app_session(ticket)
    if row is None:
        raise HTTPException(status_code=401, detail="Session expired or signed out")
    return {"userid": row.get("userid"), "username": row["username"], "role": row["role"], "session": row["kind"]}


async def resolve_caller(ticket: str) -> Dict[str, Any]:
    """{userid, username, role, session} for a live ticket (cached 60 s) or app session token. Raises 401 / 502."""
    if is_app_token(ticket):
        return await _resolve_app(ticket)
    key = _key(ticket)
    hit = _callers.get(key)
    if hit and hit[0] > time.monotonic():
        return hit[1]
    await check_ticket(ticket)
    userid = userid_from_ticket(ticket)
    legacy = await legacy_caller(ticket, userid)
    if legacy is not None:
        _callers[key] = (time.monotonic() + CACHE_TTL_S, legacy)
        _prune(_callers)
        return legacy
    role = await asyncio.to_thread(_role_for_ticket, ticket)
    caller = {"userid": userid, "username": display_name(userid) if userid else None, "role": role,
              "session": "proxmox"}
    _callers[key] = (time.monotonic() + CACHE_TTL_S, caller)
    _prune(_callers)
    return caller


def forget_caller(ticket: str) -> None:
    _callers.pop(_key(ticket), None)


def service_userid() -> str:
    return os.getenv("PROXMOX_USER", "app@pve")


def legacy_ticket_hash(ticket: str) -> str:
    return _key(ticket)


async def legacy_caller(ticket: str, userid: Optional[str]) -> Optional[Dict[str, Any]]:
    """The legacy app account behind a shared-account ticket, or None (not one, not recorded, or no DB)."""
    if not userid or userid.lower() != service_userid().lower():
        return None
    from Modules.services.app_auth_pure import utcnow
    from Modules.services.app_auth_store import get_app_auth_store
    try:
        row = await get_app_auth_store().get_legacy_session(_key(ticket), utcnow())
    except Exception:
        return None  # DB unreachable: the shared account's own role, as before
    if row is None:
        return None
    if not row["active"] or row["role"] not in ("admin", "operator", "viewer"):
        raise HTTPException(status_code=401, detail="This app account is deactivated; sign in again")
    return {"userid": userid, "username": row["username"], "role": row["role"], "session": "proxmox",
            "legacy": True}


# ── VMs and their MACs ───────────────────────────────────────────────────────

_vm_index: Dict[str, Tuple[float, List[Dict[str, Any]]]] = {}


async def _fetch_vm_macs(ticket: str) -> List[Dict[str, Any]]:
    cookies = {"PVEAuthCookie": ticket}
    async with _client() as c:
        resp = await c.get(f"{PROXMOX_BASE_URL}/cluster/resources", params={"type": "vm"}, cookies=cookies)
        resp.raise_for_status()
        vms = [v for v in (resp.json().get("data") or []) if v.get("type") == "qemu" and not v.get("template")]
        sem = asyncio.Semaphore(8)

        async def one(vm: Dict[str, Any]) -> Optional[Dict[str, Any]]:
            node, vmid = vm.get("node"), vm.get("vmid")
            async with sem:
                try:
                    r = await c.get(f"{PROXMOX_BASE_URL}/nodes/{quote(str(node), safe='')}/qemu/{int(vmid)}/config",
                                    cookies=cookies)
                    r.raise_for_status()
                    cfg = r.json().get("data") or {}
                except (httpx.HTTPError, ValueError, TypeError):
                    return None
            return {"node": node, "vmid": vmid, "name": vm.get("name"), "macs": vm_config_macs(cfg),
                    "status": vm.get("status"), "guest_agent": vm_guest_agent_enabled(cfg)}

        found = await asyncio.gather(*(one(v) for v in vms))
    return [f for f in found if f and f["macs"]]


FAILED_TTL_S = 10.0  # a failed read (Proxmox down, expired ticket) is retried soon, not after a minute


async def vm_mac_index(ticket: str) -> List[Dict[str, Any]]:
    """[{node, vmid, name, macs, status, guest_agent}] for the caller's visible VMs; [] when Proxmox
    can't be read (or for an app session)."""
    if is_app_token(ticket):
        return []
    key = userid_from_ticket(ticket) or _key(ticket)
    hit = _vm_index.get(key)
    if hit and hit[0] > time.monotonic():
        return hit[1]
    ttl = CACHE_TTL_S
    try:
        vms = await _fetch_vm_macs(ticket)
    except (httpx.HTTPError, ValueError):
        vms, ttl = [], FAILED_TTL_S
    _vm_index[key] = (time.monotonic() + ttl, vms)
    _prune(_vm_index)
    return vms


# Guest-agent IPv4s of the running VMs (fallback agent <-> VM link when no MAC matches).
_vm_ips: Dict[str, Tuple[float, List[Dict[str, Any]]]] = {}
GUEST_IP_TIMEOUT_S = 4.0


async def _fetch_vm_ips(ticket: str, vms: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    cookies = {"PVEAuthCookie": ticket}
    wanted = [v for v in vms if v.get("status") == "running" and v.get("guest_agent")]
    if not wanted:
        return []
    sem = asyncio.Semaphore(8)
    async with _client(GUEST_IP_TIMEOUT_S) as c:
        async def one(vm: Dict[str, Any]) -> Optional[Dict[str, Any]]:
            url = (f"{PROXMOX_BASE_URL}/nodes/{quote(str(vm['node']), safe='')}/qemu/{int(vm['vmid'])}"
                   f"/agent/network-get-interfaces")
            async with sem:
                try:
                    r = await c.get(url, cookies=cookies)
                    if r.status_code != 200:
                        return None
                    ips = usable_ipv4s(r.json().get("data"))
                except (httpx.HTTPError, ValueError, TypeError):
                    return None
            return {"node": vm["node"], "vmid": vm["vmid"], "name": vm.get("name"), "ips": ips} if ips else None

        found = await asyncio.gather(*(one(v) for v in wanted))
    return [f for f in found if f]


async def vm_ip_index(ticket: str) -> List[Dict[str, Any]]:
    """[{node, vmid, name, ips}] for the caller's running VMs whose QEMU guest agent answers (GET only),
    cached 60 s per Proxmox user; [] for an app session or when Proxmox can't be read."""
    if is_app_token(ticket):
        return []
    key = userid_from_ticket(ticket) or _key(ticket)
    hit = _vm_ips.get(key)
    if hit and hit[0] > time.monotonic():
        return hit[1]
    try:
        ips = await _fetch_vm_ips(ticket, await vm_mac_index(ticket))
    except (httpx.HTTPError, ValueError):
        ips = []
    _vm_ips[key] = (time.monotonic() + CACHE_TTL_S, ips)
    _prune(_vm_ips)
    return ips


# ── guest-agent IPs ──────────────────────────────────────────────────────────

def usable_ipv4s(interfaces: Any) -> List[str]:
    """IPv4s from a guest agent's network-get-interfaces result, minus loopback and link-local."""
    out: List[str] = []
    if isinstance(interfaces, dict):
        interfaces = interfaces.get("result")
    for iface in interfaces if isinstance(interfaces, list) else []:
        for ip in (iface or {}).get("ip-addresses") or []:
            if ip.get("ip-address-type") != "ipv4":
                continue
            try:
                addr = ipaddress.IPv4Address(str(ip.get("ip-address")))
            except ValueError:
                continue
            if addr.is_loopback or addr.is_link_local or addr.is_unspecified:
                continue
            if str(addr) not in out:
                out.append(str(addr))
    return out


async def guest_ipv4s(node: str, vmid: int, ticket: str, csrf_token: Optional[str]) -> List[str]:
    """The VM's guest-agent IPv4s ([] if the agent isn't running). 401 on a bad ticket, 403 for an app session."""
    if is_app_token(ticket):
        raise HTTPException(status_code=403, detail="This needs a Proxmox sign-in.")
    base = f"{PROXMOX_BASE_URL}/nodes/{quote(str(node), safe='')}/qemu/{int(vmid)}/agent"
    cookies = {"PVEAuthCookie": ticket}
    try:
        async with _client(15.0) as c:
            resp = await c.get(f"{base}/network-get-interfaces", cookies=cookies)
            if resp.status_code not in (200, 401) and csrf_token:
                # Older path, as used by AgentService.
                resp = await c.post(base, data={"command": "network-get-interfaces"}, cookies=cookies,
                                    headers={"CSRFPreventionToken": csrf_token})
    except httpx.HTTPError:
        return []
    if resp.status_code == 401:
        raise HTTPException(status_code=401, detail="Invalid or expired ticket")
    if resp.status_code != 200:
        return []
    try:
        return usable_ipv4s(resp.json().get("data"))
    except ValueError:
        return []
