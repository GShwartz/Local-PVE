"""
LXC containers on the dashboard: pure helpers behind routes/lxc.py (list, details, power, snapshots).
No I/O: imported by the offline checks (.claude/scripts/check_containers.py).

- shape_container(item, config, interfaces, node)  one dashboard row from /nodes/{n}/lxc + config + interfaces
- live_ips(interfaces)                             IPv4/IPv6 addresses from /lxc/{id}/interfaces (both formats)
- parse_net(value) / config_ips(config)            a netN string → dict; static addresses from the config
- config_summary(config)                           the expanded row's Summary/Network data
- snapshots(raw)                                   /lxc/{id}/snapshot without the "current" pseudo-entry
- snapshot_name(name)                              validate a new snapshot's name (Proxmox's rule)
"""
from __future__ import annotations

import ipaddress
import re
from typing import Any, Dict, Iterable, List, Optional

POWER_ACTIONS = ("start", "shutdown", "stop", "reboot")

_SNAP_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{1,39}$")
_SIZE_RE = re.compile(r"(?:^|,)size=(\d+(?:\.\d+)?)([KMGT]?)(?:,|$)")
_UNIT = {"": 1, "K": 1024, "M": 1024 ** 2, "G": 1024 ** 3, "T": 1024 ** 4}

OS_LABELS = {
    "debian": "Debian", "ubuntu": "Ubuntu", "alpine": "Alpine", "archlinux": "Arch Linux", "centos": "CentOS",
    "fedora": "Fedora", "opensuse": "openSUSE", "gentoo": "Gentoo", "nixos": "NixOS", "devuan": "Devuan",
    "unmanaged": "Unmanaged",
}


class LxcInputError(ValueError):
    """A bad value from the client (→ 400)."""


def _int(v: Any, default: int = 0) -> int:
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return default


def _float(v: Any) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def os_label(ostype: Optional[str]) -> str:
    t = (ostype or "").strip().lower()
    return OS_LABELS.get(t, t.capitalize() if t else "Linux")


def _usable(addr: str) -> bool:
    """Addresses worth showing: no loopback, link-local or unspecified."""
    try:
        ip = ipaddress.ip_address(addr.split("/", 1)[0].split("%", 1)[0])
    except ValueError:
        return False
    return not (ip.is_loopback or ip.is_link_local or ip.is_unspecified)


# Bridges and veths that a container runtime inside the container makes (Docker's docker0 = 172.17.0.1, Podman's
# podman0 / cni-podman0 = 10.88.0.1, compose networks br-<id>, libvirt, LXC): their addresses aren't the
# container's, and nobody outside can reach them.
_INNER_IFACE = re.compile(r"^(?:lo|docker\d*|podman\d*|cni-podman\d*|cni\d+|veth\w*|br-[0-9a-f]{6,}|virbr\d*|lxcbr\d*)$")


def live_ips(interfaces: Any) -> Dict[str, List[str]]:
    """{'ipv4': [...], 'ipv6': [...]} from /nodes/{n}/lxc/{id}/interfaces. Older Proxmox answers
    `inet`/`inet6` strings per interface; newer ones also an `ip-addresses` list. `lo` and the bridges of a
    container runtime inside (docker0, podman0, veth…) are skipped."""
    v4: List[str] = []
    v6: List[str] = []
    for itf in interfaces if isinstance(interfaces, list) else []:
        if not isinstance(itf, dict) or _INNER_IFACE.match(str(itf.get("name") or "")):
            continue
        found: List[str] = []
        for key in ("inet", "inet6"):
            val = itf.get(key)
            if isinstance(val, str):
                found += [p.strip() for p in val.replace(",", " ").split() if p.strip()]
            elif isinstance(val, list):
                found += [str(p) for p in val]
        for a in itf.get("ip-addresses") or []:
            if isinstance(a, dict) and a.get("ip-address"):
                found.append(str(a["ip-address"]))
        for raw in found:
            addr = raw.split("/", 1)[0]
            if not _usable(addr):
                continue
            target = v6 if ":" in addr else v4
            if addr not in target:
                target.append(addr)
    return {"ipv4": v4, "ipv6": v6}


