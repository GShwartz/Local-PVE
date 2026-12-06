"""
Pure helpers for the Local-PVE agents (docs/AGENTS_DESIGN.md §3-§4). No I/O, no DB, no
Proxmox: secret/token generation and hashing, MAC normalising, VM NIC MAC parsing, agent<->VM
matching, per-action parameter validation (§3.3), job deadlines (§3.4) and the job output
buffer (2 MB cap per job, oldest dropped).

Naming: "agent" here is the Local-PVE agent program (agent/lpve_agent), not the QEMU guest
agent (that one is Modules/services/agent_service.py).
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import re
import secrets
import uuid
from collections import deque
from datetime import datetime, timezone
from typing import Any, Deque, Dict, Iterable, List, Optional, Tuple

# ── Secrets and tokens ───────────────────────────────────────────────────────

TOKEN_PREFIX = "lpve_"


def new_agent_secret() -> str:
    """32 random bytes, URL-safe base64 (no '.', so `agent_id.secret` splits cleanly)."""
    return secrets.token_urlsafe(32)


def new_enrollment_token() -> str:
    return TOKEN_PREFIX + secrets.token_urlsafe(32)


def sha256_hex(value: str) -> str:
    return hashlib.sha256((value or "").encode("utf-8")).hexdigest()


def verify_secret(secret: str, expected_hash: Optional[str]) -> bool:
    """Constant-time compare of sha256(secret) with the stored hex hash."""
    if not secret or not expected_hash:
        return False
    return hmac.compare_digest(sha256_hex(secret), expected_hash.lower())


def parse_bearer(header: Optional[str]) -> Optional[Tuple[str, str]]:
    """'Bearer <agent_id>.<secret>' -> (agent_id, secret) with a valid UUID, else None."""
    if not header:
        return None
    scheme, _, value = header.strip().partition(" ")
    if scheme.lower() != "bearer":
        return None
    agent_id, dot, secret = value.strip().partition(".")
    if not dot or not secret:
        return None
    try:
        return str(uuid.UUID(agent_id)), secret
    except ValueError:
        return None


# ── MACs and VM matching ─────────────────────────────────────────────────────

_MAC_RE = re.compile(r"^[0-9a-f]{2}([:-]?)[0-9a-f]{2}(\1[0-9a-f]{2}){4}$")
_NET_KEY_RE = re.compile(r"^net\d+$")


def normalize_mac(value: Any) -> Optional[str]:
    """'BC-24-11-AA-BB-CC' / 'bc2411aabbcc' / 'BC:24:…' -> 'bc:24:11:aa:bb:cc'; None if not a MAC
    (or all-zero)."""
    if not isinstance(value, str):
        return None
    v = value.strip().lower()
    if not _MAC_RE.match(v):
        return None
    hexes = re.sub(r"[:-]", "", v)
    if hexes == "0" * 12:
        return None
    return ":".join(hexes[i:i + 2] for i in range(0, 12, 2))


def normalize_macs(values: Any) -> List[str]:
    """Unique normalised MACs, order kept; non-MACs dropped."""
    out: List[str] = []
    if not isinstance(values, (list, tuple)):
        return out
    for v in values:
        m = normalize_mac(v)
        if m and m not in out:
            out.append(m)
    return out


def vm_config_macs(config: Dict[str, Any]) -> List[str]:
    """MACs from a VM config's netN entries ('virtio=BC:24:11:..,bridge=vmbr0', 'e1000=..',
    or 'macaddr=..')."""
    out: List[str] = []
    for key in sorted((k for k in (config or {}) if _NET_KEY_RE.match(k)), key=lambda k: int(k[3:])):
        value = config.get(key)
        if not isinstance(value, str):
            continue
        for part in value.split(","):
            _, eq, v = part.partition("=")
            m = normalize_mac(v) if eq else None
            if m and m not in out:
                out.append(m)
    return out


def vm_guest_agent_enabled(config: Dict[str, Any]) -> bool:
    """A VM config's `agent` option ('1', 'enabled=1,fstrim_cloned_disks=1', '0', 1) -> on?"""
    value = (config or {}).get("agent")
    if value is None:
        return False
    for part in str(value).split(","):
        k, eq, v = part.strip().partition("=")
        if (not eq and k in ("1", "true", "yes", "on")) or (eq and k == "enabled" and v.strip() in ("1", "true", "yes", "on")):
            return True
    return False


