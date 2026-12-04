"""
Pure helpers for app users as real Proxmox users (no network here; checked offline by
.claude/scripts/check_pve_users.py).

A user signs in with a plain name ("gil"); the backend logs in to Proxmox as
"gil@<PROXMOX_USER_REALM>" (default realm "pve"). The app role comes from the user's real
Proxmox privileges (role_from_privileges), so Proxmox enforces it. User Management puts each
user in one group per app role; each group has an ACL on "/" with a Proxmox role:

    admin    -> lpve-admin    -> Administrator     (built in)
    operator -> lpve-operator -> LocalPVEOperator  (created here: VM work, no host settings)
    viewer   -> lpve-viewer   -> PVEAuditor        (built in, read only)
"""
import os
import re
from typing import Dict, Iterable, List, Optional


class UserPayloadError(ValueError):
    """Invalid user-management input (maps to HTTP 400)."""


APP_ROLES = ("admin", "operator", "viewer")
GROUP_OF_ROLE: Dict[str, str] = {"admin": "lpve-admin", "operator": "lpve-operator", "viewer": "lpve-viewer"}
ROLE_OF_GROUP: Dict[str, str] = {g: r for r, g in GROUP_OF_ROLE.items()}
PVE_ROLE_OF_ROLE: Dict[str, str] = {"admin": "Administrator", "operator": "LocalPVEOperator", "viewer": "PVEAuditor"}
OPERATOR_ROLE_ID = "LocalPVEOperator"

# What an operator does in the app: create, clone, configure, power, console, snapshot VMs, add
# disks and NICs, upload ISOs. Names that this Proxmox doesn't know (they changed between
# versions, e.g. VM.Monitor -> VM.GuestAgent.*) are dropped by operator_privileges().
OPERATOR_PRIVS = (
    "VM.Allocate", "VM.Audit", "VM.Backup", "VM.Clone",
    "VM.Config.CDROM", "VM.Config.CPU", "VM.Config.Cloudinit", "VM.Config.Disk", "VM.Config.HWType",
    "VM.Config.Memory", "VM.Config.Network", "VM.Config.Options",
    "VM.Console", "VM.Migrate", "VM.PowerMgmt", "VM.Snapshot", "VM.Snapshot.Rollback",
    "VM.Monitor", "VM.GuestAgent.Audit",
    "Datastore.Audit", "Datastore.AllocateSpace", "Datastore.AllocateTemplate",
    "SDN.Audit", "SDN.Use", "Pool.Audit", "Sys.Audit",
)

_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_USERID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}@[A-Za-z0-9][A-Za-z0-9._-]{0,31}$")


def default_realm() -> str:
    return os.getenv("PROXMOX_USER_REALM", "pve")


def check_username(name: str) -> str:
    """A plain user name: letters, digits, '.', '_' and '-', starting with a letter or digit."""
    name = (name or "").strip()
    if not _NAME_RE.match(name):
        raise UserPayloadError("User name: up to 64 letters, digits, '.', '_' or '-' (no spaces or '@').")
    return name


def check_password(password: str) -> str:
    if not isinstance(password, str) or len(password) < 8:
        raise UserPayloadError("Password: at least 8 characters.")
    if len(password) > 256:
        raise UserPayloadError("Password: at most 256 characters.")
    return password


def check_role(role: str) -> str:
    if role not in APP_ROLES:
        raise UserPayloadError("Role must be admin, operator or viewer.")
    return role


def check_comment(comment: Optional[str]) -> Optional[str]:
    if comment is None or not str(comment).strip():
        return None
    comment = str(comment).strip()
    if len(comment) > 256 or any(ch in comment for ch in "\r\n\t\x00"):
        raise UserPayloadError("Comment: one line, at most 256 characters.")
    return comment


# Proxmox's built-in superuser. A bare "root" means this account, not root@<default realm>.
SUPERUSER = "root@pam"
RESERVED_NAMES = {"root"}


def to_userid(login_name: str, realm: Optional[str] = None) -> str:
    """'gil' -> 'gil@pve'; 'root' -> 'root@pam'; 'root@pam' stays as it is."""
    login_name = (login_name or "").strip()
    if login_name.lower() == "root":
        return SUPERUSER
    if "@" in login_name:
        if not _USERID_RE.match(login_name):
            raise UserPayloadError("Not a valid user@realm.")
        return login_name
    return f"{check_username(login_name)}@{realm or default_realm()}"


def display_name(userid: str, realm: Optional[str] = None) -> str:
    """'gil@pve' -> 'gil' in the default realm; other realms keep theirs ('root@pam')."""
    name, _, user_realm = userid.partition("@")
    return name if user_realm == (realm or default_realm()) else userid


def userid_from_ticket(ticket: str) -> Optional[str]:
    """Proxmox tickets look like PVE:<user@realm>:<hex time>::<signature>."""
    parts = (ticket or "").split(":")
    return parts[1] if len(parts) >= 3 and parts[0] == "PVE" and "@" in parts[1] else None


def role_from_privileges(root: Iterable[str], vms: Iterable[str]) -> str:
    """App role from the user's privileges on '/' and '/vms' (Proxmox enforces the real ones)."""
    root, vms = set(root), set(vms)
    if {"Sys.Modify", "Permissions.Modify", "User.Modify"} <= root:
        return "admin"
    if "VM.PowerMgmt" in root or "VM.PowerMgmt" in vms:
        return "operator"
    return "viewer"


def role_from_groups(groups: Iterable[str]) -> Optional[str]:
    """The app role of a user's lpve-* group (the highest, if somehow in several)."""
    found = {ROLE_OF_GROUP[g] for g in groups if g in ROLE_OF_GROUP}
    for role in APP_ROLES:
        if role in found:
            return role
    return None


def groups_with_role(current: Iterable[str], role: str) -> List[str]:
    """The user's groups with the lpve-* one replaced by `role`'s (other groups kept)."""
    keep = [g for g in current if g and g not in ROLE_OF_GROUP]
    return sorted(set(keep)) + [GROUP_OF_ROLE[check_role(role)]]


def split_groups(value) -> List[str]:
    """Proxmox returns a user's groups as a list or a comma-separated string."""
    if not value:
        return []
    if isinstance(value, str):
        return [g for g in value.split(",") if g]
    return [str(g) for g in value if g]


def operator_privileges(known: Iterable[str]) -> List[str]:
    known = set(known)
    return sorted(p for p in OPERATOR_PRIVS if p in known)
