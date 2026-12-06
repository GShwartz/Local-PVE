"""
PVE Management → local network (2026-12-06): pure validation and shaping for routes/pve_network.py.

No I/O here, so .claude/scripts/check_pve_network.py tests it directly.

- `shape_iface` / `shape_bridges`: Proxmox's /nodes/{n}/network rows (+ the SDN zone's bridge ports) → UI rows.
- `pending_ifaces(diff)`: interface names a pending /etc/network/interfaces.new diff touches.
- `build_iface_payload`: a create/update body (Linux bridge or VLAN) → (Proxmox form data, delete list), or
  `NetError(field, message)`.
- ACL helpers: `zone_acl_path`, `acl_entries_for` (entries on the zone, under it, or inherited from above),
  `build_acl_payload`.
"""
from __future__ import annotations

import ipaddress
import re
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

# Proxmox's pve-sdn-zone-id (2-8 chars) plus the special 'localnetwork' zone (the node's own bridges).
ZONE_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9]*[a-zA-Z0-9]$")
LOCAL_ZONE = "localnetwork"
NODE_RE = re.compile(r"^[a-zA-Z0-9]([a-zA-Z0-9\-]{0,61}[a-zA-Z0-9])?$")
# A Linux interface name (IFNAMSIZ 16 → at most 15 characters), optionally with a .VLAN suffix.
IFACE_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9_]{0,14}(\.\d{1,4})?$")
BRIDGE_RE = re.compile(r"^vmbr(\d{1,4})$")
VIDS_ITEM_RE = re.compile(r"^(\d{1,4})(?:-(\d{1,4}))?$")
ROLE_RE = re.compile(r"^[A-Za-z0-9.\-_]{1,64}$")
USERID_RE = re.compile(r"^[^\s:/@]{1,64}@[A-Za-z][A-Za-z0-9.\-_]{1,31}$")
TOKENID_RE = re.compile(r"^[^\s:/@]{1,64}@[A-Za-z][A-Za-z0-9.\-_]{1,31}![A-Za-z][A-Za-z0-9.\-_]{1,63}$")
GROUPID_RE = re.compile(r"^[A-Za-z0-9.\-_]{1,64}$")

EDITABLE_TYPES = ("bridge", "vlan")
BRIDGE_TYPES = ("bridge", "OVSBridge")
MTU_MIN, MTU_MAX = 1280, 65520
COMMENT_MAX = 256


class NetError(ValueError):
    """A bad field: routes turn it into 400 {detail: {field, message}}."""

    def __init__(self, field: str, message: str):
        super().__init__(message)
        self.field = field
        self.message = message


# ── Small helpers ────────────────────────────────────────────────────────────
def _bool(v: Any) -> bool:
    if isinstance(v, str):
        return v.strip().lower() in ("1", "yes", "true", "on")
    return bool(v)


def split_list(v: Any) -> List[str]:
    """'nic0 nic1' / 'nic0,nic1' / ['nic0'] → ['nic0', 'nic1']."""
    if v is None:
        return []
    if isinstance(v, (list, tuple)):
        items: Iterable[Any] = v
    else:
        items = re.split(r"[\s,;]+", str(v))
    return [str(x).strip() for x in items if str(x).strip()]


def valid_node(node: str) -> bool:
    return bool(NODE_RE.match(node or ""))


def valid_zone(zone: str) -> bool:
    if zone == LOCAL_ZONE:
        return True
    return bool(ZONE_RE.match(zone or "")) and 2 <= len(zone) <= 8


def bridge_number(name: str) -> Optional[int]:
    m = BRIDGE_RE.match(name or "")
    return int(m.group(1)) if m else None


def valid_bridge_name(name: str) -> bool:
    n = bridge_number(name)
    return n is not None and 0 <= n <= 4094 and not (len(name) > 5 and name[4] == "0")


def next_bridge_name(existing: Iterable[str]) -> str:
    used = {bridge_number(n) for n in existing}
    for i in range(0, 4095):
        if i not in used:
            return f"vmbr{i}"
    return ""


# ── Pending changes ──────────────────────────────────────────────────────────
_STANZA_RE = re.compile(r"^\s*(?:auto|allow-hotplug|iface)\s+([A-Za-z0-9_.:\-]+)")


