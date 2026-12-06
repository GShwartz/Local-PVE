"""
Pure validation and payload building for the Datacenter Management pages (2026-12-06):
Storage (storage.cfg), Backup (vzdump jobs), ACME (accounts, plugins, node domains), Permissions
(users, API tokens, groups, pools, roles, ACL) and node Updates (apt repositories).

No I/O: the routes (pve_datacenter, pve_acme, pve_access, pve_updates) call these, and the offline check
.claude/scripts/check_pve_datacenter.py tests them. Every function raises DcPayloadError with a message
meant for the user; the routes turn it into 400 {detail}.
"""
from __future__ import annotations

import base64
import re
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple


class DcPayloadError(ValueError):
    """A bad value from the form (→ 400)."""


# ── Shared ───────────────────────────────────────────────────────────────────
STORAGE_ID_RE = re.compile(r"^[a-z][a-z0-9_.-]*[a-z0-9]$")      # pve-storage-id
CONFIG_ID_RE = re.compile(r"^[a-z][a-z0-9_-]*[a-z0-9]$", re.I)   # pve-configid (job ids, plugin ids)
NODE_RE = re.compile(r"^[a-zA-Z0-9]([a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?$")
_CTRL = re.compile(r"[\x00-\x1f\x7f]")


def _s(v: Any) -> str:
    return "" if v is None else str(v).strip()


def text(v: Any, what: str, max_len: int = 200, required: bool = False, multiline: bool = False) -> Optional[str]:
    s = _s(v)
    if not s:
        if required:
            raise DcPayloadError(f"{what} is required.")
        return None
    if len(s) > max_len:
        raise DcPayloadError(f"{what} is too long (at most {max_len} characters).")
    bad = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]") if multiline else _CTRL
    if bad.search(s):
        raise DcPayloadError(f"{what} contains control characters.")
    return s


def storage_id(v: Any, what: str = "Storage ID") -> str:
    s = _s(v)
    if not STORAGE_ID_RE.match(s) or len(s) > 64:
        raise DcPayloadError(f"{what} must start with a letter and use lower-case letters, digits, '-', '_' or '.' (e.g. backup-nfs).")
    return s


def config_id(v: Any, what: str) -> str:
    s = _s(v)
    if not CONFIG_ID_RE.match(s) or len(s) > 64:
        raise DcPayloadError(f"{what} must start with a letter and use letters, digits, '-' or '_'.")
    return s


def node_name(v: Any) -> str:
    s = _s(v)
    if not NODE_RE.match(s):
        raise DcPayloadError("Unknown node name.")
    return s


def node_list(v: Any) -> Optional[str]:
    """'pve,pve2' or a list → comma string; empty → None (all nodes)."""
    items = v if isinstance(v, (list, tuple)) else [x for x in _s(v).split(",")]
    out = [node_name(x) for x in (str(i).strip() for i in items) if x]
    return ",".join(dict.fromkeys(out)) or None


def vmid_list(v: Any) -> List[int]:
    items = v if isinstance(v, (list, tuple)) else re.split(r"[\s,]+", _s(v))
    out: List[int] = []
    for i in items:
        if i in ("", None):
            continue
        try:
            n = int(str(i).strip())
        except ValueError:
            raise DcPayloadError(f"'{i}' is not a VM/CT ID.")
        if not 100 <= n <= 999_999_999:
            raise DcPayloadError(f"VM/CT ID {n} is out of range (100–999999999).")
        out.append(n)
    return list(dict.fromkeys(out))


def flag(v: Any) -> int:
    return 1 if v in (True, 1, "1", "true", "on", "yes") else 0


def kv_string(s: Any) -> Dict[str, str]:
    """Proxmox property strings 'a=1,b=x' → dict (values may not contain commas)."""
    out: Dict[str, str] = {}
    for part in _s(s).split(","):
        if "=" in part:
            k, val = part.split("=", 1)
            out[k.strip()] = val.strip()
        elif part.strip():
            out.setdefault("_", part.strip())
    return out


# ── Retention (prune-backups) ────────────────────────────────────────────────
KEEP_KEYS = ("keep-last", "keep-hourly", "keep-daily", "keep-weekly", "keep-monthly", "keep-yearly")


