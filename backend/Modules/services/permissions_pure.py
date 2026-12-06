"""
Role-based access (2026-12-05): what each role may do, and the per-user permissions an admin gives operators.

- admin    - everything.
- operator - the permissions an admin ticked for that user in User Management (table `user_permissions`);
             an operator with no saved row gets DEFAULT_OPERATOR (what operators could do before this).
- viewer   - read-only: no permission at all. Viewers (and everyone) may still run the agent status reads in
             STATUS_READS, so the agent cards can show data.

Some things stay admin-only and are never grantable (users, audit log, enrollment tokens, settings, the
datacenter/node firewall...): those routes keep their own admin checks.

`route_permission(method, path)` maps the Proxmox-facing routes (main.py, firewall, console, SSH) to a permission;
main.PermissionGate enforces it before the route runs. The agents and desktop routes check in the route, because
the permission depends on the body (the agent action, the desktop target).

Pure: no I/O, imported by the offline checks.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional, Tuple

ROLES = ("admin", "operator", "viewer")

# (key, group, label, description). The order is the order in the editor.
PERMISSIONS: Tuple[Tuple[str, str, str, str], ...] = (
    ("vm.power", "Virtual machines", "Power", "Start, shut down, stop, reboot, reset, suspend and resume VMs (row buttons and the console's Power menu)."),
    ("vm.console", "Virtual machines", "Console", "Open a VM's console (screen and keyboard)."),
    ("vm.create", "Virtual machines", "Create VMs", "Create VMs and upload ISO images."),
    ("vm.clone", "Virtual machines", "Clone", "Clone VMs and disks."),
    ("vm.delete", "Virtual machines", "Remove VMs", "Delete VMs and their disks."),
    ("vm.snapshots", "Virtual machines", "Snapshots", "Take, revert and delete snapshots."),
    ("vm.disks", "Virtual machines", "Disks", "Add, remove, activate and grow disks."),
    ("vm.network", "Virtual machines", "Network", "Add, change and remove network cards."),
    ("vm.config", "Virtual machines", "Settings and notes", "Change VM settings, notes and disk notes."),
    ("vm.firewall", "Virtual machines", "VM firewall", "Change a VM's firewall options, rules and NIC firewall flags."),
    ("vm.ssh", "Virtual machines", "Remote SSH", "Open SSH sessions to Linux VMs (the VM's own login is still needed)."),
    ("vm.desktop", "Virtual machines", "Remote desktop (VMs)", "Open remote desktop to Windows VMs directly (no agent)."),
    ("ct.power", "Containers", "Power", "Start, shut down, stop and reboot LXC containers."),
    ("ct.console", "Containers", "Console", "Open a container's console."),
    ("ct.create", "Containers", "Create containers", "Create LXC containers and download container templates."),
    ("ct.delete", "Containers", "Remove containers", "Delete stopped containers and their disks."),
    ("ct.snapshots", "Containers", "Snapshots", "Take, revert and delete container snapshots."),
    ("agent.shell", "Agents", "Command shell and scripts", "Run commands and scripts on agents (as SYSTEM/root)."),
    ("agent.files", "Agents", "Files", "Browse, upload and download files on agents."),
    ("agent.screenshot", "Agents", "Screenshots", "Take screenshots and set up the screenshot watcher."),
    ("agent.processes", "Agents", "End processes", "End processes on agents (everyone can see the list)."),
    ("agent.power", "Agents", "Reboot", "Reboot agent machines."),
    ("agent.updates", "Agents", "Updates", "Install Windows/macOS updates and update the agent itself."),
    ("agent.system", "Agents", "System settings", "Change firewall, privacy, registry, startup apps and RDP settings."),
    ("agent.apps", "Agents", "Applications", "Install, uninstall and run applications."),
    ("agent.message", "Agents", "Popup messages", "Show popup messages to the signed-in user."),
    ("agent.network", "Agents", "Network scan and audit", "Scan the agent's network and run the security audit."),
    ("agent.desktop", "Agents", "Remote desktop (agents)", "Open remote desktop through an agent."),
)
PERMISSION_KEYS: Tuple[str, ...] = tuple(p[0] for p in PERMISSIONS)
_KEYS = frozenset(PERMISSION_KEYS)

# What an operator could do before per-user permissions: the VM features Proxmox gave LocalPVEOperator, no agents.
DEFAULT_OPERATOR: Tuple[str, ...] = (
    "vm.power", "vm.console", "vm.create", "vm.clone", "vm.delete", "vm.snapshots", "vm.disks", "vm.network",
    "vm.config", "vm.ssh",
    # Containers (2026-12-05): what operators get for VMs, for containers.
    "ct.power", "ct.console", "ct.create", "ct.delete", "ct.snapshots",
)

# Agent actions any signed-in role may run: they only read status, nothing private (no files, screen, registry).
STATUS_READS = frozenset({
    "ping", "sysinfo", "processes.list", "winupdate.status", "softwareupdate.list", "rdp.status",
    "startup.list", "firewall.get", "privacy.get", "apps.list",
})

ACTION_PERMISSION: Dict[str, str] = {
    "shell.run": "agent.shell", "script.run": "agent.shell",
    "fs.list": "agent.files", "fs.read": "agent.files", "fs.write": "agent.files",
    "screenshot": "agent.screenshot",
    "processes.kill": "agent.processes",
    "power.reboot": "agent.power",
    "winupdate.run": "agent.updates", "softwareupdate.install": "agent.updates", "agent.update": "agent.updates",
    "firewall.set": "agent.system", "privacy.set": "agent.system", "registry.get": "agent.system",
    "registry.set": "agent.system", "registry.delete": "agent.system", "startup.set": "agent.system",
    "rdp.enable": "agent.system", "rdp.disable": "agent.system",
    "apps.install": "agent.apps", "apps.uninstall": "agent.apps", "apps.execute": "agent.apps",
    "anydesk.launch": "agent.apps",
    "message.show": "agent.message",
    "net.scan": "agent.network", "security.audit": "agent.network",
    "rdp.tunnel": "agent.desktop",
}

ADMIN = "admin"  # a route_permission() answer: admins only, not grantable


class PermissionPayloadError(ValueError):
    """A bad permission list from the editor."""


def normalize(perms: Any) -> List[str]:
    """Known keys only, in catalog order, no duplicates (stored rows and old clients)."""
    if not isinstance(perms, (list, tuple, set, frozenset)):
        return []
    have = {p for p in perms if isinstance(p, str)}
    return [k for k in PERMISSION_KEYS if k in have]


def validate(perms: Any) -> List[str]:
    """The editor's list: every entry must be a known key."""
    if not isinstance(perms, list) or len(perms) > len(PERMISSION_KEYS) * 2:
        raise PermissionPayloadError("permissions must be a list of permission names")
    bad = [p for p in perms if not isinstance(p, str) or p not in _KEYS]
    if bad:
        raise PermissionPayloadError(f"Unknown permission: {', '.join(str(b)[:40] for b in bad[:5])}")
    return normalize(perms)


