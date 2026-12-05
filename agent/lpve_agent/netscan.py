"""Network device scan (Phase 3): find devices on the agent's local subnet and their IP + MAC.

Pings the /24 around the agent's primary IPv4 (concurrently, short timeout) to populate the ARP cache, then reads
the neighbor/ARP table and returns one entry per device. Cross-platform (ping + ARP exist on Windows and Linux).
Bounded to a /24 (254 hosts) so it can't fan out across a large network.
"""

from __future__ import annotations

import ipaddress
import logging
import re
import socket
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from typing import Any

log = logging.getLogger(__name__)

IS_WINDOWS = sys.platform == "win32"
IS_MACOS = sys.platform == "darwin"
CREATE_NO_WINDOW = 0x08000000 if IS_WINDOWS else 0
MAX_HOSTS = 254
PING_WORKERS = 64


def primary_ipv4() -> str | None:
    """The agent's primary IPv4 (the source address on the default route). No packet is sent."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        ip = s.getsockname()[0]
    except OSError:
        try:
            ip = socket.gethostbyname(socket.gethostname())
        except OSError:
            return None
    finally:
        s.close()
    return ip if not ip.startswith("127.") else None


def subnet_for(ip: str) -> ipaddress.IPv4Network:
    """The /24 containing ``ip``."""
    return ipaddress.ip_network(f"{ip}/24", strict=False)


def ping_argv(ip: str, timeout_ms: int = 500, *, windows: bool = IS_WINDOWS, macos: bool = IS_MACOS) -> list[str]:
    if windows:
        return ["ping", "-n", "1", "-w", str(timeout_ms), ip]
    if macos:  # BSD ping: -W is in milliseconds there (seconds on Linux)
        return ["/sbin/ping", "-n", "-c", "1", "-W", str(timeout_ms), ip]
    return ["ping", "-c", "1", "-W", str(max(1, round(timeout_ms / 1000))), ip]


def ping(ip: str, timeout_ms: int = 500) -> bool:
    if IS_WINDOWS or IS_MACOS:
        cmd = ping_argv(ip, timeout_ms)
    else:
        secs = max(1, round(timeout_ms / 1000))
        cmd = ["ping", "-c", "1", "-W", str(secs), ip]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=timeout_ms / 1000 + 2, creationflags=CREATE_NO_WINDOW)
        return proc.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


_MAC_RE = re.compile(r"([0-9a-fA-F]{2}[:-]){5}[0-9a-fA-F]{2}")


def normalize_mac(mac: str) -> str:
    return mac.replace("-", ":").lower()


def neighbor_table() -> dict[str, str]:
    """{ip: mac} from the OS ARP/neighbor table."""
    out: dict[str, str] = {}
    if IS_MACOS:  # no `ip`; BSD arp prints MACs without leading zeros ("0:11:22:3:44:55")
        from .macos_pure import ARP, parse_arp_bsd

        try:
            proc = subprocess.run([ARP, "-an"], capture_output=True, text=True, timeout=15)
        except (OSError, subprocess.SubprocessError):
            return out
        return parse_arp_bsd(proc.stdout)
    cmd = ["arp", "-a"] if IS_WINDOWS else ["ip", "neigh", "show"]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=15, creationflags=CREATE_NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        if not IS_WINDOWS:
            try:
                proc = subprocess.run(["arp", "-n"], capture_output=True, text=True, timeout=15)
            except (OSError, subprocess.SubprocessError):
                return out
        else:
            return out
    for line in proc.stdout.splitlines():
        ip_m = re.search(r"(\d{1,3}\.){3}\d{1,3}", line)
        mac_m = _MAC_RE.search(line)
        if ip_m and mac_m:
            mac = normalize_mac(mac_m.group(0))
            if mac not in ("00:00:00:00:00:00", "ff:ff:ff:ff:ff:ff"):
                out[ip_m.group(0)] = mac
    return out


def own_mac(ip: str) -> str | None:
    """MAC of the local interface holding ``ip`` (the agent's own entry is never in its ARP table)."""
    try:
        import psutil

        link = getattr(psutil, "AF_LINK", -1)
        for addrs in psutil.net_if_addrs().values():
            if any(a.family == socket.AF_INET and a.address == ip for a in addrs):
                for a in addrs:
                    if a.family == link and _MAC_RE.fullmatch(a.address or ""):
                        return normalize_mac(a.address)
    except Exception:  # psutil missing or the interface query failed: leave the MAC unknown
        pass
    return None


def reverse_dns(ip: str) -> str | None:
    # No socket.setdefaulttimeout here: it is process-wide (it would hit the agent's other sockets while a scan
    # runs) and gethostbyaddr ignores it anyway.
    try:
        return socket.gethostbyaddr(ip)[0]
    except (OSError, socket.herror):
        return None


def scan(resolve_names: bool = False) -> dict[str, Any]:
    ip = primary_ipv4()
    if ip is None:
        return {"subnet": None, "self_ip": None, "scanned": 0, "devices": []}
    net = subnet_for(ip)
    hosts = [str(h) for h in net.hosts()][:MAX_HOSTS]
    reachable: set[str] = set()
    with ThreadPoolExecutor(max_workers=PING_WORKERS) as pool:
        for host, ok in zip(hosts, pool.map(ping, hosts)):
            if ok:
                reachable.add(host)
    arp = neighbor_table()
    ips = sorted(set(hosts) & (reachable | set(arp)), key=lambda a: tuple(int(x) for x in a.split(".")))
    devices = []
    names: dict[str, str | None] = {}
    if resolve_names:
        with ThreadPoolExecutor(max_workers=32) as pool:
            names = dict(zip(ips, pool.map(reverse_dns, ips)))
    self_mac = own_mac(ip) if ip in ips and ip not in arp else None
    for d in ips:
        devices.append({"ip": d, "mac": arp.get(d) or (self_mac if d == ip else None), "reachable": d in reachable,
                        "hostname": names.get(d), "is_self": d == ip})
    return {"subnet": str(net), "self_ip": ip, "scanned": len(hosts), "devices": devices, "count": len(devices)}