def prune_backups(v: Any) -> Optional[str]:
    """{keep-last: 3, keep-daily: 7, …} or {keep-all: true} → 'keep-daily=7,keep-last=3'. Empty → None."""
    if v in (None, "", {}):
        return None
    if isinstance(v, str):
        v = kv_string(v)
    if not isinstance(v, Mapping):
        raise DcPayloadError("Retention must be a set of keep-* values.")
    if flag(v.get("keep-all")):
        return "keep-all=1"
    parts = []
    for k in KEEP_KEYS:
        raw = v.get(k)
        if raw in (None, ""):
            continue
        try:
            n = int(raw)
        except (TypeError, ValueError):
            raise DcPayloadError(f"{k} must be a whole number.")
        if not 0 <= n <= 100_000:
            raise DcPayloadError(f"{k} is out of range.")
        if n:
            parts.append(f"{k}={n}")
    unknown = set(v) - set(KEEP_KEYS) - {"keep-all"}
    if unknown:
        raise DcPayloadError(f"Unknown retention option: {', '.join(sorted(unknown))}.")
    return ",".join(parts) or None


# ── Storage (storage.cfg) ────────────────────────────────────────────────────
# Content types each storage type can hold (what the Add/Edit form offers).
STORAGE_CONTENT: Dict[str, Tuple[str, ...]] = {
    "dir": ("images", "rootdir", "vztmpl", "iso", "backup", "snippets", "import"),
    "nfs": ("images", "rootdir", "vztmpl", "iso", "backup", "snippets", "import"),
    "cifs": ("images", "rootdir", "vztmpl", "iso", "backup", "snippets", "import"),
    "btrfs": ("images", "rootdir", "vztmpl", "iso", "backup", "snippets", "import"),
    "cephfs": ("vztmpl", "iso", "backup", "snippets", "import"),
    "pbs": ("backup",),
    "lvm": ("images", "rootdir"),
    "lvmthin": ("images", "rootdir"),
    "zfspool": ("images", "rootdir"),
    "rbd": ("images", "rootdir"),
    "iscsi": ("images",),
    "iscsidirect": ("images",),
    "zfs": ("images",),
    "esxi": ("import",),
}
# Types the Add form creates (others are shown and edited, created from their own pages/Disks).
ADDABLE = ("dir", "nfs", "cifs", "pbs")
SMB_VERSIONS = ("default", "2.0", "2.1", "3", "3.0", "3.11")
NFS_VERSIONS = ("3", "4", "4.1", "4.2")
_HOST_RE = re.compile(r"^(\[[0-9a-fA-F:.]+\]|[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?)$")
_PATH_RE = re.compile(r"^/[^\x00-\x1f\x7f\s,;=]*$")
_FINGERPRINT_RE = re.compile(r"^([0-9A-Fa-f]{2}:){31}[0-9A-Fa-f]{2}$")


def content_list(stype: str, v: Any) -> str:
    allowed = STORAGE_CONTENT.get(stype, ())
    items = v if isinstance(v, (list, tuple)) else [x for x in _s(v).split(",")]
    items = [str(i).strip() for i in items if str(i).strip()]
    bad = [i for i in items if i not in allowed]
    if bad:
        raise DcPayloadError(f"A {stype} storage can't hold: {', '.join(bad)}.")
    if not items and allowed:
        raise DcPayloadError("Pick at least one content type.")
    return ",".join(dict.fromkeys(items))


def host(v: Any, what: str = "Server") -> str:
    s = _s(v)
    if not _HOST_RE.match(s):
        raise DcPayloadError(f"{what} must be a host name or IP address.")
    return s


def abs_path(v: Any, what: str = "Path") -> str:
    s = _s(v)
    if not _PATH_RE.match(s) or "/../" in s + "/" or len(s) > 255:
        raise DcPayloadError(f"{what} must be an absolute path without spaces, commas or '..'.")
    return s.rstrip("/") or "/"