def effective(role: Optional[str], stored: Optional[Iterable[str]]) -> List[str]:
    """The permissions a user really has: all for admins, none for viewers, the saved list (else defaults) for operators."""
    if role == "admin":
        return list(PERMISSION_KEYS)
    if role != "operator":
        return []
    return normalize(list(stored)) if stored is not None else list(DEFAULT_OPERATOR)


def allowed(role: Optional[str], perms: Iterable[str], key: str) -> bool:
    if role == "admin":
        return True
    if key == ADMIN:
        return False
    return role == "operator" and key in set(perms)


def action_permission(action: str) -> Optional[str]:
    """None: a status read anyone may run. Unknown actions need the admin (validate_action refuses them anyway)."""
    if action in STATUS_READS:
        return None
    return ACTION_PERMISSION.get(action, ADMIN)


def catalog() -> Dict[str, Any]:
    return {
        "permissions": [{"key": k, "group": g, "label": l, "description": d} for k, g, l, d in PERMISSIONS],
        "defaults": list(DEFAULT_OPERATOR),
        "status_reads": sorted(STATUS_READS),
    }


def user_key(username: Any) -> str:
    """Rows are keyed by the display name in lower case ('gil', 'root@pam'); 'root' signs in as root@pam."""
    n = str(username or "").strip().lower()
    return "root@pam" if n == "root" else n


# ── Proxmox-facing routes ────────────────────────────────────────────────────
_SEG = r"[^/]+"
_VM = rf"/vm/{_SEG}/qemu/{_SEG}"
_POWER_ACTIONS = "start|stop|shutdown|reboot|reset|suspend|resume|hibernate"
_CT = rf"/lxc/{_SEG}/\d+"