def pending_ifaces(diff: Optional[str]) -> List[str]:
    """Interface names whose stanza has added/removed lines in Proxmox's `changes` diff (unified diff text)."""
    out: List[str] = []
    current: Optional[str] = None
    for line in (diff or "").splitlines():
        if line.startswith(("+++", "---", "@@")):
            continue
        tag = line[:1] if line[:1] in ("+", "-", " ") else " "
        body = line[1:] if line[:1] in ("+", "-", " ") else line
        m = _STANZA_RE.match(body)
        if m:
            current = m.group(1)
        if tag in ("+", "-") and body.strip() and current and current not in out:
            out.append(current)
    return out


# ── Shaping ──────────────────────────────────────────────────────────────────
def shape_iface(raw: Mapping[str, Any], pending: Set[str] = frozenset()) -> Dict[str, Any]:
    name = str(raw.get("iface") or "")
    t = str(raw.get("type") or "unknown")
    return {
        "iface": name,
        "type": t,
        "active": _bool(raw.get("active")),
        "exists": _bool(raw.get("exists")) if "exists" in raw else None,
        "autostart": _bool(raw.get("autostart")),
        "method": raw.get("method"),
        "method6": raw.get("method6"),
        "cidr": raw.get("cidr") or (f"{raw['address']}/{raw['netmask']}" if raw.get("address") and raw.get("netmask") and str(raw.get("netmask")).isdigit() else raw.get("address")),
        "gateway": raw.get("gateway"),
        "cidr6": raw.get("cidr6") or (f"{raw['address6']}/{raw['netmask6']}" if raw.get("address6") and raw.get("netmask6") else None),
        "gateway6": raw.get("gateway6"),
        "ports": split_list(raw.get("bridge_ports") or raw.get("ovs_ports")),
        "slaves": split_list(raw.get("slaves") or raw.get("ovs_bonds")),
        "vlan_aware": _bool(raw.get("bridge_vlan_aware")),
        "vids": raw.get("bridge_vids"),
        "vlan_id": raw.get("vlan-id"),
        "vlan_raw_device": raw.get("vlan-raw-device"),
        "mtu": raw.get("mtu"),
        "comments": (raw.get("comments") or "").strip() or None,
        "altnames": list(raw.get("altnames") or []),
        "pending": name in pending,
        "editable": t in EDITABLE_TYPES,
    }


def vlan_parts(iface: Mapping[str, Any]) -> Tuple[Optional[str], Optional[int]]:
    """A VLAN interface's raw device and tag ('nic0.10' → nic0, 10; or its vlan-raw-device / vlan-id)."""
    name = str(iface.get("iface") or "")
    raw = iface.get("vlan_raw_device") or iface.get("vlan-raw-device")
    vid = iface.get("vlan_id") if iface.get("vlan_id") is not None else iface.get("vlan-id")
    if "." in name and not raw:
        raw, _, tag = name.rpartition(".")
        vid = vid if vid is not None else tag
    try:
        return (raw or None), (int(vid) if vid is not None and str(vid) != "" else None)
    except ValueError:
        return (raw or None), None


def shape_bridges(ifaces: Sequence[Mapping[str, Any]], zone_bridges: Any) -> List[Dict[str, Any]]:
    """Every bridge of the node config, plus what the SDN zone reports live (guest ports, VLAN filtering).
    A bridge that only the zone reports (unusual) is listed too, marked `in_config: False`."""
    live: Dict[str, Mapping[str, Any]] = {}
    for b in zone_bridges if isinstance(zone_bridges, list) else []:
        if isinstance(b, dict) and b.get("name"):
            live[str(b["name"])] = b
    out: List[Dict[str, Any]] = []
    seen: Set[str] = set()
    for i in ifaces:
        if i.get("type") not in BRIDGE_TYPES:
            continue
        name = i["iface"]
        seen.add(name)
        out.append(_bridge_row(dict(i), live.get(name), True))
    for name, b in live.items():
        if name not in seen:
            base = shape_iface({"iface": name, "type": "bridge", "active": 1})
            out.append(_bridge_row(base, b, False))
    return sorted(out, key=lambda r: (bridge_number(r["iface"]) is None, bridge_number(r["iface"]) or 0, r["iface"]))