def build_storage_create(body: Mapping[str, Any]) -> Dict[str, Any]:
    """Body for POST /storage. Secrets (password) pass through but must never be logged/audited."""
    stype = _s(body.get("type"))
    if stype not in ADDABLE:
        raise DcPayloadError(f"Adding a '{stype or '?'}' storage isn't supported here (Directory, NFS, SMB/CIFS or Proxmox Backup Server).")
    out: Dict[str, Any] = {"storage": storage_id(body.get("storage")), "type": stype}
    if stype != "pbs":
        out["content"] = content_list(stype, body.get("content"))
    nodes = node_list(body.get("nodes"))
    if nodes:
        out["nodes"] = nodes
    if flag(body.get("disable")):
        out["disable"] = 1
    if stype == "dir":
        out["path"] = abs_path(body.get("path"))
        if out["path"] in ("/", "/etc", "/usr", "/boot", "/proc", "/sys", "/dev", "/root", "/bin", "/sbin", "/lib"):
            raise DcPayloadError("Pick a dedicated directory, not a system path.")
        if flag(body.get("shared")):
            out["shared"] = 1
    elif stype == "nfs":
        out["server"] = host(body.get("server"))
        out["export"] = abs_path(body.get("export"), "Export")
        ver = _s(body.get("nfs_version"))
        if ver:
            if ver not in NFS_VERSIONS:
                raise DcPayloadError("Unknown NFS version.")
            out["options"] = f"vers={ver}"
    elif stype == "cifs":
        out["server"] = host(body.get("server"))
        share = _s(body.get("share"))
        if not share or not re.match(r"^[^\x00-\x1f\\/:*?\"<>|,;=]{1,80}$", share):
            raise DcPayloadError("Share must be the share's name (no slashes).")
        out["share"] = share
        user = text(body.get("username"), "Username", 64)
        if user:
            out["username"] = user
            out["password"] = _s(body.get("password")) or None
            if not out["password"]:
                raise DcPayloadError("A password is required with a username.")
        dom = text(body.get("domain"), "Domain", 64)
        if dom:
            out["domain"] = dom
        ver = _s(body.get("smbversion"))
        if ver:
            if ver not in SMB_VERSIONS:
                raise DcPayloadError("Unknown SMB version.")
            out["smbversion"] = ver
    elif stype == "pbs":
        out["server"] = host(body.get("server"))
        ds = _s(body.get("datastore"))
        if not re.match(r"^[A-Za-z0-9_][A-Za-z0-9._-]{0,63}$", ds):
            raise DcPayloadError("Datastore must be the datastore's name on the backup server.")
        out["datastore"] = ds
        out["username"] = text(body.get("username"), "Username", 64, required=True)
        if "@" not in out["username"]:
            raise DcPayloadError("Username must include the realm, e.g. backup@pbs.")
        out["password"] = _s(body.get("password")) or None
        if not out["password"]:
            raise DcPayloadError("Password (or API token secret) is required.")
        fp = _s(body.get("fingerprint"))
        if fp:
            if not _FINGERPRINT_RE.match(fp):
                raise DcPayloadError("Fingerprint must be the server's SHA-256 fingerprint (32 hex pairs with ':').")
            out["fingerprint"] = fp
        ns = _s(body.get("namespace"))
        if ns:
            if not re.match(r"^[A-Za-z0-9_][A-Za-z0-9._/-]{0,200}$", ns):
                raise DcPayloadError("Bad namespace.")
            out["namespace"] = ns
        out["content"] = "backup"
    if "backup" in str(out.get("content", "")):
        pb = prune_backups(body.get("prune_backups"))
        if pb:
            out["prune-backups"] = pb
    return out


def build_storage_update(stype: str, body: Mapping[str, Any]) -> Dict[str, Any]:
    """Body for PUT /storage/{id}: content, nodes, enabled, shared (dir), retention. Cleared values → delete=."""
    out: Dict[str, Any] = {}
    delete: List[str] = []
    if "content" in body and STORAGE_CONTENT.get(stype):
        out["content"] = content_list(stype, body.get("content"))
    if "nodes" in body:
        nodes = node_list(body.get("nodes"))
        if nodes:
            out["nodes"] = nodes
        else:
            delete.append("nodes")
    if "enabled" in body:
        if flag(body.get("enabled")):
            delete.append("disable")
        else:
            out["disable"] = 1
    if "shared" in body and stype in ("dir", "lvm", "iscsi", "btrfs"):
        out["shared"] = flag(body.get("shared"))
    if "prune_backups" in body:
        pb = prune_backups(body.get("prune_backups"))
        if pb:
            out["prune-backups"] = pb
        else:
            delete.append("prune-backups")
    if delete:
        out["delete"] = ",".join(delete)
    if body.get("digest"):
        out["digest"] = _s(body["digest"])[:64]
    if not out or set(out) <= {"digest"}:
        raise DcPayloadError("Nothing to change.")
    return out


