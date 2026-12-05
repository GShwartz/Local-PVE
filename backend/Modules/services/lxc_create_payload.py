"""
Pure helpers for Create LXC Container: turn an LxcCreateRequest into the form data for Proxmox
`POST /nodes/{node}/lxc`, describe template file names, and shape the template catalog (pveam / aplinfo).

Nothing here talks to Proxmox, so it is checked offline (.claude/scripts/check_lxc_payload.py). Invalid input
raises LxcPayloadError, which the service turns into HTTP 400.
"""
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional
import ipaddress
import re

from Modules.models import LxcCreateRequest, LxcNic


class LxcPayloadError(ValueError):
    """The request cannot be turned into a valid Proxmox payload (maps to HTTP 400)."""


# ── Limits (the form shows the same ones) ────────────────────────────────────

LIMITS: Dict[str, tuple] = {
    "cores": (1, 128),
    "memory": (64, 1_048_576),     # MiB
    "swap": (0, 1_048_576),        # MiB
    "disk_size": (1, 16_384),      # GB
    "nics": (1, 8),
    "password": (8, 128),          # Proxmox needs 5; the app asks for 8 like Deploy App
}

# Proxmox ids: storage `[a-z][a-z0-9\-_.]*[a-z0-9]`, bridges like vmbr0 / vmbr0.10 / br-lan.
_STORAGE = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]{0,62}$")
_BRIDGE = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]{0,14}$")
# A DNS label, like Proxmox's own hostname check for containers (no dots: the search domain adds the rest).
_HOSTNAME = re.compile(r"^(?=.{1,63}$)[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?$")
_TEMPLATE_FILE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.+-]*\.tar\.(?:zst|xz|gz|bz2)$")
_TEMPLATE_VOLID = re.compile(r"^([A-Za-z][A-Za-z0-9_.-]{0,62}):vztmpl/([^/\\,;=\s]+)$")
_DOMAIN = re.compile(r"^(?=.{1,253}$)[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*$")
_SSH_KEY = re.compile(
    r"^(?:ssh-(?:rsa|ed25519|dss)|ecdsa-sha2-nistp(?:256|384|521)|sk-(?:ssh-ed25519|ecdsa-sha2-nistp256)@openssh\.com)"
    r" [A-Za-z0-9+/]+={0,3}(?: [^\r\n]*)?$"
)

IPV4_MODES = ("dhcp", "static", "none")
IPV6_MODES = ("auto", "dhcp", "static", "none")
SECRET_KEYS = ("password", "ssh-public-keys")


def _range(name: str, value: int, label: str, unit: str = "") -> int:
    lo, hi = LIMITS[name]
    if not isinstance(value, int) or isinstance(value, bool) or not lo <= value <= hi:
        raise LxcPayloadError(f"{label} must be between {lo:,} and {hi:,}{unit}.")
    return value


def template_volid(value: str) -> str:
    """A template volid `<storage>:vztmpl/<file>.tar.*`; raises on anything else."""
    m = _TEMPLATE_VOLID.match((value or "").strip())
    if not m or not _TEMPLATE_FILE.match(m.group(2)):
        raise LxcPayloadError("Pick a container template (a <storage>:vztmpl/<file>.tar.zst|xz|gz file).")
    return m.group(0)


def storage_id(value: str, what: str = "Storage") -> str:
    v = (value or "").strip()
    if not _STORAGE.match(v):
        raise LxcPayloadError(f"{what} '{value}' is not a valid Proxmox storage id.")
    return v


def template_file(value: str) -> str:
    v = (value or "").strip()
    if not _TEMPLATE_FILE.match(v):
        raise LxcPayloadError("That is not a container template file name.")
    return v