def _bridge_row(row: Dict[str, Any], live: Optional[Mapping[str, Any]], in_config: bool) -> Dict[str, Any]:
    guests: List[Dict[str, Any]] = []
    live_ports: List[str] = []
    for p in (live or {}).get("ports") or []:
        if not isinstance(p, dict) or not p.get("name"):
            continue
        if p.get("vmid") is not None:
            guests.append({
                "port": p["name"], "vmid": int(p["vmid"]) if str(p["vmid"]).isdigit() else p["vmid"],
                "index": p.get("index"), "primary_vlan": p.get("primary_vlan"), "vlans": list(p.get("vlans") or []),
            })
        else:
            live_ports.append(str(p["name"]))
    row["guests"] = sorted(guests, key=lambda g: (str(g["vmid"]), str(g.get("index") or "")))
    row["live_ports"] = live_ports
    row["in_config"] = in_config
    row["in_zone"] = live is not None
    if live is not None and "vlan_filtering" in live:
        row["vlan_filtering"] = _bool(live.get("vlan_filtering"))
    return row


def shape_vnets(items: Any) -> List[Dict[str, Any]]:
    out = []
    for v in items if isinstance(items, list) else []:
        if isinstance(v, dict) and v.get("vnet"):
            out.append({"vnet": v["vnet"], "status": v.get("status"), "statusmsg": v.get("statusmsg")})
    return sorted(out, key=lambda v: v["vnet"])


# ── Interface payloads ───────────────────────────────────────────────────────
def _ip_iface(value: str, field: str, v6: bool):
    if "/" not in value:
        raise NetError(field, f"Give the address with its prefix length, e.g. {'fd00::2/64' if v6 else '10.0.1.1/24'}.")
    try:
        ip = ipaddress.ip_interface(value)
    except ValueError:
        raise NetError(field, f"'{value}' is not a valid {'IPv6' if v6 else 'IPv4'} address with a prefix length.")
    if (ip.version == 6) != v6:
        raise NetError(field, f"'{value}' is an IPv{ip.version} address; this field takes IPv{6 if v6 else 4}.")
    if not v6 and not (1 <= ip.network.prefixlen <= 32):
        raise NetError(field, "The prefix length must be between 1 and 32.")
    if not v6 and ip.network.prefixlen < 31 and ip.ip in (ip.network.network_address, ip.network.broadcast_address):
        raise NetError(field, f"{ip.ip} is the {'network' if ip.ip == ip.network.network_address else 'broadcast'} address of {ip.network}.")
    return ip


def _gateway(value: str, cidr, field: str, v6: bool):
    try:
        gw = ipaddress.ip_address(value)
    except ValueError:
        raise NetError(field, f"'{value}' is not a valid IPv{6 if v6 else 4} address.")
    if (gw.version == 6) != v6:
        raise NetError(field, f"The gateway must be an IPv{6 if v6 else 4} address.")
    if cidr is None:
        raise NetError(field, "A gateway needs an address on this interface (CIDR).")
    if gw not in cidr.network:
        raise NetError(field, f"The gateway {gw} is outside {cidr.network}.")
    if gw == cidr.ip:
        raise NetError(field, "The gateway can't be this interface's own address.")
    return gw


def parse_vids(value: str) -> str:
    """'2 4 100-200' / '2,4,100-200' → '2 4 100-200' (each VLAN 2-4094, ranges low-high)."""
    items = split_list(value)
    if not items:
        raise NetError("bridge_vids", "List at least one VLAN or range, e.g. 2-4094.")
    out = []
    for it in items:
        m = VIDS_ITEM_RE.match(it)
        if not m:
            raise NetError("bridge_vids", f"'{it}' is not a VLAN (2-4094) or a range like 100-200.")
        lo = int(m.group(1))
        hi = int(m.group(2)) if m.group(2) else lo
        if not (2 <= lo <= 4094 and 2 <= hi <= 4094):
            raise NetError("bridge_vids", f"'{it}': VLANs here go from 2 to 4094.")
        if hi < lo:
            raise NetError("bridge_vids", f"'{it}': the range must go from low to high.")
        out.append(it)
    return " ".join(out)


def _vlan_id(v: Any, field: str = "vlan_id") -> int:
    try:
        n = int(str(v).strip())
    except (TypeError, ValueError):
        raise NetError(field, "The VLAN tag must be a number from 1 to 4094.")
    if not 1 <= n <= 4094:
        raise NetError(field, "The VLAN tag must be from 1 to 4094.")
    return n


def find_gateway_holder(ifaces: Sequence[Mapping[str, Any]], v6: bool, other_than: str) -> Optional[str]:
    key = "gateway6" if v6 else "gateway"
    for i in ifaces:
        if i.get("iface") != other_than and i.get(key):
            return str(i.get("iface"))
    return None