def shape_storage(s: Mapping[str, Any]) -> Dict[str, Any]:
    """storage.cfg entry for the page (never the password: Proxmox doesn't return it anyway)."""
    content = [c for c in _s(s.get("content")).split(",") if c]
    keep = kv_string(s.get("prune-backups")) if s.get("prune-backups") else {}
    return {
        "storage": s.get("storage"), "type": s.get("type"), "content": content,
        "enabled": not flag(s.get("disable")), "shared": bool(flag(s.get("shared"))),
        "nodes": [n for n in _s(s.get("nodes")).split(",") if n],
        "path": s.get("path"), "server": s.get("server"), "export": s.get("export"), "share": s.get("share"),
        "datastore": s.get("datastore"), "vgname": s.get("vgname"), "thinpool": s.get("thinpool"),
        "pool": s.get("pool"), "username": s.get("username"), "namespace": s.get("namespace"),
        "fingerprint": s.get("fingerprint"), "options": s.get("options"),
        "prune_backups": {k: int(v) for k, v in keep.items() if k in KEEP_KEYS and v.isdigit()} | (
            {"keep-all": 1} if keep.get("keep-all") == "1" else {}),
        "digest": s.get("digest"),
        "addable": s.get("type") in ADDABLE,
        "content_options": list(STORAGE_CONTENT.get(str(s.get("type")), ())),
    }


# ── Backup jobs (/cluster/backup) ────────────────────────────────────────────
BACKUP_MODES = ("snapshot", "suspend", "stop")
COMPRESS = ("zstd", "lzo", "gzip", "0")
SELECTIONS = ("all", "include", "exclude", "pool")
NOTIFICATION_MODES = ("auto", "legacy-sendmail", "notification-system")
_SCHEDULE_RE = re.compile(r"^[A-Za-z0-9 :,./*~+-]{1,128}$")
_EMAIL_RE = re.compile(r"^[^@\s,;]+@[^@\s,;]+\.[^@\s,;]+$")


def schedule(v: Any) -> str:
    s = _s(v)
    if not s or not _SCHEDULE_RE.match(s):
        raise DcPayloadError("Schedule must be a calendar event such as 'sun 01:00', 'daily', '*-*-* 02:30' or 'mon..fri 21:00'.")
    return s


def build_backup_job(body: Mapping[str, Any], create: bool = True) -> Dict[str, Any]:
    """Body for POST /cluster/backup (create) or PUT /cluster/backup/{id} (update; cleared values → delete=)."""
    out: Dict[str, Any] = {}
    delete: List[str] = []
    out["schedule"] = schedule(body.get("schedule"))
    out["storage"] = storage_id(body.get("storage"), "Storage")
    node = _s(body.get("node"))
    if node:
        out["node"] = node_name(node)
    elif not create:
        delete.append("node")
    sel = _s(body.get("selection")) or "all"
    if sel not in SELECTIONS:
        raise DcPayloadError("Selection must be all, include, exclude or pool.")
    if sel == "all":
        out["all"] = 1
        if not create:
            delete += ["vmid", "pool"]
    elif sel == "include":
        ids = vmid_list(body.get("vmids"))
        if not ids:
            raise DcPayloadError("Pick at least one VM or container to back up.")
        out["vmid"] = ",".join(str(i) for i in ids)
        if not create:
            delete += ["all", "exclude", "pool"]
    elif sel == "exclude":
        ids = vmid_list(body.get("vmids"))
        if not ids:
            raise DcPayloadError("Pick at least one VM or container to exclude, or back up all.")
        out["all"] = 1
        out["exclude"] = ",".join(str(i) for i in ids)
        if not create:
            delete += ["vmid", "pool"]
    else:
        pool = _s(body.get("pool"))
        if not re.match(r"^[A-Za-z0-9._-]{1,64}$", pool):
            raise DcPayloadError("Pick a pool.")
        out["pool"] = pool
        if not create:
            delete += ["all", "vmid", "exclude"]
    mode = _s(body.get("mode")) or "snapshot"
    if mode not in BACKUP_MODES:
        raise DcPayloadError("Mode must be snapshot, suspend or stop.")
    out["mode"] = mode
    comp = _s(body.get("compress")) or "zstd"
    if comp not in COMPRESS:
        raise DcPayloadError("Compression must be zstd, lzo, gzip or none.")
    out["compress"] = comp
    out["enabled"] = flag(body.get("enabled", 1))
    comment = text(body.get("comment"), "Comment", 200)
    if comment:
        out["comment"] = comment
    elif not create:
        delete.append("comment")
    notes = text(body.get("notes_template"), "Notes template", 1024)
    if notes:
        out["notes-template"] = notes
    elif not create:
        delete.append("notes-template")
    mails = [m.strip() for m in re.split(r"[,;\s]+", _s(body.get("mailto"))) if m.strip()]
    for m in mails:
        if not _EMAIL_RE.match(m):
            raise DcPayloadError(f"'{m}' isn't an email address.")
    if mails:
        out["mailto"] = ",".join(mails)
        mn = _s(body.get("mailnotification")) or "always"
        if mn not in ("always", "failure"):
            raise DcPayloadError("Send email must be 'always' or 'failure'.")
        out["mailnotification"] = mn
    elif not create:
        delete += ["mailto", "mailnotification"]
    nm = _s(body.get("notification_mode"))
    if nm:
        if nm not in NOTIFICATION_MODES:
            raise DcPayloadError("Unknown notification mode.")
        out["notification-mode"] = nm
    pb = prune_backups(body.get("prune_backups"))
    if pb:
        out["prune-backups"] = pb
    elif not create:
        delete.append("prune-backups")
    if flag(body.get("protected")):
        out["protected"] = 1
    if flag(body.get("repeat_missed")):
        out["repeat-missed"] = 1
    elif not create:
        delete.append("repeat-missed")
    if not create:
        # Proxmox refuses deleting and setting the same key: drop deletes of keys we set.
        delete = [d for d in dict.fromkeys(delete) if d not in out]
        if delete:
            out["delete"] = ",".join(delete)
        if body.get("digest"):
            out["digest"] = _s(body["digest"])[:64]
    return out