# (methods, path regex, permission). First match wins; GETs of these paths are reads (no rule), except the WebSockets.
_RULES: Tuple[Tuple[frozenset, "re.Pattern[str]", str], ...] = tuple(
    (frozenset(m.split()), re.compile(rf"^{p}$"), perm) for m, p, perm in (
        ("POST", rf"{_VM}/({_POWER_ACTIONS})", "vm.power"),
        ("POST", rf"{_VM}/vncproxy", "vm.console"),
        ("POST", rf"/console/{_SEG}/{_SEG}/vncproxy", "vm.console"),
        ("GET", rf"/console/{_SEG}/{_SEG}", "vm.console"),
        ("WS", rf"/ws/console/{_SEG}/{_SEG}", "vm.console"),
        ("WS", rf"/ws/ssh/{_SEG}/{_SEG}", "vm.ssh"),
        ("POST", rf"{_VM}/update_config", "vm.config"),
        ("PUT", rf"/vm/{_SEG}/{_SEG}/metadata", "vm.config"),
        ("PUT", rf"/vm/{_SEG}/{_SEG}/disk/{_SEG}/metadata", "vm.config"),
        ("POST", rf"{_VM}/clone", "vm.clone"),
        ("POST", rf"{_VM}/clone-disk", "vm.clone"),
        ("POST", rf"{_VM}/snapshot", "vm.snapshots"),
        ("POST", rf"{_VM}/snapshot/{_SEG}/revert", "vm.snapshots"),
        ("DELETE", rf"{_VM}/snapshot/{_SEG}", "vm.snapshots"),
        ("POST", rf"{_VM}/add-disk", "vm.disks"),
        ("DELETE", rf"{_VM}/disk/{_SEG}", "vm.disks"),
        ("POST", rf"{_VM}/activate-unused-disk/{_SEG}", "vm.disks"),
        ("POST", rf"{_VM}/disk/{_SEG}/expand", "vm.disks"),
        ("PUT DELETE", rf"{_VM}/network", "vm.network"),
        ("POST PUT PATCH DELETE", rf"{_VM}/firewall(/.*)?", "vm.firewall"),
        ("DELETE", rf"{_VM}", "vm.delete"),
        ("POST", rf"/vm/{_SEG}/upload-iso", "vm.create"),
        ("POST", rf"/vm/{_SEG}/check", "vm.create"),
        ("POST", rf"/vm/{_SEG}", "vm.create"),
        ("POST", rf"/user/{_SEG}/vm-configs", "vm.create"),
        # Containers
        ("POST", rf"{_CT}/(start|shutdown|stop|reboot)", "ct.power"),
        ("POST", rf"{_CT}/vncproxy", "ct.console"),
        ("WS", rf"/ws/lxc-console/{_SEG}/{_SEG}", "ct.console"),
        ("POST", rf"{_CT}/snapshot", "ct.snapshots"),
        ("POST", rf"{_CT}/snapshot/{_SEG}/revert", "ct.snapshots"),
        ("DELETE", rf"{_CT}/snapshot/{_SEG}", "ct.snapshots"),
        ("DELETE", rf"{_CT}", "ct.delete"),
        ("POST", rf"/lxc/{_SEG}(/catalog/download)?", "ct.create"),
        ("POST PUT PATCH DELETE", rf"/lxc/.*", ADMIN),  # any other container write: admins until it is mapped
        # Admin-only, not grantable
        ("POST PUT PATCH DELETE", r"/firewall/.*", ADMIN),
        ("POST PUT PATCH DELETE", r"/integrations/.*", ADMIN),  # tools host runs (the routes check too)
        ("GET", r"/integrations/tools-host/runs(/.*)?", ADMIN),  # run logs
        ("POST", r"/storage", ADMIN),
        # Datacenter / PVE Management pages (2026-12-06): every write and the node shell are admin-only
        ("POST PUT PATCH DELETE", r"/pve/.*", ADMIN),
        ("WS", r"/ws/pve-shell/.*", ADMIN),
        ("GET POST", r"/users", ADMIN),
        ("PATCH DELETE", rf"/users/{_SEG}", ADMIN),
        ("GET", r"/audit-log", ADMIN),
        ("POST", r"/auth/refresh", ADMIN),
    )
)


def route_permission(method: str, path: str) -> Optional[str]:
    """The permission a request needs ('admin' = admins only), or None (reads and routes that check themselves).
    `method` is the HTTP method, or 'WS' for a WebSocket."""
    m = (method or "").upper()
    for methods, rx, perm in _RULES:
        if m in methods and rx.match(path or ""):
            return perm
    return None


def label(key: str) -> str:
    for k, _g, l, _d in PERMISSIONS:
        if k == key:
            return l
    return "an administrator" if key == ADMIN else key


def refusal(key: str) -> str:
    if key == ADMIN:
        return "This needs an administrator."
    return f"You don't have the “{label(key)}” permission. Ask an administrator."