def build_iface_payload(body: Mapping[str, Any], ifaces: Sequence[Mapping[str, Any]],
                        existing: Optional[Mapping[str, Any]] = None) -> Tuple[Dict[str, Any], List[str]]:
    """Validate a Linux bridge / VLAN create (existing=None) or update (existing = the shaped interface)
    against the node's current interfaces (shaped). Returns (form data for Proxmox, delete list)."""
    creating = existing is None
    by_name = {str(i.get("iface")): i for i in ifaces}
    iface = str((existing or {}).get("iface") if not creating else (body.get("iface") or "")).strip()
    t = str((existing or {}).get("type") if not creating else (body.get("type") or "")).strip()

    if t not in EDITABLE_TYPES:
        raise NetError("type", "Only Linux bridges and VLAN interfaces can be created or edited here.")
    if not iface:
        raise NetError("iface", "Give the interface a name.")
    if not IFACE_RE.match(iface) or len(iface) > 15:
        raise NetError("iface", "Names start with a letter and use letters, digits and _ (at most 15 characters).")
    if creating and iface in by_name:
        raise NetError("iface", f"{iface} already exists on this node.")
    if t == "bridge" and not valid_bridge_name(iface):
        raise NetError("iface", "Bridge names are vmbrN, with N from 0 to 4094 (e.g. vmbr1).")

    data: Dict[str, Any] = {"type": t}
    if creating:
        data["iface"] = iface
    delete: List[str] = []

    def has(k: str) -> bool:
        return k in body

    def cleared(k: str) -> bool:
        return has(k) and (body.get(k) is None or (isinstance(body.get(k), str) and not body.get(k).strip()) or body.get(k) == [])

    def drop(field: str, existed: bool) -> None:
        if not creating and existed:
            delete.append(field)

    # Addresses (IPv4 and IPv6).
    cidr = cidr6 = None
    for fam_v6, ck, gk in ((False, "cidr", "gateway"), (True, "cidr6", "gateway6")):
        ex = existing or {}
        if has(ck) and not cleared(ck):
            ip = _ip_iface(str(body[ck]).strip(), ck, fam_v6)
            data[ck] = str(ip)
        elif cleared(ck):
            drop(ck, bool(ex.get(ck)))
            ip = None
        else:
            ip = ipaddress.ip_interface(ex[ck]) if ex.get(ck) and "/" in str(ex.get(ck)) else None
        if fam_v6:
            cidr6 = ip
        else:
            cidr = ip
        if has(gk) and not cleared(gk):
            gw = _gateway(str(body[gk]).strip(), ip, gk, fam_v6)
            holder = find_gateway_holder(ifaces, fam_v6, iface)
            if holder:
                raise NetError(gk, f"{holder} already has the node's default {'IPv6 ' if fam_v6 else ''}gateway; a node has only one.")
            data[gk] = str(gw)
        elif cleared(gk) or (cleared(ck) and ex.get(gk)):
            drop(gk, bool(ex.get(gk)))
        elif ex.get(gk) and ip is not None and has(ck):
            # Address changed, gateway kept: it must still fit.
            _gateway(str(ex[gk]), ip, gk, fam_v6)

    # Bridge settings.
    if t == "bridge":
        if has("bridge_ports"):
            ports = split_list(body.get("bridge_ports"))
            if len(set(ports)) != len(ports):
                raise NetError("bridge_ports", "A port is listed twice.")
            for p in ports:
                if not IFACE_RE.match(p) or len(p) > 15:
                    raise NetError("bridge_ports", f"'{p}' is not a valid interface name.")
                if p == iface:
                    raise NetError("bridge_ports", "A bridge can't be its own port.")
                other = by_name.get(p)
                if other is None:
                    raise NetError("bridge_ports", f"{p} doesn't exist on this node.")
                if other.get("type") in BRIDGE_TYPES:
                    raise NetError("bridge_ports", f"{p} is a bridge; pick a network card, bond or VLAN.")
                for b in ifaces:
                    if b.get("iface") != iface and b.get("type") in BRIDGE_TYPES and p in (b.get("ports") or []):
                        raise NetError("bridge_ports", f"{p} is already a port of {b.get('iface')}.")
            if ports:
                data["bridge_ports"] = " ".join(ports)
            else:
                drop("bridge_ports", bool((existing or {}).get("ports")))
        aware = _bool(body.get("bridge_vlan_aware")) if has("bridge_vlan_aware") else bool((existing or {}).get("vlan_aware"))
        if has("bridge_vlan_aware"):
            if aware:
                data["bridge_vlan_aware"] = 1
            else:
                drop("bridge_vlan_aware", bool((existing or {}).get("vlan_aware")))
        if has("bridge_vids") and not cleared("bridge_vids"):
            if not aware:
                raise NetError("bridge_vids", "VLAN IDs only apply to a VLAN-aware bridge.")
            data["bridge_vids"] = parse_vids(str(body["bridge_vids"]))
        elif cleared("bridge_vids") or (has("bridge_vlan_aware") and not aware):
            drop("bridge_vids", bool((existing or {}).get("vids")))
    else:  # vlan
        raw_dev = str(body.get("vlan_raw_device") or "").strip() if has("vlan_raw_device") else None
        vid_in = body.get("vlan_id") if has("vlan_id") and str(body.get("vlan_id") or "").strip() != "" else None
        if "." in iface:
            base, _, tag = iface.rpartition(".")
            if base not in by_name:
                raise NetError("iface", f"{base} (the part before the dot) doesn't exist on this node.")
            _vlan_id(tag, "iface")
            if raw_dev and raw_dev != base:
                raise NetError("vlan_raw_device", f"A name like {iface} already says the device ({base}); leave this empty.")
            if vid_in is not None and _vlan_id(vid_in) != int(tag):
                raise NetError("vlan_id", f"A name like {iface} already says the tag ({int(tag)}); leave this empty.")
        else:
            cur_raw = (existing or {}).get("vlan_raw_device")
            cur_vid = (existing or {}).get("vlan_id")
            raw_dev = raw_dev if raw_dev is not None else cur_raw
            if not raw_dev:
                raise NetError("vlan_raw_device", "Pick the device this VLAN runs on (e.g. nic0 or vmbr0).")
            if raw_dev not in by_name:
                raise NetError("vlan_raw_device", f"{raw_dev} doesn't exist on this node.")
            if raw_dev == iface:
                raise NetError("vlan_raw_device", "A VLAN can't run on itself.")
            vid = _vlan_id(vid_in if vid_in is not None else cur_vid)
            if creating or has("vlan_raw_device"):
                data["vlan-raw-device"] = raw_dev
            if creating or has("vlan_id"):
                data["vlan-id"] = vid

    # Common settings.
    if has("autostart"):
        if _bool(body.get("autostart")):
            data["autostart"] = 1
        else:
            drop("autostart", bool((existing or {}).get("autostart")))
    elif creating:
        data["autostart"] = 1
    if has("mtu"):
        if cleared("mtu"):
            drop("mtu", bool((existing or {}).get("mtu")))
        else:
            try:
                mtu = int(str(body["mtu"]).strip())
            except ValueError:
                raise NetError("mtu", "The MTU must be a number.")
            if not MTU_MIN <= mtu <= MTU_MAX:
                raise NetError("mtu", f"The MTU must be between {MTU_MIN} and {MTU_MAX}.")
            data["mtu"] = mtu
    if has("comments"):
        c = str(body.get("comments") or "")
        if "\n" in c or "\r" in c:
            raise NetError("comments", "The comment must be one line.")
        if len(c) > COMMENT_MAX:
            raise NetError("comments", f"The comment is too long (at most {COMMENT_MAX} characters).")
        if c.strip():
            data["comments"] = c.strip()
        else:
            drop("comments", bool((existing or {}).get("comments")))

    return data, delete