def shape_backup_job(j: Mapping[str, Any]) -> Dict[str, Any]:
    if flag(j.get("all")) and j.get("exclude"):
        sel, ids = "exclude", j.get("exclude")
    elif flag(j.get("all")):
        sel, ids = "all", ""
    elif j.get("pool"):
        sel, ids = "pool", ""
    else:
        sel, ids = "include", j.get("vmid")
    keep = kv_string(j.get("prune-backups")) if j.get("prune-backups") else {}
    return {
        "id": j.get("id"), "schedule": j.get("schedule") or j.get("starttime"), "storage": j.get("storage"),
        "node": j.get("node"), "selection": sel,
        "vmids": [int(x) for x in re.split(r"[\s,]+", _s(ids)) if x.isdigit()],
        "pool": j.get("pool"), "mode": j.get("mode") or "snapshot", "compress": _s(j.get("compress")) or "0",
        "enabled": flag(j.get("enabled", 1)) == 1, "comment": j.get("comment"),
        "notes_template": j.get("notes-template"), "mailto": j.get("mailto"),
        "mailnotification": j.get("mailnotification"), "notification_mode": j.get("notification-mode"),
        "prune_backups": {k: int(v) for k, v in keep.items() if k in KEEP_KEYS and v.isdigit()} | (
            {"keep-all": 1} if keep.get("keep-all") == "1" else {}),
        "repeat_missed": flag(j.get("repeat-missed")) == 1,
        "next_run": j.get("next-run"), "digest": j.get("digest"),
    }


# ── ACME ─────────────────────────────────────────────────────────────────────
_DOMAIN_RE = re.compile(r"^(\*\.)?([A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,63}$")


def acme_account(body: Mapping[str, Any]) -> Dict[str, Any]:
    name = config_id(body.get("name") or "default", "Account name")
    contact = _s(body.get("contact"))
    if not _EMAIL_RE.match(contact):
        raise DcPayloadError("Contact must be an email address.")
    directory = _s(body.get("directory"))
    if not re.match(r"^https://[^\s]+$", directory):
        raise DcPayloadError("Directory must be an https:// ACME directory URL.")
    out = {"name": name, "contact": contact, "directory": directory}
    tos = _s(body.get("tos_url"))
    if tos:
        if not re.match(r"^https?://[^\s]+$", tos):
            raise DcPayloadError("Bad terms-of-service URL.")
        out["tos_url"] = tos
    eab_kid, eab_key = _s(body.get("eab_kid")), _s(body.get("eab_hmac_key"))
    if eab_kid or eab_key:
        if not (eab_kid and eab_key):
            raise DcPayloadError("External account binding needs both the key ID and the HMAC key.")
        out["eab-kid"], out["eab-hmac-key"] = eab_kid, eab_key
    return out


def plugin_data(v: Any) -> Optional[str]:
    """'KEY=value' lines (or a dict) → base64 of the lines, as Proxmox wants for DNS plugin `data`."""
    if v in (None, "", {}):
        return None
    if isinstance(v, Mapping):
        lines = [f"{k}={val}" for k, val in v.items()]
    else:
        lines = [ln.strip() for ln in str(v).splitlines() if ln.strip()]
    for ln in lines:
        if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*=.*$", ln) or _CTRL.search(ln):
            raise DcPayloadError(f"Plugin data must be KEY=value lines ('{ln[:40]}').")
    return base64.b64encode(("\n".join(lines) + "\n").encode()).decode()


