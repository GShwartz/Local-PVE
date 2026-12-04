"""
Pure helpers for the Proxmox firewall: VM (`/nodes/{node}/qemu/{vmid}/firewall/*`), datacenter
(`/cluster/firewall/*`), node (`/nodes/{node}/firewall/*`) and security groups
(`/cluster/firewall/groups/{group}`).

Nothing here talks to Proxmox, so it can be checked offline
(see .claude/scripts/check_firewall_payload.py). Invalid input raises FirewallPayloadError,
which the service turns into HTTP 400.

Proxmox semantics this module follows:
- PUT on a rule or on the options KEEPS every field you leave out. To clear a field you must
  name it in `delete=a,b`. So the builders return (form, delete_list).
- A rule with a macro must not also set proto/ports (the macro defines them).
- Scopes: "vm" (iface is a NIC such as net0), "host" (datacenter and node rules: iface is a host
  interface such as vmbr0 or eno1), "group" (security-group rules: any interface name, and no
  group-in-group rules).
"""
from typing import Any, Dict, Iterable, List, Optional, Tuple
import ipaddress
import re


class FirewallPayloadError(ValueError):
    """The request cannot be turned into a valid Proxmox firewall payload (maps to HTTP 400)."""


ACTIONS = ("ACCEPT", "DROP", "REJECT")
RULE_TYPES = ("in", "out", "group")
LOG_LEVELS = ("emerg", "alert", "crit", "err", "warning", "notice", "info", "debug", "nolog")
PROTOCOLS = (
    "tcp", "udp", "icmp", "ipv6-icmp", "igmp", "gre", "esp", "ah", "sctp", "udplite",
    "ospf", "vrrp", "l2tp", "icmpv6",
)
PORT_PROTOCOLS = ("tcp", "udp", "sctp", "udplite")

_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,63}$")       # alias / group / macro names
_IPSET_RE = re.compile(r"^\+(?:(?:dc|guest)/)?[A-Za-z][A-Za-z0-9_-]{0,63}$")
_ALIAS_RE = re.compile(r"^(?:(?:dc|guest)/)?[A-Za-z][A-Za-z0-9_-]{0,63}$")
_PORT_RE = re.compile(r"^\d{1,5}(?::\d{1,5})?$")
_IFACE_RE = re.compile(r"^net\d{1,2}$")
_HOST_IFACE_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]{0,19}$")   # vmbr0, eno1, bond0.10
_GROUP_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{1,17}$")     # Proxmox: 2-18 chars
_NODE_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?$")
RULE_SCOPES = ("vm", "host", "group")
_ICMP_TYPE_RE = re.compile(r"^[a-z0-9-]{1,40}$")

# Rule fields that a PUT may need to clear with `delete=`.
_CLEARABLE_RULE_FIELDS = ("macro", "proto", "sport", "dport", "source", "dest", "iface", "log", "comment", "icmp-type")
_OPTION_BOOLS = ("enable", "dhcp", "ndp", "radv", "macfilter", "ipfilter")

# Which options each level has (bools are 0/1, policies ACCEPT/DROP/REJECT, log levels LOG_LEVELS).
OPTION_SPECS: Dict[str, Dict[str, Tuple[str, ...]]] = {
    "vm": {"bool": _OPTION_BOOLS, "policy": ("policy_in", "policy_out"), "log": ("log_level_in", "log_level_out")},
    "cluster": {"bool": ("enable", "ebtables"), "policy": ("policy_in", "policy_out"), "log": ()},
    "node": {
        "bool": ("enable", "nosmurfs", "tcpflags", "ndp"),
        "policy": (),
        "log": ("log_level_in", "log_level_out", "smurf_log_level", "tcp_flags_log_level"),
    },
}


def _blank(v: Any) -> bool:
    return v is None or (isinstance(v, str) and v.strip() == "")