def match_vm(agent_macs: Iterable[str], vms: Iterable[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The VM ({node, vmid, name, macs}) sharing the most MACs with the agent; ties go to the
    lowest (node, vmid) so the answer is stable. None when nothing matches."""
    mine = set(normalize_macs(list(agent_macs or [])))
    if not mine:
        return None
    best = None
    best_key = None
    for vm in vms or []:
        overlap = len(mine & set(vm.get("macs") or []))
        if not overlap:
            continue
        key = (-overlap, str(vm.get("node")), int(vm.get("vmid") or 0))
        if best_key is None or key < best_key:
            best, best_key = vm, key
    if best is None:
        return None
    return {"node": best.get("node"), "vmid": best.get("vmid"), "name": best.get("name")}


# Virtual NIC vendor prefixes (OUI). Only a hint for the UI: it explains why an agent has no
# Proxmox VM (e.g. a VMware Workstation guest), it never links one.
_VIRT_OUIS = {
    "bc:24:11": "Proxmox",
    "52:54:00": "QEMU/KVM",
    "00:0c:29": "VMware", "00:50:56": "VMware", "00:05:69": "VMware", "00:1c:14": "VMware",
    "08:00:27": "VirtualBox",
    "00:15:5d": "Hyper-V",
    "00:16:3e": "Xen",
    "00:1c:42": "Parallels",
}
# Host-side adapters of a hypervisor installed on the machine (VMware Workstation's VMnet1/VMnet8):
# they say nothing about the machine itself being a VM.
_HOST_ADAPTER_PREFIXES = ("00:50:56:c0:",)
# Hypervisors that a Proxmox VM's NIC never comes from (Proxmox itself and plain QEMU are excluded).
# Hyper-V isn't here: a Proxmox Windows guest with WSL/Hyper-V has 00:15:5d vEthernet adapters too.
FOREIGN_VIRT = frozenset({"VMware", "VirtualBox", "Xen", "Parallels"})


def mac_vendor(mac: Any) -> Optional[str]:
    """'VMware' / 'Proxmox' / … for a virtual NIC's MAC, None for anything else."""
    m = normalize_mac(mac)
    return _VIRT_OUIS.get(m[:8]) if m else None


def _nic_macs(agent_macs: Any) -> List[str]:
    """The MACs that can tell what the machine is: globally unique ones (locally administered MACs
    are Docker/bridge/randomised software adapters), minus a hypervisor's host-side adapters."""
    return [m for m in normalize_macs(agent_macs)
            if not int(m[:2], 16) & 0x02 and not m.startswith(_HOST_ADAPTER_PREFIXES)]


def virt_hint(agent_macs: Any) -> Optional[str]:
    """The hypervisor the agent's NICs come from ('VMware', 'Proxmox', …), None for a physical machine
    (any NIC with a non-virtual vendor) or no NICs. Hyper-V vEthernet adapters (WSL, Docker Desktop)
    are skipped unless every NIC is one (then it's a Hyper-V guest)."""
    macs = _nic_macs(agent_macs)
    if not macs:
        return None
    vendors = [mac_vendor(m) for m in macs if mac_vendor(m) != "Hyper-V"]
    if not vendors:
        return "Hyper-V"
    if any(v is None for v in vendors):
        return None
    return vendors[0]


def all_foreign_virt(agent_macs: Any) -> bool:
    """True when the agent's NICs all come from a non-Proxmox hypervisor (VMware, VirtualBox, Xen,
    Parallels): such a machine isn't a Proxmox VM, so the IP fallback isn't worth a guest-agent call."""
    macs = [m for m in _nic_macs(agent_macs) if mac_vendor(m) != "Hyper-V"]
    return bool(macs) and all(mac_vendor(m) in FOREIGN_VIRT for m in macs)


def _ipv4s(values: Any) -> List[str]:
    out: List[str] = []
    for v in values if isinstance(values, (list, tuple)) else []:
        try:
            addr = ipaddress.IPv4Address(str(v).strip())
        except ValueError:
            continue
        if addr.is_loopback or addr.is_link_local or addr.is_unspecified or addr.is_multicast:
            continue
        if str(addr) not in out:
            out.append(str(addr))
    return out


def match_vm_by_ip(agent_ips: Iterable[str], vms: Iterable[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Fallback when no MAC matches (e.g. the guest overrides its MAC, or teams NICs): the VM
    ({node, vmid, name, ips} with the guest agent's IPv4s) sharing the most IPv4s with the agent.
    A tie between VMs is ambiguous -> None (never guess)."""
    mine = set(_ipv4s(list(agent_ips or [])))
    if not mine:
        return None
    scored = []
    for vm in vms or []:
        overlap = len(mine & set(_ipv4s(vm.get("ips") or [])))
        if overlap:
            scored.append((overlap, vm))
    if not scored:
        return None
    scored.sort(key=lambda s: -s[0])
    if len(scored) > 1 and scored[1][0] == scored[0][0]:
        return None
    best = scored[0][1]
    return {"node": best.get("node"), "vmid": best.get("vmid"), "name": best.get("name")}


def link_agents_to_vms(agents: Iterable[Dict[str, Any]], mac_vms: Iterable[Dict[str, Any]],
                       ip_vms: Optional[Iterable[Dict[str, Any]]] = None) -> Dict[str, Optional[Dict[str, Any]]]:
    """{agent id: {node, vmid, name, match: 'mac'|'ip'} or None}. MACs first; then, for agents
    still unlinked, guest-agent IPv4s, skipping VMs another agent already holds by MAC."""
    agents = list(agents or [])
    mac_vms = list(mac_vms or [])
    links: Dict[str, Optional[Dict[str, Any]]] = {}
    taken = set()
    for a in agents:
        vm = match_vm(a.get("macs") or [], mac_vms)
        links[a["id"]] = dict(vm, match="mac") if vm else None
        if vm:
            taken.add((str(vm["node"]), str(vm["vmid"])))
    free = [v for v in (ip_vms or []) if (str(v.get("node")), str(v.get("vmid"))) not in taken]
    for a in agents:
        if links[a["id"]] is None and free and needs_ip_fallback(a):
            vm = match_vm_by_ip(a.get("ips") or [], free)
            links[a["id"]] = dict(vm, match="ip") if vm else None
    return links


def needs_ip_fallback(agent: Dict[str, Any]) -> bool:
    """Worth looking up guest-agent IPs for this (MAC-unlinked) agent?"""
    return bool(_ipv4s(agent.get("ips") or [])) and not all_foreign_virt(agent.get("macs") or [])


# ── hello ────────────────────────────────────────────────────────────────────

INFO_MAX_BYTES = 64 * 1024


def _short(value: Any, limit: int) -> Optional[str]:
    if value is None:
        return None
    s = str(value).strip()
    return s[:limit] if s else None


def parse_iso_datetime(value: Any) -> Optional[datetime]:
    if not isinstance(value, str) or not value.strip():
        return None
    v = value.strip()
    if v.endswith("Z"):
        v = v[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(v)
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _str_list(values: Any, limit: int, item_limit: int) -> List[str]:
    if not isinstance(values, (list, tuple)):
        return []
    out: List[str] = []
    for v in values:
        if isinstance(v, str) and v.strip() and v.strip()[:item_limit] not in out:
            out.append(v.strip()[:item_limit])
        if len(out) >= limit:
            break
    return out


def hello_fields(hello: Dict[str, Any]) -> Dict[str, Any]:
    """The `agents` columns a hello frame updates (§3.1), cleaned and size-capped."""
    os_ = str(hello.get("os") or "").lower()
    return {
        "hostname": _short(hello.get("hostname"), 255),
        "os": os_ if os_ in AGENT_OSES else (_short(os_, 16) or None),
        "os_name": _short(hello.get("os_name"), 128),
        "os_version": _short(hello.get("os_version"), 64),
        "agent_version": _short(hello.get("agent_version"), 32),
        "current_user": _short(hello.get("current_user"), 128),
        "boot_time": parse_iso_datetime(hello.get("boot_time")),
        "macs": normalize_macs(hello.get("macs")),
        "ips": _str_list(hello.get("ips"), 64, 64),
        "capabilities": _str_list(hello.get("capabilities"), 128, 64),
    }


def hello_info(hello: Dict[str, Any], encoded_len: int) -> Dict[str, Any]:
    """The hello kept as `info`; dropped to its basic fields if it is oversized."""
    if encoded_len <= INFO_MAX_BYTES:
        return hello
    keep = ("type", "agent_version", "os", "os_name", "os_version", "hostname", "fqdn",
            "current_user", "users", "boot_time", "macs", "ips", "capabilities", "packaging")
    return {k: hello.get(k) for k in keep if k in hello} | {"truncated": True}


# ── Actions (§3.3) ───────────────────────────────────────────────────────────

class ParamError(ValueError):
    """Bad action or params: the route answers 400."""


AGENT_OSES = ("windows", "linux", "macos")  # macOS: agent 2.7.0 (docs/AGENTS_DESIGN.md §15)
_WIN = frozenset({"windows"})
_WIN_MAC = frozenset({"windows", "macos"})
_MAC = frozenset({"macos"})
# Actions only some OSes have; every other action in ACTIONS runs everywhere. The agent's capabilities decide
# what a given machine really offers; this map only refuses an action on an OS that can never have it.
ACTION_OSES: Dict[str, frozenset] = {
    **{a: _WIN for a in (
        "winupdate.status", "winupdate.run", "rdp.status", "rdp.enable", "rdp.disable", "anydesk.launch",
        # Phase 2: system control (Windows)
        "registry.get", "registry.set", "registry.delete",
        "privacy.get", "privacy.set", "apps.list", "apps.install", "apps.uninstall", "apps.execute",
        "rdp.tunnel",  # Remote Desktop (agent 2.6.0); started only by services/desktop_gateway.py
    )},
    # Windows and macOS (same names and result shapes, so the same cards work)
    **{a: _WIN_MAC for a in (
        "startup.list", "startup.set",  # Windows: Run keys/Startup folders; macOS: launchd jobs
        "message.show",  # Phase 1: a popup in the user's session
        "firewall.get", "firewall.set",  # Windows Defender Firewall profiles; macOS: the application firewall
        "security.audit",  # Phase 3
    )},
    # macOS only (agent 2.7.0)
    **{a: _MAC for a in ("softwareupdate.list", "softwareupdate.install")},
}
# Kept for older callers and checks: the actions only Windows has.
WINDOWS_ONLY = {a for a, oses in ACTION_OSES.items() if oses == _WIN}
ACTIONS = {
    "ping", "sysinfo", "processes.list", "processes.kill", "power.reboot", "shell.run",
    "screenshot", "agent.update",
    "fs.list", "fs.read", "fs.write", "script.run",  # Phase 1: files and scripts (every OS)
    "net.scan",  # Phase 3: network device scan (every OS)
} | set(ACTION_OSES)
INTERPRETERS = ("powershell", "cmd", "bash", "sh", "python", "zsh")
SHELLS = {"windows": ("powershell", "cmd"), "linux": ("bash", "sh"), "macos": ("zsh", "bash", "sh")}
FW_PROFILES = ("Domain", "Private", "Public", "All")
MACOS_FW_PROFILES = ("Application", "All")  # one application firewall
_SU_LABEL_RE = re.compile(r"^[^\x00-\x1f\x7f-][^\x00-\x1f\x7f]{0,199}$")  # softwareupdate labels; never an option
FW_ACTIONS = ("Allow", "Block")
REG_HIVES = ("HKLM", "HKCU", "HKCR", "HKU", "HKCC")
REG_TYPES = ("string", "expand", "dword", "qword", "multi", "binary")
PRIVACY_KEYS = ("telemetry", "advertising_id", "location", "activity_history", "app_diagnostics")
PROTECTED_PIDS = {0, 1, 4}
COMMAND_MAX_CHARS = 8000  # the agent's own cap (PowerShell -EncodedCommand within the Windows command-line limit)
_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_VERSION_RE = re.compile(r"^[0-9A-Za-z][0-9A-Za-z.+_-]{0,31}$")
_KB_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_RDP_SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{16,64}$")   # docs/REMOTE_DESKTOP_DESIGN.md §16.1
_RDP_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{32,128}$")


def _int(params: Dict[str, Any], key: str, default: Optional[int], lo: int, hi: int) -> Optional[int]:
    v = params.get(key, default)
    if v is None:
        return None
    if isinstance(v, bool) or not isinstance(v, int):
        if isinstance(v, float) and v.is_integer():
            v = int(v)
        else:
            raise ParamError(f"{key} must be a whole number")
    if not lo <= v <= hi:
        raise ParamError(f"{key} must be between {lo} and {hi}")
    return v


def _bool(params: Dict[str, Any], key: str, default: Optional[bool]) -> Optional[bool]:
    v = params.get(key, default)
    if v is None:
        return None
    if not isinstance(v, bool):
        raise ParamError(f"{key} must be true or false")
    return v


def _text(params: Dict[str, Any], key: str, max_len: int, required: bool = True) -> Optional[str]:
    v = params.get(key)
    if v is None and not required:
        return None
    if not isinstance(v, str) or not v.strip():
        raise ParamError(f"{key} is required")
    if len(v) > max_len:
        raise ParamError(f"{key} is longer than {max_len} characters")
    return v


def _path(params: Dict[str, Any], key: str = "path") -> str:
    value = _text(params, key, 4096)
    assert value is not None
    if chr(0) in value:
        raise ParamError(f"{key} contains a NUL character")
    return value


def _transfer_src(params: Dict[str, Any]) -> tuple:
    url = _text(params, "url", 2048)
    if not (re.match(r"^https?://", url) or url.startswith("/")):
        raise ParamError("url must be http(s) or a path on this server")
    sha = _text(params, "sha256", 64)
    if not _SHA256_RE.match(sha):
        raise ParamError("sha256 must be 64 hex characters")
    return url, sha.lower()


DEFAULT_WATCHER_DIR = r"C:\lpve-agent\screenshots"
WATCHER_THRESHOLD_MAX = 3600


def validate_agent_config(config: Any) -> Dict[str, Any]:
    """Validate the per-agent config pushed to the agent (Phase 1: the screenshot watcher). Raises ParamError."""
    if config is None:
        return {}
    if not isinstance(config, dict):
        raise ParamError("config must be an object")
    out: Dict[str, Any] = {}
    w = config.get("screenshot_watcher")
    if w is not None:
        if not isinstance(w, dict):
            raise ParamError("screenshot_watcher must be an object")
        thresholds = w.get("thresholds_s", [30, 60, 120])
        if (not isinstance(thresholds, list) or not 1 <= len(thresholds) <= 8
                or not all(isinstance(t, int) and not isinstance(t, bool) and 5 <= t <= WATCHER_THRESHOLD_MAX
                           for t in thresholds)):
            raise ParamError("thresholds_s must be 1-8 integers between 5 and 3600")
        active = w.get("active_delay_s", 1)
        if not isinstance(active, int) or isinstance(active, bool) or not 1 <= active <= 60:
            raise ParamError("active_delay_s must be between 1 and 60")
        min_interval = w.get("min_interval_s", 5)
        if not isinstance(min_interval, int) or isinstance(min_interval, bool) or not 1 <= min_interval <= 3600:
            raise ParamError("min_interval_s must be between 1 and 3600")
        directory = w.get("dir") or DEFAULT_WATCHER_DIR
        if not isinstance(directory, str) or not directory.strip() or len(directory) > 4096 or chr(0) in directory:
            raise ParamError("screenshot_watcher.dir is invalid")
        out["screenshot_watcher"] = {
            "enabled": bool(w.get("enabled", False)),
            "thresholds_s": sorted({int(t) for t in thresholds}),
            "active_delay_s": active,
            "min_interval_s": min_interval,
            "dir": directory,
        }
    # Terminal history recorder (§16). Validation lives in agent_history_pure to avoid an import cycle on
    # agent_settings; it raises HistoryConfigError (a ValueError), re-raised as ParamError here.
    rec = config.get("history_recorder")
    if rec is not None:
        from Modules.services import agent_history_pure
        try:
            out["history_recorder"] = agent_history_pure.validate_recorder(rec)
        except agent_history_pure.HistoryConfigError as exc:
            raise ParamError(str(exc))
    return out


def validate_action(action: Any, params: Any, agent_os: Optional[str],
                    capabilities: Iterable[str]) -> Dict[str, Any]:
    """Check the action exists, the agent supports it and the params fit §3.3; return the
    cleaned params (unknown fields dropped). Raises ParamError."""
    if not isinstance(action, str) or action not in ACTIONS:
        raise ParamError(f"Unknown action: {action!r}")
    if action not in set(capabilities or []):
        raise ParamError(f"This agent does not support {action}")
    oses = ACTION_OSES.get(action)
    if oses is not None and (agent_os or "") not in oses:
        names = {"windows": "Windows", "linux": "Linux", "macos": "macOS"}
        raise ParamError(f"{action} is {' and '.join(names[o] for o in AGENT_OSES if o in oses)} only")
    if params is None:
        params = {}
    if not isinstance(params, dict):
        raise ParamError("params must be an object")
    p = params

    if action in ("ping", "sysinfo", "processes.list", "winupdate.status", "rdp.status",
                  "rdp.disable", "startup.list", "firewall.get", "privacy.get", "apps.list",
                  "security.audit", "softwareupdate.list"):
        return {}
    if action == "softwareupdate.install":
        labels = p.get("labels") or []
        if not isinstance(labels, list) or len(labels) > 100:
            raise ParamError("labels must be a list (max 100)")
        if not all(isinstance(x, str) and _SU_LABEL_RE.match(x) for x in labels):
            raise ParamError("each label must be 1-200 printable characters and not start with '-'")
        return {"labels": list(dict.fromkeys(labels)), "all": bool(_bool(p, "all", False)),
                "restart": bool(_bool(p, "restart", False))}
    if action == "net.scan":
        return {"resolve_names": bool(_bool(p, "resolve_names", False))}
    if action == "processes.kill":
        has_pid, has_name = p.get("pid") is not None, p.get("name") is not None
        if has_pid == has_name:
            raise ParamError("Give either pid or name")
        if has_pid:
            pid = _int(p, "pid", None, 0, 2 ** 31 - 1)
            if pid in PROTECTED_PIDS:
                raise ParamError(f"pid {pid} is a system process")
            return {"pid": pid}
        return {"name": _text(p, "name", 260)}
    if action == "power.reboot":
        return {"delay_s": _int(p, "delay_s", 5, 0, 3600)}
    if action == "shell.run":
        allowed = SHELLS.get(agent_os or "", ())
        shell = p.get("shell") or (allowed[0] if allowed else None)
        if shell not in allowed:
            raise ParamError(f"shell must be one of: {', '.join(allowed) or '(unknown OS)'}")
        return {"shell": shell, "command": _text(p, "command", COMMAND_MAX_CHARS),
                "timeout_s": _int(p, "timeout_s", 300, 1, 3600)}
    if action == "screenshot":
        fmt = p.get("format", "png")
        if fmt != "png":
            raise ParamError("format must be png")
        out = {"format": "png"}
        if p.get("monitor") is not None:  # 1 = primary (the agent's default), 0 = all monitors
            out["monitor"] = _int(p, "monitor", 1, 0, 16)
        return out
    if action == "agent.update":
        url = _text(p, "url", 2048)
        if not (re.match(r"^https?://", url) or url.startswith("/")):
            raise ParamError("url must be http(s) or a path on this server")
        sha = _text(p, "sha256", 64)
        if not _SHA256_RE.match(sha):
            raise ParamError("sha256 must be 64 hex characters")
        version = _text(p, "version", 32)
        if not _VERSION_RE.match(version):
            raise ParamError("Invalid version")
        return {"url": url, "sha256": sha.lower(), "version": version}
    if action == "fs.list":
        return {"path": _path(p)}
    if action == "fs.read":
        cap = 200 * 1024 * 1024
        return {"path": _path(p), "max_bytes": _int(p, "max_bytes", cap, 1, cap)}
    if action == "fs.write":
        url, sha = _transfer_src(p)
        return {"path": _path(p), "url": url, "sha256": sha, "overwrite": bool(_bool(p, "overwrite", False))}
    if action == "script.run":
        interp = p.get("interpreter")
        if interp not in INTERPRETERS:
            raise ParamError(f"interpreter must be one of: {', '.join(INTERPRETERS)}")
        url, sha = _transfer_src(p)
        args = p.get("args") or []
        if not isinstance(args, list) or len(args) > 64 or not all(isinstance(a, str) and len(a) <= 2048 for a in args):
            raise ParamError("args must be a list of up to 64 strings")
        if any(chr(0) in a for a in args):
            raise ParamError("an argument contains a NUL character")
        return {"interpreter": interp, "url": url, "sha256": sha, "args": args,
                "timeout_s": _int(p, "timeout_s", 300, 1, 3600)}
    if action == "message.show":
        buttons = p.get("buttons") or ["ok"]
        if buttons not in (["ok"], ["yes", "no"]):
            raise ParamError('buttons must be ["ok"] or ["yes","no"]')
        return {"title": _text(p, "title", 200), "body": _text(p, "body", 4000),
                "buttons": buttons, "timeout_s": _int(p, "timeout_s", 0, 0, 86400)}
    if action == "firewall.set":
        macos = agent_os == "macos"
        profiles = MACOS_FW_PROFILES if macos else FW_PROFILES
        if p.get("profile") not in profiles:
            raise ParamError(f"profile must be one of: {', '.join(profiles)}")
        out = {"profile": p["profile"]}
        if p.get("enabled") is not None:
            out["enabled"] = bool(_bool(p, "enabled", True))
        for key in ("inbound", "outbound"):
            if p.get(key) is not None:
                if p[key] not in FW_ACTIONS:
                    raise ParamError(f"{key} must be Allow or Block")
                out[key] = p[key]
        if macos and out.get("outbound", "Allow") != "Allow":
            raise ParamError("the macOS application firewall doesn't filter outbound traffic")
        if p.get("stealth") is not None:  # macOS: stealth mode (no answer to pings/probes)
            if not macos:
                raise ParamError("stealth is macOS only")
            out["stealth"] = bool(_bool(p, "stealth", False))
        if len(out) == 1:
            raise ParamError("give at least one of enabled, inbound, outbound" + (", stealth" if macos else ""))
        return out
    if action in ("registry.get", "registry.delete"):
        hive = (p.get("hive") or "").strip().upper()
        if hive not in REG_HIVES:
            raise ParamError(f"hive must be one of: {', '.join(REG_HIVES)}")
        return {"hive": hive, "path": _path(p, "path").lstrip(chr(92)), "name": _text(p, "name", 255, required=False)}
    if action == "registry.set":
        hive = (p.get("hive") or "").strip().upper()
        if hive not in REG_HIVES:
            raise ParamError(f"hive must be one of: {', '.join(REG_HIVES)}")
        if p.get("type") not in REG_TYPES:
            raise ParamError(f"type must be one of: {', '.join(REG_TYPES)}")
        if "value" not in p or not isinstance(p["value"], (str, int, list)) or isinstance(p["value"], bool):
            raise ParamError("value must be a string, integer or list")
        return {"hive": hive, "path": _path(p, "path").lstrip(chr(92)),
                "name": _text(p, "name", 255, required=False) or "", "type": p["type"], "value": p["value"]}
    if action == "privacy.set":
        if p.get("setting") not in PRIVACY_KEYS:
            raise ParamError(f"setting must be one of: {', '.join(PRIVACY_KEYS)}")
        return {"setting": p["setting"], "enabled": bool(_bool(p, "enabled", True))}
    if action in ("apps.install", "apps.uninstall"):
        return {"id": _text(p, "id", 256).strip()}
    if action == "apps.execute":
        args = p.get("args") or []
        if not isinstance(args, list) or len(args) > 64 or not all(isinstance(a, str) and len(a) <= 2048 for a in args):
            raise ParamError("args must be a list of up to 64 strings")
        out = {"path": _path(p, "path"), "args": args, "in_user_session": bool(_bool(p, "in_user_session", True))}
        cwd = _text(p, "cwd", 4096, required=False)
        if cwd:
            out["cwd"] = cwd
        return out
    if action == "winupdate.run":
        ids = p.get("kb_ids", [])
        if ids is None:
            ids = []
        if not isinstance(ids, list) or len(ids) > 200 or not all(isinstance(i, str) and _KB_ID_RE.match(i) for i in ids):
            raise ParamError("kb_ids must be a list of update ids")
        return {"kb_ids": ids}
    if action == "rdp.enable":
        out = {"include_current_user": _bool(p, "include_current_user", True)}
        if p.get("firewall") is not None:  # agent 2.6.0; the agent's own default is true
            out["firewall"] = _bool(p, "firewall", True)
        return out
    if action == "rdp.tunnel":
        sid, token = p.get("session_id"), p.get("token")
        if not isinstance(sid, str) or not _RDP_SESSION_ID_RE.match(sid):
            raise ParamError("session_id is invalid")
        if not isinstance(token, str) or not _RDP_TOKEN_RE.match(token):
            raise ParamError("token is invalid")
        return {"session_id": sid, "token": token}
    if action == "startup.set":
        enabled = _bool(p, "enabled", None)
        if enabled is None:
            raise ParamError("enabled is required")
        return {"id": _text(p, "id", 1024), "enabled": enabled}
    if action == "anydesk.launch":
        return {"install": _bool(p, "install", False)}
    raise ParamError(f"Unknown action: {action!r}")  # pragma: no cover


DEFAULT_DEADLINE_S = 30.0
# The agent's own job deadlines (agent/lpve_agent/actions/__init__.py) + 30 s, so the agent's net fires first
# and reports a real error. Without these, longer actions (script.run, message.show waiting for the user,
# winget, fs transfers) were cut at the 30 s default.
_AGENT_DEADLINES_S = {
    "processes.list": 60, "fs.list": 60, "fs.read": 300, "fs.write": 300, "net.scan": 120, "agent.update": 900,
    "sysinfo": 150, "screenshot": 60, "rdp.status": 60, "rdp.enable": 60, "rdp.disable": 60,
    "startup.list": 60, "startup.set": 60, "anydesk.launch": 600,
    "firewall.get": 60, "firewall.set": 60, "registry.get": 60, "registry.set": 60, "registry.delete": 60,
    "privacy.get": 60, "privacy.set": 60, "apps.list": 120, "apps.install": 1800, "apps.uninstall": 1800,
    "apps.execute": 60, "security.audit": 150,
    "softwareupdate.list": 900, "softwareupdate.install": 7500,  # macOS (agent 2.7.0): 2 h + 5 min
    "rdp.tunnel": 0,  # the agent's own is 25 s and ends at pairing; the backend waits 30 s in total (below)
}


def action_deadline_s(action: str, params: Dict[str, Any]) -> float:
    """§3.4: default 30 s, shell.run its timeout_s + 30, winupdate.run 2 h, winupdate.status 5 min;
    script.run its timeout_s + 90, message.show its timeout_s (0 = a day) + 90; others the agent's own + 30."""
    if action == "shell.run":
        return float(params.get("timeout_s") or 300) + 30.0
    if action == "script.run":
        return float(params.get("timeout_s") or 300) + 90.0
    if action == "message.show":
        return float(params.get("timeout_s") or 86400) + 90.0
    if action == "winupdate.run":
        return 7200.0
    if action == "winupdate.status":
        return 300.0
    if action == "rdp.tunnel":
        return 30.0
    if action in _AGENT_DEADLINES_S:
        return float(_AGENT_DEADLINES_S[action]) + 30.0
    return DEFAULT_DEADLINE_S


def audit_details(agent_id: str, action: str, params: Dict[str, Any]) -> Dict[str, Any]:
    """What the audit log keeps for an action request: name + agent id; for shell.run the
    command text (and shell). Never output, never other params' secrets."""
    d: Dict[str, Any] = {"agent_id": agent_id, "action": action}
    if action == "shell.run":
        d["shell"] = params.get("shell")
        d["command"] = params.get("command")
    elif action == "processes.kill":
        d.update({k: params[k] for k in ("pid", "name") if k in params})
    elif action in ("agent.update",):
        d["version"] = params.get("version")
    elif action in ("startup.set", "winupdate.run", "power.reboot", "rdp.enable", "anydesk.launch",
                    "firewall.set", "softwareupdate.install"):
        d["params"] = params
    elif action == "rdp.tunnel":
        d["session_id"] = params.get("session_id")  # never the token
    return d


# ── Job output buffer ────────────────────────────────────────────────────────

OUTPUT_CAP_BYTES = 2 * 1024 * 1024
STREAMS = ("stdout", "stderr", "progress")


class OutputBuffer:
    """Output chunks with increasing seq numbers. Past `cap` bytes (UTF-8) the oldest chunks
    are dropped and `truncated` is set; seq numbers keep counting so `since` still works."""

    def __init__(self, cap: int = OUTPUT_CAP_BYTES):
        self.cap = cap
        self.size = 0
        self.seq = 0
        self.truncated = False
        self._chunks: Deque[Tuple[int, str, str, int]] = deque()

    def append(self, stream: str, data: str) -> int:
        if stream not in STREAMS:
            stream = "stdout"
        data = data if isinstance(data, str) else str(data)
        n = len(data.encode("utf-8", "replace"))
        if n > self.cap:  # one huge chunk: keep its tail
            raw = data.encode("utf-8", "replace")[-self.cap:]
            data = raw.decode("utf-8", "ignore")
            n = len(data.encode("utf-8"))
            self.truncated = True
        self.seq += 1
        self._chunks.append((self.seq, stream, data, n))
        self.size += n
        while self.size > self.cap and self._chunks:
            _, _, _, dropped = self._chunks.popleft()
            self.size -= dropped
            self.truncated = True
        return self.seq

    def since(self, seq: int = 0) -> List[Dict[str, Any]]:
        return [{"seq": s, "stream": st, "data": d} for s, st, d, _ in self._chunks if s > seq]