def decode_plugin_data(v: Any) -> Dict[str, str]:
    """Proxmox returns `data` as plain KEY=value lines; keys only for the page (values may be secrets)."""
    out: Dict[str, str] = {}
    for ln in _s(v).splitlines():
        if "=" in ln:
            k = ln.split("=", 1)[0].strip()
            out[k] = "••••••"
    return out


def acme_plugin(body: Mapping[str, Any], create: bool = True) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    if create:
        out["id"] = config_id(body.get("id"), "Plugin ID")
        ptype = _s(body.get("type")) or "dns"
        if ptype not in ("dns", "standalone"):
            raise DcPayloadError("Plugin type must be dns or standalone.")
        out["type"] = ptype
    else:
        ptype = _s(body.get("type")) or "dns"
    if ptype == "dns":
        api = _s(body.get("api"))
        if not re.match(r"^[a-z0-9_]{2,40}$", api):
            raise DcPayloadError("Pick the DNS API.")
        out["api"] = api
        data = plugin_data(body.get("data"))
        if data:
            out["data"] = data
        elif create:
            raise DcPayloadError("DNS plugins need their API credentials (KEY=value lines).")
        delay = body.get("validation_delay")
        if delay not in (None, ""):
            try:
                d = int(delay)
            except (TypeError, ValueError):
                raise DcPayloadError("Validation delay must be seconds.")
            if not 0 <= d <= 172800:
                raise DcPayloadError("Validation delay is out of range (0–172800 s).")
            out["validation-delay"] = d
        alias = _s(body.get("alias"))
        if alias:
            if not _DOMAIN_RE.match(alias):
                raise DcPayloadError("Alias must be a domain name.")
            out["alias"] = alias
    if "disable" in body:
        out["disable"] = flag(body.get("disable"))
    nodes = node_list(body.get("nodes"))
    if nodes:
        out["nodes"] = nodes
    if not create and body.get("digest"):
        out["digest"] = _s(body["digest"])[:64]
    return out


def acme_domains(entries: Any) -> Dict[str, str]:
    """[{domain, plugin?}] → {'acmedomain0': 'domain=x[,plugin=y]', …} (max 6, Proxmox's limit)."""
    if not isinstance(entries, list):
        raise DcPayloadError("Domains must be a list.")
    if len(entries) > 6:
        raise DcPayloadError("At most 6 domains per node.")
    out: Dict[str, str] = {}
    seen = set()
    for i, e in enumerate(entries):
        dom = _s((e or {}).get("domain")).lower()
        if not _DOMAIN_RE.match(dom):
            raise DcPayloadError(f"'{dom or '?'}' isn't a domain name.")
        if dom in seen:
            raise DcPayloadError(f"{dom} is listed twice.")
        seen.add(dom)
        plugin = _s((e or {}).get("plugin"))
        if dom.startswith("*.") and not plugin:
            raise DcPayloadError("A wildcard domain needs a DNS plugin.")
        val = f"domain={dom}"
        if plugin:
            val += f",plugin={config_id(plugin, 'Plugin')}"
        out[f"acmedomain{i}"] = val
    return out


def parse_node_acme(cfg: Mapping[str, Any]) -> Dict[str, Any]:
    """Node config → {account, domains:[{domain, plugin}]} (acmedomainN + the legacy `acme` domains list)."""
    acme = kv_string(cfg.get("acme")) if cfg.get("acme") else {}
    domains = []
    for i in range(6):
        v = cfg.get(f"acmedomain{i}")
        if v:
            d = kv_string(v)
            domains.append({"domain": d.get("domain") or d.get("_"), "plugin": d.get("plugin") or "standalone", "key": f"acmedomain{i}"})
    for dom in [x for x in _s(acme.get("domains")).split(";") if x]:
        domains.append({"domain": dom, "plugin": "standalone", "key": "acme"})
    return {"account": acme.get("account") or "default", "domains": domains, "digest": cfg.get("digest")}