def parse_net(value: Any) -> Dict[str, Any]:
    """'name=eth0,bridge=vmbr0,firewall=1,hwaddr=..,ip=dhcp,ip6=auto,tag=20,type=veth' → dict."""
    out: Dict[str, Any] = {}
    for part in str(value or "").split(","):
        if "=" in part:
            k, v = part.split("=", 1)
            out[k.strip()] = v.strip()
    net: Dict[str, Any] = {
        "name": out.get("name", ""),
        "bridge": out.get("bridge", ""),
        "hwaddr": out.get("hwaddr", ""),
        "ip": out.get("ip", ""),
        "gw": out.get("gw", ""),
        "ip6": out.get("ip6", ""),
        "gw6": out.get("gw6", ""),
        "tag": _int(out["tag"]) if out.get("tag") else None,
        "firewall": out.get("firewall") == "1",
        "rate": out.get("rate") or None,
    }
    return net


def _nets(config: Dict[str, Any]) -> List[Dict[str, Any]]:
    keys = sorted((k for k in config if re.fullmatch(r"net\d+", k)), key=lambda k: int(k[3:]))
    return [{"key": k, **parse_net(config[k])} for k in keys]


def config_ips(config: Dict[str, Any]) -> Dict[str, List[str]]:
    """Static addresses written in the config (a fallback when the container's interfaces can't be read)."""
    v4: List[str] = []
    v6: List[str] = []
    for n in _nets(config or {}):
        for val, target in ((n["ip"], v4), (n["ip6"], v6)):
            addr = val.split("/", 1)[0]
            if addr and addr not in ("dhcp", "manual", "auto") and _usable(addr) and addr not in target:
                target.append(addr)
    return {"ipv4": v4, "ipv6": v6}


def size_bytes(volume: Any) -> Optional[int]:
    m = _SIZE_RE.search(str(volume or ""))
    if not m:
        return None
    return int(float(m.group(1)) * _UNIT[m.group(2)])


def _volume(key: str, value: Any) -> Dict[str, Any]:
    s = str(value or "")
    vol = s.split(",", 1)[0]
    mp = re.search(r"(?:^|,)mp=([^,]+)", s)
    return {"key": key, "volume": vol, "storage": vol.split(":", 1)[0] if ":" in vol else "",
            "size": size_bytes(s), "mountpoint": "/" if key == "rootfs" else (mp.group(1) if mp else "")}


def _features(value: Any) -> Dict[str, bool]:
    out: Dict[str, bool] = {}
    for part in str(value or "").split(","):
        if "=" in part:
            k, v = part.split("=", 1)
            out[k.strip()] = v.strip() == "1"
    return out


def config_summary(config: Dict[str, Any]) -> Dict[str, Any]:
    """The expanded row's data: resources, disks, network, security, options (no secrets: the config has none)."""
    c = config or {}
    disks = [_volume("rootfs", c["rootfs"])] if c.get("rootfs") else []
    mps = sorted((k for k in c if re.fullmatch(r"mp\d+", k)), key=lambda k: int(k[2:]))
    disks += [_volume(k, c[k]) for k in mps]
    return {
        "hostname": c.get("hostname", ""),
        "ostype": c.get("ostype", ""),
        "os": os_label(c.get("ostype")),
        "arch": c.get("arch", ""),
        "cores": _int(c.get("cores"), 0) or None,   # unset = all of the node's cores
        "cpulimit": _float(c.get("cpulimit")) or None,
        "memory": _int(c.get("memory"), 512),
        "swap": _int(c.get("swap"), 512),
        "disks": disks,
        "nets": _nets(c),
        "unprivileged": str(c.get("unprivileged", "0")) == "1",
        "features": _features(c.get("features")),
        "onboot": str(c.get("onboot", "0")) == "1",
        "startup": c.get("startup") or None,
        "nameserver": c.get("nameserver") or None,
        "searchdomain": c.get("searchdomain") or None,
        "description": c.get("description") or "",
        "tags": [t for t in re.split(r"[;, ]+", c.get("tags") or "") if t],
        "lock": c.get("lock") or None,
        "template": str(c.get("template", "0")) == "1",
        "digest": c.get("digest") or None,
    }