def _bool01(name: str, v: Any) -> int:
    if isinstance(v, bool):
        return int(v)
    if v in (0, 1, "0", "1"):
        return int(v)
    raise FirewallPayloadError(f"'{name}' must be on or off.")


def check_ports(name: str, value: str) -> str:
    """'22', '8000:8080' or a comma list of those; each port 1-65535, ranges low:high."""
    value = value.replace(" ", "")
    parts = value.split(",")
    if len(parts) > 15:
        raise FirewallPayloadError(f"'{name}': at most 15 ports or ranges.")
    for part in parts:
        if not _PORT_RE.match(part):
            raise FirewallPayloadError(f"'{name}': '{part}' is not a port or a range like 8000:8080.")
        nums = [int(p) for p in part.split(":")]
        if any(n < 1 or n > 65535 for n in nums) or (len(nums) == 2 and nums[0] > nums[1]):
            raise FirewallPayloadError(f"'{name}': '{part}' is out of range (1-65535, low:high).")
    return value


def _check_address_item(item: str) -> None:
    if _IPSET_RE.match(item) or _ALIAS_RE.match(item):
        return
    if "-" in item:  # range a.b.c.d-e.f.g.h
        lo, _, hi = item.partition("-")
        try:
            a, b = ipaddress.ip_address(lo), ipaddress.ip_address(hi)
        except ValueError:
            raise FirewallPayloadError(f"'{item}' is not an address, range, CIDR, alias or +ipset.")
        if a.version != b.version or a > b:
            raise FirewallPayloadError(f"'{item}' is not a valid address range.")
        return
    try:
        ipaddress.ip_network(item, strict=False)
    except ValueError:
        raise FirewallPayloadError(f"'{item}' is not an address, range, CIDR, alias or +ipset.")


def check_address(name: str, value: str) -> str:
    """IP, CIDR, range, comma list of those, an alias name or +ipset (one alias/ipset on its own)."""
    value = value.replace(" ", "")
    if len(value) > 512:
        raise FirewallPayloadError(f"'{name}' is too long.")
    items = value.split(",")
    for item in items:
        if not item:
            raise FirewallPayloadError(f"'{name}' has an empty entry.")
        if len(items) > 1 and (_IPSET_RE.match(item) or (_ALIAS_RE.match(item) and not _looks_like_ip(item))):
            raise FirewallPayloadError(f"'{name}': an alias or +ipset must stand alone, not in a list.")
        _check_address_item(item)
    return value


def _looks_like_ip(item: str) -> bool:
    try:
        ipaddress.ip_network(item, strict=False)
        return True
    except ValueError:
        return False