# ── Access: users, tokens, groups, pools, roles, ACL ─────────────────────────
USERID_RE = re.compile(r"^[^\s:/@]{1,64}@[A-Za-z][A-Za-z0-9.\-_]{1,31}$")
GROUP_RE = re.compile(r"^[A-Za-z0-9.\-_]{1,64}$")
POOL_RE = re.compile(r"^[A-Za-z0-9.\-_/]{1,64}$")
ROLE_RE = re.compile(r"^[A-Za-z0-9.\-_]{1,64}$")
TOKEN_RE = re.compile(r"^[A-Za-z][A-Za-z0-9.\-_]{1,63}$")
ACL_PATH_RE = re.compile(r"^/([A-Za-z0-9.\-_]+(/[A-Za-z0-9.\-_]+)*)?$")


def userid(v: Any) -> str:
    s = _s(v)
    if not USERID_RE.match(s):
        raise DcPayloadError("User ID must be name@realm (e.g. alice@pve).")
    return s


def groupid(v: Any) -> str:
    s = _s(v)
    if not GROUP_RE.match(s):
        raise DcPayloadError("Group name may use letters, digits, '.', '-' and '_'.")
    return s


def poolid(v: Any) -> str:
    s = _s(v)
    if not POOL_RE.match(s) or s.startswith("/"):
        raise DcPayloadError("Pool name may use letters, digits, '.', '-', '_' (and '/' for nested pools).")
    return s


def roleid(v: Any) -> str:
    s = _s(v)
    if not ROLE_RE.match(s):
        raise DcPayloadError("Role name may use letters, digits, '.', '-' and '_'.")
    return s


def tokenid(v: Any) -> str:
    s = _s(v)
    if not TOKEN_RE.match(s):
        raise DcPayloadError("Token ID must start with a letter (letters, digits, '.', '-', '_').")
    return s


def acl_path(v: Any) -> str:
    s = _s(v) or "/"
    if not ACL_PATH_RE.match(s):
        raise DcPayloadError("Path must look like /, /vms/100, /storage/local, /pool/name or /sdn/zones/x.")
    return s


def expire(v: Any) -> int:
    """Epoch seconds, 0 = never. Accepts a number or ''."""
    if v in (None, "", 0, "0"):
        return 0
    try:
        n = int(v)
    except (TypeError, ValueError):
        raise DcPayloadError("Expiry must be a date.")
    if n < 0:
        raise DcPayloadError("Expiry must be a date.")
    return n


def build_user(body: Mapping[str, Any], create: bool = True) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    if create:
        out["userid"] = userid(body.get("userid"))
        pw = body.get("password")
        if pw not in (None, ""):
            if not out["userid"].endswith("@pve"):
                raise DcPayloadError("Only users of the Proxmox VE realm (@pve) get a password here.")
            if len(str(pw)) < 8:
                raise DcPayloadError("The password needs at least 8 characters.")
            out["password"] = str(pw)
    # PUT /access/users has no `delete`: an empty value clears a field.
    for key, field, max_len in (("firstname", "First name", 64), ("lastname", "Last name", 64), ("comment", "Comment", 200)):
        val = text(body.get(key), field, max_len)
        if val:
            out[key] = val
        elif not create and key in body:
            out[key] = ""
    email = _s(body.get("email"))
    if email:
        if not _EMAIL_RE.match(email):
            raise DcPayloadError("Email isn't an email address.")
        out["email"] = email
    elif not create and "email" in body:
        out["email"] = ""
    if "groups" in body:
        groups = body.get("groups") or []
        if not isinstance(groups, list):
            raise DcPayloadError("Groups must be a list.")
        out["groups"] = ",".join(groupid(g) for g in groups)
    if "enable" in body:
        out["enable"] = flag(body.get("enable"))
    if "expire" in body:
        out["expire"] = expire(body.get("expire"))
    return out


def build_token(body: Mapping[str, Any], create: bool = True) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    if "privsep" in body or create:
        out["privsep"] = flag(body.get("privsep", 1))
    if "expire" in body:
        out["expire"] = expire(body.get("expire"))
    c = text(body.get("comment"), "Comment", 200)
    if c:
        out["comment"] = c
    return out


def build_role_privs(privs: Any, known: Iterable[str]) -> str:
    items = privs if isinstance(privs, list) else [p for p in _s(privs).split(",")]
    items = [str(p).strip() for p in items if str(p).strip()]
    known_set = set(known)
    bad = [p for p in items if p not in known_set]
    if bad:
        raise DcPayloadError(f"Unknown privilege: {', '.join(bad[:5])}.")
    if not items:
        raise DcPayloadError("Pick at least one privilege.")
    return ",".join(sorted(set(items)))