def shape_container(item: Dict[str, Any], config: Optional[Dict[str, Any]], interfaces: Any, node: str) -> Dict[str, Any]:
    """One dashboard row. `item` is an entry of GET /nodes/{n}/lxc (it already carries the live usage);
    `config` and `interfaces` may be None when those reads failed."""
    vmid = _int(item.get("vmid"))
    cfg = config or {}
    status = str(item.get("status") or "unknown")
    running = status == "running"
    ips = live_ips(interfaces) if running and interfaces is not None else {"ipv4": [], "ipv6": []}
    if not ips["ipv4"] and not ips["ipv6"]:
        ips = config_ips(cfg)
    tags_src = item.get("tags") if item.get("tags") is not None else cfg.get("tags")
    return {
        "vmid": vmid,
        "name": item.get("name") or cfg.get("hostname") or f"CT {vmid}",
        "node": node,
        "status": status,
        "lock": item.get("lock") or cfg.get("lock") or None,
        "template": str(item.get("template", cfg.get("template", 0))) == "1",
        "cpus": _int(item.get("cpus"), 0) or _int(cfg.get("cores"), 0),
        "cpu": round(_float(item.get("cpu")), 4) if running else 0.0,
        "mem": _int(item.get("mem")) if running else 0,
        "maxmem": _int(item.get("maxmem")) or _int(cfg.get("memory"), 512) * 1024 ** 2,
        "swap": _int(item.get("swap")) if running else 0,
        "maxswap": _int(item.get("maxswap")),
        "disk": _int(item.get("disk")),
        "maxdisk": _int(item.get("maxdisk")) or (size_bytes(cfg.get("rootfs")) or 0),
        "uptime": _int(item.get("uptime")) if running else 0,
        "ostype": cfg.get("ostype") or "",
        "os": os_label(cfg.get("ostype")),
        "unprivileged": str(cfg.get("unprivileged", "0")) == "1",
        "onboot": str(cfg.get("onboot", "0")) == "1",
        "tags": [t for t in re.split(r"[;, ]+", str(tags_src or "")) if t],
        "ips": ips["ipv4"],
        "ips6": ips["ipv6"],
    }


def sort_rows(rows: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return sorted(rows, key=lambda r: r.get("vmid", 0))


def snapshots(raw: Any) -> List[Dict[str, Any]]:
    """GET /lxc/{id}/snapshot → newest first, without the 'current' entry (the running state)."""
    out = []
    for s in raw if isinstance(raw, list) else []:
        if not isinstance(s, dict) or s.get("name") in (None, "current"):
            continue
        out.append({"name": str(s["name"]), "description": (s.get("description") or "").strip(),
                    "snaptime": _int(s.get("snaptime")) or None, "parent": s.get("parent") or None})
    return sorted(out, key=lambda s: s["snaptime"] or 0, reverse=True)


def snapshot_name(name: Any) -> str:
    n = str(name or "").strip()
    if not _SNAP_RE.match(n):
        raise LxcInputError("Snapshot names start with a letter and use 2 to 40 letters, digits, - or _.")
    return n


def snapshot_description(text: Any) -> str:
    t = str(text or "").strip()
    if len(t) > 1000:
        raise LxcInputError("The description is too long (1000 characters at most).")
    return t


def power_action(action: Any) -> str:
    a = str(action or "")
    if a not in POWER_ACTIONS:
        raise LxcInputError(f"Unknown action “{a[:20]}”: use start, shutdown, stop or reboot.")
    return a