def build_rule_payload(
    rule: Dict[str, Any],
    existing: Optional[Dict[str, Any]] = None,
    groups: Optional[Iterable[str]] = None,
    scope: str = "vm",
) -> Tuple[Dict[str, Any], List[str]]:
    """
    Validate a rule and return (form, delete_list) for Proxmox.

    rule: type, action, enable, macro, proto, sport, dport, source, dest, iface, log, comment, icmp-type
    existing: the rule as Proxmox has it now (for an update). Fields set there and blank in
        `rule` go into delete_list. None for a new rule (delete_list is then empty).
    groups: known security-group names; when given, a group rule must name one of them.
    scope: "vm", "host" or "group" (see the module docstring).
    """
    if scope not in RULE_SCOPES:
        raise FirewallPayloadError(f"Unknown rule scope '{scope}'.")
    form: Dict[str, Any] = {}

    rtype = str(rule.get("type") or "").strip().lower()
    if rtype not in RULE_TYPES:
        raise FirewallPayloadError("Direction must be in, out or group.")
    if rtype == "group" and scope == "group":
        raise FirewallPayloadError("A security group cannot include another security group.")
    form["type"] = rtype

    action = str(rule.get("action") or "").strip()
    if rtype == "group":
        if not _NAME_RE.match(action):
            raise FirewallPayloadError("Pick a security group.")
        if groups is not None and action not in set(groups):
            raise FirewallPayloadError(f"Security group '{action}' does not exist.")
    else:
        action = action.upper()
        if action not in ACTIONS:
            raise FirewallPayloadError("Action must be ACCEPT, DROP or REJECT.")
    form["action"] = action

    form["enable"] = _bool01("enable", rule.get("enable", 1))

    def opt(key: str) -> Optional[str]:
        v = rule.get(key)
        return None if _blank(v) else str(v).strip()

    if rtype == "group":
        # A group rule only takes the group, enable, iface and comment.
        for k in ("macro", "proto", "sport", "dport", "source", "dest", "log", "icmp-type"):
            if opt(k) is not None:
                raise FirewallPayloadError(f"A security-group rule cannot set '{k}'.")
    else:
        macro = opt("macro")
        if macro is not None:
            if not _NAME_RE.match(macro):
                raise FirewallPayloadError(f"'{macro}' is not a valid macro name.")
            for k in ("proto", "sport", "dport", "icmp-type"):
                if opt(k) is not None:
                    raise FirewallPayloadError(f"A macro sets the protocol and ports; clear '{k}'.")
            form["macro"] = macro

        proto = opt("proto")
        if proto is not None:
            proto = proto.lower()
            if proto not in PROTOCOLS and not (proto.isdigit() and 0 <= int(proto) <= 255):
                raise FirewallPayloadError(f"Unknown protocol '{proto}'.")
            form["proto"] = proto

        for k in ("sport", "dport"):
            v = opt(k)
            if v is not None:
                if proto not in PORT_PROTOCOLS:
                    raise FirewallPayloadError("Ports need protocol tcp, udp, sctp or udplite.")
                form[k] = check_ports(k, v)

        icmp = opt("icmp-type")
        if icmp is not None:
            if proto not in ("icmp", "ipv6-icmp", "icmpv6"):
                raise FirewallPayloadError("An ICMP type needs protocol icmp or ipv6-icmp.")
            if not _ICMP_TYPE_RE.match(icmp):
                raise FirewallPayloadError(f"'{icmp}' is not a valid ICMP type.")
            form["icmp-type"] = icmp

        for k in ("source", "dest"):
            v = opt(k)
            if v is not None:
                form[k] = check_address(k, v)

        log = opt("log")
        if log is not None:
            if log not in LOG_LEVELS:
                raise FirewallPayloadError(f"Unknown log level '{log}'.")
            form["log"] = log

    iface = opt("iface")
    if iface is not None:
        if scope == "vm" and not _IFACE_RE.match(iface):
            raise FirewallPayloadError("Interface must be a NIC such as net0.")
        if scope != "vm" and not _HOST_IFACE_RE.match(iface):
            raise FirewallPayloadError("Interface must be a name such as vmbr0, eno1 or net0.")
        form["iface"] = iface

    comment = rule.get("comment")
    if not _blank(comment):
        comment = str(comment).strip()
        if len(comment) > 256:
            raise FirewallPayloadError("Comment: at most 256 characters.")
        if any(ch in comment for ch in "\r\n\t\x00"):
            raise FirewallPayloadError("Comment must be a single line.")
        form["comment"] = comment

    delete: List[str] = []
    if existing:
        delete = [k for k in _CLEARABLE_RULE_FIELDS if not _blank(existing.get(k)) and k not in form]
    return form, delete