def build_acl(body: Mapping[str, Any], delete: bool = False) -> Dict[str, Any]:
    out: Dict[str, Any] = {"path": acl_path(body.get("path")), "roles": roleid(body.get("role") or body.get("roles"))}
    kind = _s(body.get("kind")) or "group"
    who = _s(body.get("ugid") or body.get("who"))
    if kind == "user":
        out["users"] = userid(who)
    elif kind == "group":
        out["groups"] = groupid(who)
    elif kind == "token":
        if not re.match(r"^[^\s:/@]{1,64}@[A-Za-z][A-Za-z0-9.\-_]{1,31}![A-Za-z][A-Za-z0-9.\-_]{1,63}$", who):
            raise DcPayloadError("Token must be user@realm!tokenid.")
        out["tokens"] = who
    else:
        raise DcPayloadError("Pick a user, group or API token.")
    if delete:
        out["delete"] = 1
    else:
        out["propagate"] = flag(body.get("propagate", 1))
    return out


def protected_user(uid: str, service_user: str) -> Optional[str]:
    """Why this user can't be changed/removed from the app, or None."""
    if uid == "root@pam":
        return "root@pam is Proxmox's built-in superuser; manage it on the host."
    if uid == service_user:
        return f"{uid} is the app's own Proxmox account; changing it here could lock the app out."
    return None


def protected_role(role: Mapping[str, Any]) -> Optional[str]:
    if flag(role.get("special")):
        return "Built-in roles can't be changed."
    if str(role.get("roleid", "")).startswith("LocalPVE"):
        return "This role is managed by Local-PVE (User Management)."
    return None


def protected_group(gid: str) -> Optional[str]:
    if gid in ("lpve-admin", "lpve-operator", "lpve-viewer"):
        return "This group is managed by Local-PVE (User Management)."
    return None


# ── Node updates: apt repositories ───────────────────────────────────────────
STANDARD_REPOS = ("enterprise", "no-subscription", "test", "ceph-squid-enterprise", "ceph-squid-no-subscription",
                  "ceph-squid-test", "ceph-reef-enterprise", "ceph-reef-no-subscription", "ceph-reef-test")


def repo_toggle(body: Mapping[str, Any]) -> Dict[str, Any]:
    path = _s(body.get("path"))
    if not re.match(r"^/etc/apt/(sources\.list|sources\.list\.d/[A-Za-z0-9._-]+\.(list|sources))$", path):
        raise DcPayloadError("Unknown repository file.")
    try:
        index = int(body.get("index"))
    except (TypeError, ValueError):
        raise DcPayloadError("Unknown repository entry.")
    if not 0 <= index <= 1000:
        raise DcPayloadError("Unknown repository entry.")
    out = {"path": path, "index": index, "enabled": flag(body.get("enabled"))}
    if body.get("digest"):
        out["digest"] = _s(body["digest"])[:128]
    return out


def repo_handle(v: Any, offered: Optional[Iterable[str]] = None) -> str:
    """A standard repository handle; checked against what the node offers when known (Proxmox's list varies)."""
    s = _s(v)
    if not re.match(r"^[a-z0-9][a-z0-9-]{1,63}$", s) or (offered is not None and s not in set(offered)):
        raise DcPayloadError("Unknown standard repository.")
    return s


PACKAGE_RE = re.compile(r"^[a-z0-9][a-z0-9+.\-]{0,127}$")


def package_name(v: Any) -> str:
    s = _s(v)
    if not PACKAGE_RE.match(s):
        raise DcPayloadError("Unknown package name.")
    return s


TERM_CMDS = ("upgrade", "ceph_install", "login")
CEPH_VERSIONS = ("squid", "reef", "tentacle")
CEPH_REPOS = ("enterprise", "no-subscription", "test")


def term_command(cmd: Any, opts: Any) -> Tuple[str, Optional[str]]:
    """termproxy cmd + cmd-opts. Only the three commands Proxmox's own UI uses; options only for ceph_install."""
    c = _s(cmd) or "upgrade"
    if c not in TERM_CMDS:
        raise DcPayloadError("Unknown terminal command.")
    if c != "ceph_install":
        return c, None
    o = opts if isinstance(opts, Mapping) else {}
    ver = _s(o.get("version")) or "squid"
    repo = _s(o.get("repository")) or "no-subscription"
    if ver not in CEPH_VERSIONS or repo not in CEPH_REPOS:
        raise DcPayloadError("Unknown Ceph version or repository.")
    # Proxmox splits cmd-opts on NUL ("Encoded as null terminated strings"); spaces would reach pveceph as one word.
    return c, "\0".join(("--version", ver, "--repository", repo))