def delete_guard(iface: Optional[Mapping[str, Any]]) -> Optional[str]:
    """Why an interface must not be deleted from here (None = OK)."""
    if iface is None:
        return None
    if iface.get("type") not in EDITABLE_TYPES:
        return f"{iface.get('iface')} is a {iface.get('type')} interface; only bridges and VLANs are removed here."
    if iface.get("gateway") or iface.get("gateway6"):
        return (f"{iface.get('iface')} carries the node's default gateway; removing it would cut the node off "
                "the network. Move the gateway first.")
    return None


# ── Permissions (ACL) ────────────────────────────────────────────────────────
def zone_acl_path(zone: str, bridge: Optional[str] = None, vlan: Any = None) -> str:
    """/sdn/zones/<zone>[/<bridge or vnet>[/<vlan>]] (Proxmox's SDN ACL paths)."""
    if not valid_zone(zone):
        raise NetError("zone", "Unknown zone name.")
    path = f"/sdn/zones/{zone}"
    if bridge:
        if not IFACE_RE.match(bridge) or "." in bridge:
            raise NetError("bridge", f"'{bridge}' is not a valid bridge name.")
        path += f"/{bridge}"
        if vlan not in (None, ""):
            path += f"/{_vlan_id(vlan, 'vlan')}"
    elif vlan not in (None, ""):
        raise NetError("vlan", "A VLAN needs a bridge.")
    return path