def build_options_payload(
    opts: Dict[str, Any],
    existing: Optional[Dict[str, Any]] = None,
    level: str = "vm",
) -> Tuple[Dict[str, Any], List[str]]:
    """
    Validate firewall options for `level` ("vm", "cluster" or "node"; see OPTION_SPECS). Only
    keys present in `opts` are sent (a partial update); a key the level doesn't have is an error.
    A log level or switch of "" clears it, back to the Proxmox default (goes to delete_list
    when `existing` has it set).
    """
    spec = OPTION_SPECS.get(level)
    if spec is None:
        raise FirewallPayloadError(f"Unknown firewall level '{level}'.")
    allowed = set(spec["bool"]) | set(spec["policy"]) | set(spec["log"])
    unknown = sorted(k for k, v in opts.items() if v is not None and k not in allowed)
    if unknown:
        raise FirewallPayloadError(f"Unknown option(s) for this level: {', '.join(unknown)}.")
    form: Dict[str, Any] = {}
    delete: List[str] = []
    for k in spec["bool"]:
        if k in opts and opts[k] is not None:
            if opts[k] == "":  # back to the Proxmox default
                if existing and not _blank(existing.get(k)):
                    delete.append(k)
                continue
            form[k] = _bool01(k, opts[k])
    for k in spec["policy"]:
        if k in opts and opts[k] is not None:
            v = str(opts[k]).strip().upper()
            if v not in ACTIONS:
                raise FirewallPayloadError(f"'{k}' must be ACCEPT, DROP or REJECT.")
            form[k] = v
    for k in spec["log"]:
        if k in opts and opts[k] is not None:
            v = str(opts[k]).strip()
            if v == "":
                if existing and not _blank(existing.get(k)):
                    delete.append(k)
                continue
            if v not in LOG_LEVELS:
                raise FirewallPayloadError(f"Unknown log level '{v}'.")
            form[k] = v
    if not form and not delete:
        raise FirewallPayloadError("Nothing to change.")
    return form, delete


def set_nic_firewall(net_value: str, on: bool) -> str:
    """
    Return `net_value` (a Proxmox netN string such as 'virtio=AA:..,bridge=vmbr0,tag=5') with only
    the firewall flag changed. Every other key keeps its value and order; firewall=1 is appended
    when it was absent.
    """
    if _blank(net_value):
        raise FirewallPayloadError("The NIC has no configuration.")
    parts = [p for p in net_value.split(",") if p != ""]
    out: List[str] = []
    found = False
    for p in parts:
        key = p.split("=", 1)[0].strip()
        if key == "firewall":
            found = True
            if on:
                out.append("firewall=1")
            continue  # off: drop the key (the Proxmox default is 0)
        out.append(p)
    if on and not found:
        out.append("firewall=1")
    return ",".join(out)


def nic_firewall_flags(config: Dict[str, Any]) -> List[Dict[str, Any]]:
    """[{name: 'net0', firewall: bool}, ...] from a VM config, sorted by index."""
    nics = []
    for k, v in config.items():
        m = re.match(r"^net(\d+)$", k)
        if not m:
            continue
        flags = dict(
            (p.split("=", 1) + [""])[:2] for p in str(v).split(",") if p
        )
        nics.append({"name": k, "index": int(m.group(1)), "firewall": flags.get("firewall") in ("1", "true")})
    nics.sort(key=lambda n: n["index"])
    return [{"name": n["name"], "firewall": n["firewall"]} for n in nics]


def check_iface(net: str) -> str:
    if not _IFACE_RE.match(net or ""):
        raise FirewallPayloadError("NIC must be net0, net1, ...")
    return net


def check_node(node: str) -> str:
    if not _NODE_RE.match(node or ""):
        raise FirewallPayloadError("Invalid node name.")
    return node


def check_group_name(group: str) -> str:
    if not _GROUP_NAME_RE.match(group or ""):
        raise FirewallPayloadError("Group name: 2-18 characters, letters, digits, - and _, starting with a letter.")
    return group


def check_group_comment(comment: Optional[str]) -> Optional[str]:
    if _blank(comment):
        return None
    comment = str(comment).strip()
    if len(comment) > 256 or any(ch in comment for ch in "\r\n\t\x00"):
        raise FirewallPayloadError("Comment: one line, at most 256 characters.")
    return comment