def ssh_keys(text: Optional[str]) -> List[str]:
    """The OpenSSH public keys in `text`, one per non-empty line; raises on a line that isn't one."""
    keys = []
    for n, line in enumerate((text or "").splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        if not _SSH_KEY.match(line):
            raise LxcPayloadError(f"SSH key line {n} is not an OpenSSH public key (ssh-ed25519 AAAA… comment).")
        keys.append(line)
    return keys


def _password(pw: Optional[str]) -> Optional[str]:
    if not pw:
        return None
    lo, hi = LIMITS["password"]
    if not lo <= len(pw) <= hi:
        raise LxcPayloadError(f"The root password needs {lo} to {hi} characters.")
    if any(ord(c) < 32 or ord(c) == 127 for c in pw):
        raise LxcPayloadError("The root password can't contain control characters or line breaks.")
    return pw


def _static(cidr: Optional[str], gw: Optional[str], version: int, eth: str) -> Dict[str, str]:
    fam = "IPv4" if version == 4 else "IPv6"
    text = (cidr or "").strip()
    if "/" not in text:
        raise LxcPayloadError(f"{eth}: give the static {fam} address with its prefix, e.g. "
                              f"{'10.0.0.50/24' if version == 4 else 'fd00::50/64'}.")
    try:
        iface = ipaddress.ip_interface(text)
    except ValueError:
        raise LxcPayloadError(f"{eth}: '{text}' is not a valid {fam} address with a prefix.")
    if iface.version != version:
        raise LxcPayloadError(f"{eth}: '{text}' is not an {fam} address.")
    net = iface.network
    if net.prefixlen < net.max_prefixlen - 1 and iface.ip in (net.network_address, net.broadcast_address) and version == 4:
        raise LxcPayloadError(f"{eth}: {iface.ip} is the network or broadcast address of {net}.")
    out = {"addr": str(iface)}
    g = (gw or "").strip()
    if g:
        try:
            gip = ipaddress.ip_address(g)
        except ValueError:
            raise LxcPayloadError(f"{eth}: gateway '{g}' is not a valid {fam} address.")
        if gip.version != version:
            raise LxcPayloadError(f"{eth}: gateway '{g}' is not an {fam} address.")
        if gip == iface.ip:
            raise LxcPayloadError(f"{eth}: the gateway can't be the container's own address.")
        if gip not in net and not (version == 6 and gip.is_link_local):
            raise LxcPayloadError(f"{eth}: gateway {gip} is outside {net}.")
        out["gw"] = str(gip)
    return out


def net_value(nic: LxcNic, index: int) -> str:
    """The Proxmox `netN` string for one interface, e.g. `name=eth0,bridge=vmbr0,firewall=1,ip=dhcp,ip6=auto`."""
    eth = f"eth{index}"
    bridge = (nic.bridge or "").strip()
    if not _BRIDGE.match(bridge):
        raise LxcPayloadError(f"{eth}: '{nic.bridge}' is not a valid bridge name.")
    parts = [f"name={eth}", f"bridge={bridge}", f"firewall={1 if nic.firewall else 0}"]

    v4 = (nic.ipv4 or "dhcp").strip().lower()
    if v4 not in IPV4_MODES:
        raise LxcPayloadError(f"{eth}: IPv4 must be one of {', '.join(IPV4_MODES)}.")
    if v4 == "static":
        s = _static(nic.ipv4_cidr, nic.gateway, 4, eth)
        parts.append(f"ip={s['addr']}")
        if "gw" in s:
            parts.append(f"gw={s['gw']}")
    else:
        parts.append("ip=dhcp" if v4 == "dhcp" else "ip=manual")

    v6 = (nic.ipv6 or "auto").strip().lower()
    if v6 not in IPV6_MODES:
        raise LxcPayloadError(f"{eth}: IPv6 must be one of {', '.join(IPV6_MODES)}.")
    if v6 == "static":
        s = _static(nic.ipv6_cidr, nic.gateway6, 6, eth)
        parts.append(f"ip6={s['addr']}")
        if "gw" in s:
            parts.append(f"gw6={s['gw']}")
    else:
        parts.append({"auto": "ip6=auto", "dhcp": "ip6=dhcp", "none": "ip6=manual"}[v6])

    if nic.vlan is not None:
        if isinstance(nic.vlan, bool) or not 1 <= int(nic.vlan) <= 4094:
            raise LxcPayloadError(f"{eth}: the VLAN tag must be between 1 and 4094.")
        parts.append(f"tag={int(nic.vlan)}")
    return ",".join(parts)


def _nameservers(text: Optional[str]) -> Optional[str]:
    items = (text or "").replace(",", " ").split()
    if not items:
        return None
    if len(items) > 3:
        raise LxcPayloadError("Give at most 3 DNS servers.")
    for item in items:
        try:
            ipaddress.ip_address(item)
        except ValueError:
            raise LxcPayloadError(f"DNS server '{item}' is not an IP address.")
    return " ".join(items)


@dataclass
class LxcPlan:
    data: Dict[str, Any]   # the form data for POST /nodes/{node}/lxc
    summary: Dict[str, Any]  # what the audit log records (no secrets)


def build_lxc_payload(req: LxcCreateRequest, vmid: int) -> LxcPlan:
    """Validate the request and build the Proxmox payload. `vmid` 0 = validate only."""
    hostname = (req.hostname or "").strip()
    if not _HOSTNAME.match(hostname):
        raise LxcPayloadError("The hostname may use letters, digits and '-' (not at the start or end), up to 63 characters.")
    template = template_volid(req.template)
    cores = _range("cores", req.cores, "CPU cores")
    memory = _range("memory", req.memory, "Memory", " MiB")
    swap = _range("swap", req.swap, "Swap", " MiB")
    disk = _range("disk_size", req.disk_size, "The root disk", " GB")
    storage = storage_id(req.storage, "Root disk storage")

    nics = list(req.nics) or [LxcNic()]
    lo, hi = LIMITS["nics"]
    if not lo <= len(nics) <= hi:
        raise LxcPayloadError(f"A container can have {lo} to {hi} network interfaces here.")
    nets = {f"net{i}": net_value(n, i) for i, n in enumerate(nics)}

    password = _password(req.password)
    keys = ssh_keys(req.ssh_keys)
    if not password and not keys:
        raise LxcPayloadError("Set a root password or an SSH key, or nobody can sign in to the container.")
    if req.keyctl and not req.unprivileged:
        raise LxcPayloadError("keyctl is only for unprivileged containers.")

    features = [f for f, on in (("nesting=1", req.nesting), ("keyctl=1", req.keyctl)) if on]
    nameserver = _nameservers(req.nameserver)
    search = (req.searchdomain or "").strip()
    if search and not _DOMAIN.match(search):
        raise LxcPayloadError(f"'{search}' is not a valid DNS search domain.")

    data: Dict[str, Any] = {
        "vmid": vmid,
        "ostemplate": template,
        "hostname": hostname,
        "cores": cores,
        "memory": memory,
        "swap": swap,
        "rootfs": f"{storage}:{disk}",
        "unprivileged": 1 if req.unprivileged else 0,
        "start": 1 if req.start else 0,
        "onboot": 1 if req.onboot else 0,
        **nets,
    }
    if features:
        data["features"] = ",".join(features)
    if password:
        data["password"] = password
    if keys:
        data["ssh-public-keys"] = "\n".join(keys) + "\n"   # plain text; Proxmox writes root's authorized_keys
    if nameserver:
        data["nameserver"] = nameserver
    if search:
        data["searchdomain"] = search

    summary = {
        "hostname": hostname, "template": template, "cores": cores, "memory": memory, "swap": swap,
        "rootfs": data["rootfs"], "nics": list(nets.values()), "unprivileged": req.unprivileged,
        "features": data.get("features", ""), "start": req.start, "onboot": req.onboot,
        "password": bool(password), "ssh_keys": len(keys),
    }
    return LxcPlan(data=data, summary=summary)


def redact(data: Dict[str, Any]) -> Dict[str, Any]:
    """The payload without the password and keys, for logs."""
    return {k: ("***" if k in SECRET_KEYS else v) for k, v in data.items()}


# ── Template names ───────────────────────────────────────────────────────────

_OS_NAMES = {
    "debian": "Debian", "ubuntu": "Ubuntu", "alpine": "Alpine", "archlinux": "Arch Linux", "centos": "CentOS",
    "rockylinux": "Rocky Linux", "almalinux": "AlmaLinux", "fedora": "Fedora", "opensuse": "openSUSE",
    "devuan": "Devuan", "gentoo": "Gentoo", "oracle": "Oracle Linux", "oraclelinux": "Oracle Linux",
    "amazonlinux": "Amazon Linux", "openeuler": "openEuler", "nixos": "NixOS", "kali": "Kali",
}
# debian-12-standard_12.7-1_amd64.tar.zst · alpine-3.20-default_20240908_amd64.tar.xz
# debian-12-turnkey-wordpress_18.0-1_amd64.tar.gz · ubuntu-24.04-standard_24.04-2_amd64.tar.zst
# archlinux-base_20240911-1_amd64.tar.zst (no version: rolling release)
_NAME = re.compile(r"^(?P<os>[a-z][a-z0-9]*)(?:-(?P<ver>[0-9][0-9.]*))?-(?P<rest>[^_]+)_(?P<build>[^_]+)_(?P<arch>[a-z0-9]+)\.tar\.")


def describe_template(file_name: str) -> Dict[str, Optional[str]]:
    """What a template file name says: {os, version, flavor, arch, label}. Unknown names keep the file name."""
    name = file_name.rsplit("/", 1)[-1]
    m = _NAME.match(name)
    if not m:
        base = re.sub(r"\.tar\.[a-z0-9]+$", "", name)
        return {"os": None, "version": None, "flavor": None, "arch": None, "label": base}
    os_id, ver, rest = m.group("os"), m.group("ver"), m.group("rest")
    os_name = _OS_NAMES.get(os_id, os_id.capitalize())
    flavor = None
    if rest.startswith("turnkey-"):
        flavor = "TurnKey " + rest[len("turnkey-"):].replace("-", " ").title()
    elif rest not in ("standard", "default"):
        flavor = rest
    label = (f"{os_name} {ver}" if ver else os_name) + (f" · {flavor}" if flavor else "")
    return {"os": os_name, "version": ver, "flavor": flavor, "arch": m.group("arch"), "label": label}


def catalog_entries(items: Iterable[Dict[str, Any]], arch: str = "amd64") -> List[Dict[str, Any]]:
    """The Proxmox appliance catalog (GET /nodes/{node}/aplinfo) as the form shows it: container templates only,
    for the node's architecture (Proxmox VE runs on amd64; the catalog also lists arm64 images, which won't start
    there), system images first, then TurnKey; newest version first within an OS."""
    out = []
    for it in items or []:
        name = str(it.get("template") or "")
        if (it.get("type") or "lxc") != "lxc" or not _TEMPLATE_FILE.match(name):
            continue
        d = describe_template(name)
        # aplinfo's `architecture` field, else the file name's; an entry that names none is kept.
        t_arch = str(it.get("architecture") or d["arch"] or "").lower()
        if arch and t_arch and t_arch not in (arch, "all", "noarch"):
            continue
        out.append({
            "template": name,
            "section": it.get("section") or "system",
            "os": d["os"] or it.get("os") or "",
            "version": d["version"] or it.get("version") or "",
            "label": d["label"],
            "headline": (it.get("headline") or "").strip(),
            "description": (it.get("description") or "").strip()[:400],
        })

    def key(e):
        nums = [int(x) for x in re.findall(r"\d+", e["version"])] or [0]
        return (0 if e["section"] == "system" else 1, e["os"].lower(), [-n for n in nums], e["template"])
    return sorted(out, key=key)