def acl_path_in_zone(path: str, zone: str) -> bool:
    base = f"/sdn/zones/{zone}"
    if path == base:
        return True
    if not path.startswith(base + "/"):
        return False
    rest = path[len(base) + 1:].split("/")
    if len(rest) > 2 or not rest[0] or not IFACE_RE.match(rest[0]):
        return False
    return len(rest) == 1 or (rest[1].isdigit() and 1 <= int(rest[1]) <= 4094)


def acl_entries_for(items: Any, zone: str) -> List[Dict[str, Any]]:
    """ACL entries set on the zone or below it, plus propagating ones above it (/, /sdn, /sdn/zones),
    marked `inherited`."""
    above = ("/", "/sdn", "/sdn/zones")
    out: List[Dict[str, Any]] = []
    for a in items if isinstance(items, list) else []:
        if not isinstance(a, dict) or not a.get("path"):
            continue
        path = str(a["path"])
        propagate = _bool(a.get("propagate", 1))
        if acl_path_in_zone(path, zone):
            inherited = False
        elif path in above and propagate:
            inherited = True
        else:
            continue
        out.append({
            "path": path, "type": a.get("type"), "ugid": a.get("ugid"), "roleid": a.get("roleid"),
            "propagate": propagate, "inherited": inherited,
        })
    return sorted(out, key=lambda e: (e["inherited"], e["path"], str(e["type"]), str(e["ugid"]), str(e["roleid"])))


def build_acl_payload(body: Mapping[str, Any], zone: str, remove: bool = False) -> Dict[str, Any]:
    """{bridge?, vlan?, kind: user|group|token, ugid, roles: [..] | role, propagate} → PUT /access/acl data."""
    path = zone_acl_path(zone, (str(body.get("bridge") or "").strip() or None), body.get("vlan"))
    kind = str(body.get("kind") or "").strip()
    ugid = str(body.get("ugid") or "").strip()
    if kind not in ("user", "group", "token"):
        raise NetError("kind", "Choose a user, a group or an API token.")
    pattern = {"user": USERID_RE, "group": GROUPID_RE, "token": TOKENID_RE}[kind]
    if not pattern.match(ugid):
        raise NetError("ugid", {"user": "Pick a user (name@realm).", "group": "Pick a group.",
                                "token": "Pick an API token (user@realm!token)."}[kind])
    raw_roles = body.get("roles") if body.get("roles") is not None else body.get("role")
    roles = [str(r).strip() for r in (raw_roles if isinstance(raw_roles, (list, tuple)) else str(raw_roles or "").split(","))]
    roles = [r for r in roles if r]
    if not roles:
        raise NetError("roles", "Pick a role.")
    for r in roles:
        if not ROLE_RE.match(r):
            raise NetError("roles", f"'{r}' is not a valid role name.")
    data: Dict[str, Any] = {"path": path, "roles": ",".join(roles), f"{kind}s": ugid}
    if remove:
        data["delete"] = 1
    else:
        data["propagate"] = 1 if _bool(body.get("propagate", True)) else 0
    return data


def shape_choices(users: Any, groups: Any, roles: Any) -> Dict[str, Any]:
    u_out: List[str] = []
    t_out: List[str] = []
    for u in users if isinstance(users, list) else []:
        if not isinstance(u, dict) or not u.get("userid"):
            continue
        u_out.append(str(u["userid"]))
        for t in u.get("tokens") or []:
            if isinstance(t, dict) and t.get("tokenid"):
                t_out.append(f"{u['userid']}!{t['tokenid']}")
    g_out = [str(g["groupid"]) for g in groups if isinstance(g, dict) and g.get("groupid")] if isinstance(groups, list) else []
    r_out = []
    for r in roles if isinstance(roles, list) else []:
        if isinstance(r, dict) and r.get("roleid"):
            privs = split_list(r.get("privs"))
            r_out.append({"roleid": r["roleid"], "special": _bool(r.get("special")),
                          "sdn": [p for p in privs if p.startswith("SDN.")], "privs": len(privs)})
    return {
        "users": sorted(u_out), "groups": sorted(g_out), "tokens": sorted(t_out),
        "roles": sorted(r_out, key=lambda r: (not r["sdn"], r["roleid"])),
        "users_readable": isinstance(users, list), "groups_readable": isinstance(groups, list),
        "roles_readable": isinstance(roles, list),
    }
