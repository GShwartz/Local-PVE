"""
Proxmox side of unattended installs: upload/delete the seed CD, type the boot keys (sendkey), serve Debian's
preseed over HTTP, and clean up after a VM is deleted. The pure parts (catalog, answer files, keys) live in
os_catalog.py / autoinstall_pure.py / seed_iso.py.

Seed CDs are uploaded as <AUTOINSTALL_SEED_STORAGE (default local)>:iso/lpve-seed-<vmid>-<token8>.iso and stay
attached (ide3) after the install; VMService.delete_vm removes them once the VM is gone, and every unattended
create sweeps older seeds no VM references any more.
"""
from __future__ import annotations

import os
import re
import socket
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional
from urllib.parse import quote, urlsplit

import httpx
import requests
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
PROXMOX_BASE_URL = "https://pve.home.lab:8006/api2/json"

SEED_PREFIX = "lpve-seed-"
_SEED_NAME = re.compile(r"^lpve-seed-(\d+)-([0-9a-f]{8})\.iso$")
HTTP_SEED_TTL_S = 6 * 3600
ORPHAN_MIN_AGE_S = 3600


def seed_storage() -> str:
    st = (os.getenv("AUTOINSTALL_SEED_STORAGE") or "local").strip()
    return st if re.match(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$", st) else "local"


def seed_file_name(vmid: int, token: str) -> str:
    return f"{SEED_PREFIX}{int(vmid)}-{token[:8]}.iso"


def is_seed_volid(volid: str) -> bool:
    return bool(_SEED_NAME.match((volid or "").split("/", 1)[-1])) and ":iso/" in (volid or "")


# ── Server URL the VM uses for Debian's preseed ─────────────────────────────

def _lan_ip_towards(host: str, port: int = 8006) -> Optional[str]:
    """The local address the OS would use to reach `host` (no packet is sent: UDP connect only)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect((host, port))
            return s.getsockname()[0]
    except OSError:
        return None


def autoinstall_base_url() -> Optional[str]:
    """
    How a new VM reaches this backend: AUTOINSTALL_BASE_URL, else AGENT_SERVER_URL, else
    http://<this machine's address towards Proxmox>:<AUTOINSTALL_PORT | BACKEND_PUBLIC_PORT | 8000>.
    """
    for var in ("AUTOINSTALL_BASE_URL", "AGENT_SERVER_URL"):
        v = (os.getenv(var) or "").strip().rstrip("/")
        if v:
            return v
    host = urlsplit(PROXMOX_BASE_URL).hostname or "pve.home.lab"
    ip = _lan_ip_towards(host) or _lan_ip_towards("1.1.1.1", 53)
    if not ip or ip.startswith("127."):
        return None
    port = (os.getenv("AUTOINSTALL_PORT") or os.getenv("BACKEND_PUBLIC_PORT") or "8000").strip()
    return f"http://{ip}:{port}"


# ── HTTP seed store (Debian preseed) ────────────────────────────────────────

@dataclass
class _HttpSeed:
    files: Dict[str, bytes]
    node: str
    vmid: int
    expires: float
    fetched: List[str] = field(default_factory=list)   # "<file> <client ip> <unix time>"


_http_seeds: Dict[str, _HttpSeed] = {}
_http_lock = threading.Lock()


def register_http_seed(token: str, files: Dict[str, bytes], node: str, vmid: int, ttl_s: float = HTTP_SEED_TTL_S) -> None:
    now = time.time()
    with _http_lock:
        for t in [t for t, s in _http_seeds.items() if s.expires < now]:
            _http_seeds.pop(t, None)
        _http_seeds[token] = _HttpSeed(files=dict(files), node=node, vmid=int(vmid), expires=now + ttl_s)


def get_http_seed(token: str, name: str, client: str = "?") -> Optional[bytes]:
    with _http_lock:
        seed = _http_seeds.get(token)
        if not seed or seed.expires < time.time():
            return None
        data = seed.files.get(name)
        if data is not None:
            seed.fetched.append(f"{name} {client} {int(time.time())}")
        return data


def http_seed_status(token: str) -> Optional[Dict[str, object]]:
    with _http_lock:
        s = _http_seeds.get(token)
        return None if not s else {"node": s.node, "vmid": s.vmid, "expires": s.expires, "fetched": list(s.fetched)}


def drop_http_seeds(node: str, vmid: int) -> int:
    with _http_lock:
        gone = [t for t, s in _http_seeds.items() if s.node == node and s.vmid == int(vmid)]
        for t in gone:
            _http_seeds.pop(t, None)
        return len(gone)


# ── Proxmox calls ────────────────────────────────────────────────────────────

class AutoinstallProxmox:
    """Small Proxmox client bound to one caller's ticket (safe to use from a background thread)."""

    def __init__(self, ticket: str, csrf_token: str, log: Optional[Callable[[str], None]] = None):
        self.ticket = ticket
        self.csrf = csrf_token
        self.session = requests.Session()
        self.session.verify = False
        self.session.cookies.set("PVEAuthCookie", ticket)
        self.headers = {"CSRFPreventionToken": csrf_token}
        self.log = log or (lambda m: None)

    @staticmethod
    def _err(resp) -> str:
        try:
            body = resp.json()
            errs = body.get("errors")
            if isinstance(errs, dict) and errs:
                return "; ".join(f"{k}: {v}" for k, v in errs.items())
            return body.get("message") or resp.reason or resp.text
        except ValueError:
            return resp.text or resp.reason

    def wait_task(self, node: str, upid: str, timeout: float = 600) -> str:
        """'OK' or the task's exit status ('timeout' if it never stopped)."""
        deadline = time.monotonic() + timeout
        url = f"{PROXMOX_BASE_URL}/nodes/{node}/tasks/{quote(upid, safe='')}/status"
        while time.monotonic() < deadline:
            r = self.session.get(url, headers=self.headers, timeout=30)
            if r.ok:
                st = r.json().get("data") or {}
                if st.get("status") == "stopped":
                    return st.get("exitstatus") or "unknown"
            time.sleep(1.5)
        return "timeout"

    def upload_seed(self, node: str, storage: str, filename: str, data: bytes) -> str:
        """Upload a seed ISO; returns its volid once Proxmox has stored it."""
        timeout = httpx.Timeout(connect=10.0, read=120.0, write=120.0, pool=10.0)
        with httpx.Client(verify=False, timeout=timeout) as client:
            r = client.post(f"{PROXMOX_BASE_URL}/nodes/{node}/storage/{storage}/upload",
                            headers=self.headers, cookies={"PVEAuthCookie": self.ticket},
                            data={"content": "iso"}, files={"filename": (filename, data, "application/octet-stream")})
        if r.status_code != 200:
            raise RuntimeError(f"Uploading the seed CD to {storage} failed: {self._err(r)}")
        upid = (r.json() or {}).get("data")
        if isinstance(upid, str) and upid.startswith("UPID:"):
            status = self.wait_task(node, upid, timeout=120)
            if status != "OK":
                raise RuntimeError(f"Storing the seed CD on {storage} failed: {status}")
        return f"{storage}:iso/{filename}"

    def delete_volume(self, node: str, volid: str) -> bool:
        storage = volid.split(":", 1)[0]
        r = self.session.delete(f"{PROXMOX_BASE_URL}/nodes/{node}/storage/{storage}/content/{quote(volid, safe='')}",
                                headers=self.headers, timeout=60)
        if not r.ok:
            self.log(f"Deleting {volid} failed: {self._err(r)}")
            return False
        upid = (r.json() or {}).get("data")
        if isinstance(upid, str) and upid.startswith("UPID:"):
            return self.wait_task(node, upid, timeout=120) == "OK"
        return True

    def vm_status(self, node: str, vmid: int) -> Optional[str]:
        r = self.session.get(f"{PROXMOX_BASE_URL}/nodes/{node}/qemu/{vmid}/status/current", headers=self.headers, timeout=30)
        return (r.json().get("data") or {}).get("status") if r.ok else None

    def start_vm(self, node: str, vmid: int) -> None:
        r = self.session.post(f"{PROXMOX_BASE_URL}/nodes/{node}/qemu/{vmid}/status/start", data={}, headers=self.headers, timeout=30)
        if r.ok and isinstance(r.json().get("data"), str):
            self.wait_task(node, r.json()["data"], timeout=120)

    def sendkey(self, node: str, vmid: int, key: str) -> bool:
        r = self.session.put(f"{PROXMOX_BASE_URL}/nodes/{node}/qemu/{vmid}/sendkey", data={"key": key},
                             headers=self.headers, timeout=15)
        if not r.ok:
            self.log(f"sendkey {key} to VM {vmid} failed: {self._err(r)}")
        return r.ok

    def type_keys(self, node: str, vmid: int, keys: List[str], gap_s: float = 0.04) -> int:
        """Send a key sequence; 'wait:N' pauses N seconds. Returns how many keys were accepted."""
        sent = 0
        for k in keys:
            if k.startswith("wait:"):
                time.sleep(float(k.split(":", 1)[1]))
                continue
            if self.sendkey(node, vmid, k):
                sent += 1
            else:
                return sent      # stop on the first refusal rather than typing half a command
            time.sleep(gap_s)
        return sent

    def seed_volumes(self, node: str, storage: str) -> List[Dict[str, object]]:
        r = self.session.get(f"{PROXMOX_BASE_URL}/nodes/{node}/storage/{storage}/content",
                             params={"content": "iso"}, headers=self.headers, timeout=30)
        if not r.ok:
            return []
        return [c for c in (r.json().get("data") or []) if is_seed_volid(c.get("volid", ""))]

    def referenced_isos(self, node: str) -> Optional[set]:
        """Every ISO volid any VM on the node uses, or None if the list is incomplete (then nothing is swept)."""
        r = self.session.get(f"{PROXMOX_BASE_URL}/nodes/{node}/qemu", headers=self.headers, timeout=30)
        if not r.ok:
            return None
        used = set()
        for vm in r.json().get("data") or []:
            c = self.session.get(f"{PROXMOX_BASE_URL}/nodes/{node}/qemu/{vm.get('vmid')}/config", headers=self.headers, timeout=30)
            if not c.ok:
                return None
            for v in (c.json().get("data") or {}).values():
                if isinstance(v, str) and ":iso/" in v:
                    used.add(v.split(",", 1)[0])
        return used

    def sweep_orphan_seeds(self, node: str, storage: Optional[str] = None, min_age_s: float = ORPHAN_MIN_AGE_S) -> List[str]:
        """Delete seed CDs older than `min_age_s` that no VM on the node references."""
        storage = storage or seed_storage()
        seeds = self.seed_volumes(node, storage)
        if not seeds:
            return []
        used = self.referenced_isos(node)
        if used is None:
            return []
        now = time.time()
        removed = []
        for s in seeds:
            volid = str(s.get("volid"))
            if volid in used or now - float(s.get("ctime") or now) < min_age_s:
                continue
            if self.delete_volume(node, volid):
                removed.append(volid)
        if removed:
            self.log(f"Removed orphaned seed CDs: {', '.join(removed)}")
        return removed


def _thread(name: str, fn: Callable[[], None], log: Callable[[str], None]) -> threading.Thread:
    def run():
        try:
            fn()
        except Exception as e:  # a background helper must never take the server down
            log(f"{name} failed: {e!r}")
    t = threading.Thread(target=run, name=name, daemon=True)
    t.start()
    return t


def start_install_driver(node: str, vmid: int, create_upid: str, boot_keys: List[str], boot_wait_s: float,
                         ticket: str, csrf_token: str, log: Callable[[str], None]) -> threading.Thread:
    """
    Background: wait for the create task (which also starts the VM), make sure the VM runs, wait for the boot
    menu, type the boot keys; then sweep orphaned seed CDs.
    """
    def work():
        px = AutoinstallProxmox(ticket, csrf_token, log)
        status = px.wait_task(node, create_upid, timeout=600)
        if status != "OK":
            log(f"VM {vmid}: create task ended with {status}; no boot keys typed")
            return
        for _ in range(30):
            if px.vm_status(node, vmid) == "running":
                break
            px.start_vm(node, vmid)
            time.sleep(1)
        else:
            log(f"VM {vmid}: not running; no boot keys typed")
            return
        if boot_keys:
            time.sleep(max(0.0, boot_wait_s))
            sent = px.type_keys(node, vmid, boot_keys)
            log(f"VM {vmid}: typed {sent} boot key(s) for the unattended install")
        try:
            px.sweep_orphan_seeds(node)
        except Exception as e:
            log(f"Seed sweep on {node} failed: {e!r}")

    return _thread(f"lpve-autoinstall-{vmid}", work, log)


def cleanup_after_delete(node: str, vmid: int, seed_volids: List[str], delete_upid: Optional[str],
                         ticket: str, csrf_token: str, log: Callable[[str], None]) -> Optional[threading.Thread]:
    """Background: once the VM is destroyed, delete its seed CD(s) and forget its HTTP seeds."""
    drop_http_seeds(node, vmid)
    if not seed_volids:
        return None

    def work():
        px = AutoinstallProxmox(ticket, csrf_token, log)
        if delete_upid:
            status = px.wait_task(node, delete_upid, timeout=600)
            if status != "OK":
                log(f"VM {vmid}: delete task ended with {status}; seed CD(s) kept: {', '.join(seed_volids)}")
                return
        for volid in seed_volids:
            ok = px.delete_volume(node, volid)
            log(f"VM {vmid}: seed CD {volid} {'removed' if ok else 'NOT removed'}")

    return _thread(f"lpve-seed-cleanup-{vmid}", work, log)
