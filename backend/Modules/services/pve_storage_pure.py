"""
Pure helpers for PVE Management → per-node storage views (routes/pve_storage.py, 2026-12-06).

No I/O here, so the offline check (.claude/scripts/check_pve_storage.py) can test every rule:
- which tabs a storage gets from its content types (Summary and Permissions always);
- volume ids (`storage:path`): parsing, "belongs to this storage", owner VMID, backup guest type;
- content list rows shaped for the tables (size, date, notes, protected, owner);
- whether a VM disk / CT volume may be deleted (never while its owner's config or a snapshot uses it,
  never while a linked clone uses it as its base);
- upload file names (normalized like Proxmox does), checksums, the size cap, download URLs (http/https only);
- the template catalog (aplinfo) and the storage's ACL entries.
Every validator raises ValueError with a sentence the route turns into a 400.
"""
from __future__ import annotations

import os
import re
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple
from urllib.parse import urlsplit

# ── Tabs ────────────────────────────────────────────────────────────────────
# (tab id, Proxmox content type, label). Summary and Permissions are always there.
CONTENT_TABS: List[Tuple[str, str, str]] = [
    ("backups", "backup", "Backups"),
    ("vm-disks", "images", "VM Disks"),
    ("ct-volumes", "rootdir", "CT Volumes"),
    ("iso", "iso", "ISO Images"),
    ("templates", "vztmpl", "CT Templates"),
    ("import", "import", "Import"),
    ("snippets", "snippets", "Snippets"),
]
KNOWN_CONTENT = {c for _, c, _ in CONTENT_TABS}
TAB_CONTENT = {t: c for t, c, _ in CONTENT_TABS}


def content_list(v: Any) -> List[str]:
    """'iso,backup' or ['iso', 'backup'] → sorted unique list."""
    items = v if isinstance(v, (list, tuple)) else str(v or "").split(",")
    return sorted({str(c).strip() for c in items if str(c).strip()})


def tabs_for(content: Any) -> List[str]:
    have = set(content_list(content))
    return ["summary"] + [t for t, c, _ in CONTENT_TABS if c in have] + ["permissions"]


# ── Names ───────────────────────────────────────────────────────────────────
_NODE_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,62}[A-Za-z0-9])?$")
_STORAGE_RE = re.compile(r"^[A-Za-z][A-Za-z0-9._-]{0,98}[A-Za-z0-9]$|^[A-Za-z]$")


def check_node(node: str) -> str:
    if not isinstance(node, str) or not _NODE_RE.match(node):
        raise ValueError("That isn't a valid node name.")
    return node


def check_storage(storage: str) -> str:
    if not isinstance(storage, str) or not _STORAGE_RE.match(storage):
        raise ValueError("That isn't a valid storage id.")
    return storage


def check_content(content: str, allowed: Iterable[str] = KNOWN_CONTENT) -> str:
    if content not in set(allowed):
        raise ValueError(f"Unknown content type '{content}'.")
    return content


# ── Volume ids ──────────────────────────────────────────────────────────────
def parse_volid(volid: str) -> Tuple[str, str]:
    """'local:iso/x.iso' → ('local', 'iso/x.iso'). ValueError when it isn't storage:name."""
    if not isinstance(volid, str) or ":" not in volid:
        raise ValueError("A volume id looks like storage:name.")
    sid, _, name = volid.partition(":")
    if not sid or not name:
        raise ValueError("A volume id looks like storage:name.")
    return sid, name


def check_volid(volid: str, storage: str) -> str:
    """The volume must be on this storage, with no control characters or '..' path parts."""
    if not isinstance(volid, str) or len(volid) > 1024:
        raise ValueError("The volume id is missing or too long.")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in volid):
        raise ValueError("The volume id contains control characters.")
    sid, name = parse_volid(volid)
    if sid != storage:
        raise ValueError(f"The volume {volid} isn't on storage {storage}.")
    if ".." in name.split("/") or name.startswith("/"):
        raise ValueError("The volume id can't contain '..' or start with '/'.")
    return volid


def volume_name(volid: str) -> str:
    """The short name shown in tables: 'local:iso/x.iso' → 'x.iso', 'local-lvm:vm-100-disk-0' → 'vm-100-disk-0'."""
    _, _, name = str(volid).partition(":")
    return name.rsplit("/", 1)[-1] or str(volid)


_OWNER_RE = re.compile(r"(?:^|/)(?:vm|base|subvol|basevol)-(\d+)-")


def owner_vmid(volid: str) -> Optional[int]:
    """The VMID in a disk's name (vm-100-disk-0, base-9000-disk-0, subvol-200-disk-0, images/100/vm-100-disk-0.qcow2)."""
    _, _, name = str(volid).partition(":")
    m = _OWNER_RE.search(name.rsplit("/", 1)[-1])  # a linked clone 'base-9000-disk-0/vm-120-disk-0' belongs to 120
    if m:
        return int(m.group(1))
    m = re.match(r"^(?:images|rootdir)/(\d+)/", name)
    return int(m.group(1)) if m else None


_VZDUMP_RE = re.compile(r"vzdump-(qemu|lxc|openvz)-(\d+)-")


def backup_guest(item: Mapping[str, Any]) -> Tuple[Optional[str], Optional[int]]:
    """A backup's guest type ('qemu' | 'lxc') and VMID, from `subtype`/`vmid` or the volume name (vzdump, PBS)."""
    volid = str(item.get("volid") or "")
    kind = item.get("subtype")
    vmid = item.get("vmid")
    m = _VZDUMP_RE.search(volid)
    if m:
        kind = kind or ("lxc" if m.group(1) in ("lxc", "openvz") else "qemu")
        vmid = vmid if vmid is not None else int(m.group(2))
    else:
        m = re.search(r"backup/(vm|ct)/(\d+)/", volid)  # Proxmox Backup Server
        if m:
            kind = kind or ("qemu" if m.group(1) == "vm" else "lxc")
            vmid = vmid if vmid is not None else int(m.group(2))
    if kind == "openvz":
        kind = "lxc"
    try:
        vmid = int(vmid) if vmid is not None else None
    except (TypeError, ValueError):
        vmid = None
    return (kind if kind in ("qemu", "lxc") else None), vmid


def _int(v: Any) -> Optional[int]:
    try:
        n = int(float(v))
    except (TypeError, ValueError):
        return None
    return n if n >= 0 else None


def shape_item(item: Mapping[str, Any]) -> Dict[str, Any]:
    """One content row for the tables. `size` falls back to `approximate-size` (flagged)."""
    volid = str(item.get("volid") or "")
    content = item.get("content")
    size = _int(item.get("size"))
    approx = False
    if size is None and item.get("approximate-size") is not None:
        size, approx = _int(item.get("approximate-size")), True
    verification = item.get("verification")
    row: Dict[str, Any] = {
        "volid": volid,
        "name": volume_name(volid),
        "content": content,
        "format": item.get("format"),
        "size": size,
        "approximate": approx,
        "used": _int(item.get("used")),
        "ctime": _int(item.get("ctime")),
        "vmid": _int(item.get("vmid")) if item.get("vmid") is not None else (owner_vmid(volid) if content in ("images", "rootdir") else None),
        "notes": (str(item["notes"]) if item.get("notes") is not None else None),
        "protected": bool(item.get("protected")),
        "parent": item.get("parent"),
        "encrypted": bool(item.get("encrypted")),
        "verification": verification.get("state") if isinstance(verification, dict) else None,
    }
    if content == "backup":
        kind, vmid = backup_guest(item)
        row["guest_type"] = kind
        row["vmid"] = vmid
    return row


def shape_items(items: Any, content: Optional[str] = None) -> List[Dict[str, Any]]:
    rows = [shape_item(i) for i in items if isinstance(i, dict) and i.get("volid")] if isinstance(items, list) else []
    if content:
        rows = [r for r in rows if r["content"] == content]
    if content == "backup":
        rows.sort(key=lambda r: (-(r["ctime"] or 0), r["name"]))
    else:
        rows.sort(key=lambda r: ((r["vmid"] if r["vmid"] is not None else 1 << 40), r["name"]))
    return rows


# ── Disk usage (VM disks / CT volumes) ──────────────────────────────────────
DISK_KEY_RE = re.compile(r"^(?:ide|sata|scsi|virtio|efidisk|tpmstate|unused|rootfs|mp)\d*$")


def guest_index(resources: Any) -> Dict[int, Dict[str, Any]]:
    """/cluster/resources?type=vm → {vmid: {type, node, name, status, template}}."""
    out: Dict[int, Dict[str, Any]] = {}
    for r in resources if isinstance(resources, list) else []:
        if not isinstance(r, dict) or r.get("type") not in ("qemu", "lxc"):
            continue
        vmid = _int(r.get("vmid"))
        if vmid is None:
            continue
        out[vmid] = {"type": r["type"], "node": r.get("node"), "name": r.get("name"),
                     "status": r.get("status"), "template": bool(r.get("template"))}
    return out


def config_refs(config: Any, volid: str) -> List[str]:
    """Config keys that use the volume (disk keys like scsi0/rootfs/mp0, and unusedN)."""
    refs: List[str] = []
    if not isinstance(config, dict):
        return refs
    for key, val in config.items():
        if not DISK_KEY_RE.match(str(key)) or not isinstance(val, str):
            continue
        first = val.split(",", 1)[0]
        if first.startswith("volume="):
            first = first[len("volume="):]
        if first == volid:
            refs.append(str(key))
    return sorted(refs)


def disk_state(row: Mapping[str, Any], guest: Optional[Mapping[str, Any]], refs: Optional[List[str]],
               snapshot_refs: Optional[List[str]] = None, children: Optional[List[str]] = None,
               config_error: Optional[str] = None) -> Dict[str, Any]:
    """
    Whether a VM disk / CT volume may be deleted:
    - used by a linked clone (another volume names it as parent) → no;
    - the owner exists and its config uses it (disk key, or unusedN = detached) → no (remove it from the guest);
    - a snapshot of the owner uses it → no;
    - the owner's config couldn't be read → no (can't tell);
    - otherwise (no owner guest, or the owner doesn't reference it) → yes.
    """
    refs = refs or []
    snapshot_refs = snapshot_refs or []
    children = children or []
    owner = dict(guest) if guest else None
    in_use = [r for r in refs if not r.startswith("unused")]
    unused = [r for r in refs if r.startswith("unused")]
    if children:
        state, ok, reason = "base", False, f"Linked clones use it as their base ({', '.join(children[:3])})."
    elif owner and in_use:
        state, ok, reason = "in-use", False, f"Attached to {owner.get('type') == 'lxc' and 'CT' or 'VM'} {row.get('vmid')} as {', '.join(in_use)}."
    elif owner and unused:
        state, ok, reason = "unused", False, (f"Detached but still listed in VM/CT {row.get('vmid')}'s config as {', '.join(unused)}: "
                                              "remove it from the guest's hardware instead.")
    elif owner and snapshot_refs:
        state, ok, reason = "snapshot", False, f"Used by snapshot {', '.join(snapshot_refs[:3])} of {row.get('vmid')}."
    elif owner and config_error:
        state, ok, reason = "unknown", False, f"Couldn't read the owner's config: {config_error}"
    elif owner:
        state, ok, reason = "stray", True, "The owner exists but doesn't use this volume."
    elif row.get("vmid") is not None:
        state, ok, reason = "orphan", True, f"No guest with ID {row.get('vmid')} exists."
    else:
        state, ok, reason = "orphan", True, "No owner guest."
    return {"owner": owner, "referenced_by": refs, "snapshot_refs": snapshot_refs, "children": children,
            "state": state, "deletable": ok, "reason": reason}


def children_of(rows: Iterable[Mapping[str, Any]]) -> Dict[str, List[str]]:
    """parent volid → names of the volumes that are linked clones of it."""
    out: Dict[str, List[str]] = {}
    for r in rows:
        p = r.get("parent")
        if p:
            out.setdefault(str(p), []).append(str(r.get("name") or r.get("volid")))
    return out


# ── Uploads and downloads ───────────────────────────────────────────────────
UPLOAD_CONTENT = ("iso", "vztmpl", "import")
EXTENSIONS: Dict[str, Tuple[str, ...]] = {
    "iso": (".iso", ".img"),
    "vztmpl": (".tar.gz", ".tar.xz", ".tar.zst", ".tar.bz2"),
    "import": (".ova", ".qcow2", ".raw", ".vmdk"),
}
CHECKSUM_LEN = {"md5": 32, "sha1": 40, "sha224": 56, "sha256": 64, "sha384": 96, "sha512": 128}
COMPRESSIONS = ("gz", "lzo", "zst", "bz2")
DEFAULT_UPLOAD_CAP = 32 * 1024 ** 3


def upload_cap() -> int:
    """PVE_STORAGE_UPLOAD_MAX_BYTES (bytes), default 32 GiB."""
    try:
        v = int(os.getenv("PVE_STORAGE_UPLOAD_MAX_BYTES", ""))
        return v if v > 0 else DEFAULT_UPLOAD_CAP
    except ValueError:
        return DEFAULT_UPLOAD_CAP


def normalize_filename(name: str) -> str:
    """Like Proxmox: keep only the last path part, every character outside [A-Za-z0-9_.-] becomes '_'."""
    base = re.split(r"[\\/]", str(name or ""))[-1].strip()
    return re.sub(r"[^A-Za-z0-9_.-]", "_", base)


def check_upload_name(content: str, filename: str) -> str:
    """The name Proxmox will store (normalized), or ValueError when the extension doesn't fit the content type."""
    check_content(content, UPLOAD_CONTENT)
    name = normalize_filename(filename)
    if not name or name.startswith(".") or set(name) <= {".", "_"}:
        raise ValueError("Give the file a name.")
    if len(name) > 255:
        raise ValueError("The file name is longer than 255 characters.")
    exts = EXTENSIONS[content]
    if not name.lower().endswith(exts):
        raise ValueError(f"{CONTENT_LABEL[content]} must end in {', '.join(exts)}.")
    if len(name) == len(next(e for e in exts if name.lower().endswith(e))):
        raise ValueError("Give the file a name before the extension.")
    return name


CONTENT_LABEL = {"iso": "An ISO image", "vztmpl": "A container template", "import": "An import file"}


def check_size(size: Optional[int], cap: Optional[int] = None) -> int:
    cap = cap or upload_cap()
    if size is None or size < 0:
        raise ValueError("The file size is unknown.")
    if size == 0:
        raise ValueError("The file is empty.")
    if size > cap:
        raise ValueError(f"The file is larger than the upload limit ({cap // 1024 ** 3} GiB).")
    return size


def check_checksum(algorithm: Optional[str], checksum: Optional[str]) -> Tuple[Optional[str], Optional[str]]:
    """Both or neither. Hex of the algorithm's length, lower-cased."""
    algorithm = (algorithm or "").strip().lower() or None
    checksum = (checksum or "").strip().lower() or None
    if not algorithm and not checksum:
        return None, None
    if not algorithm or not checksum:
        raise ValueError("Give both the checksum and its algorithm, or neither.")
    if algorithm not in CHECKSUM_LEN:
        raise ValueError(f"Unknown checksum algorithm '{algorithm}'.")
    if not re.fullmatch(r"[0-9a-f]+", checksum) or len(checksum) != CHECKSUM_LEN[algorithm]:
        raise ValueError(f"A {algorithm} checksum is {CHECKSUM_LEN[algorithm]} hexadecimal characters.")
    return algorithm, checksum


def check_url(url: str) -> str:
    """http(s) only, with a host, no spaces or control characters, at most 2048 characters."""
    url = (url or "").strip()
    if not url:
        raise ValueError("Give the URL to download from.")
    if len(url) > 2048:
        raise ValueError("The URL is longer than 2048 characters.")
    if any(ord(ch) <= 32 or ord(ch) == 127 for ch in url):
        raise ValueError("The URL can't contain spaces or control characters.")
    try:
        parts = urlsplit(url)
        host = parts.hostname
    except ValueError:
        raise ValueError("That isn't a valid URL.")
    if parts.scheme.lower() not in ("http", "https"):
        raise ValueError("Only http:// and https:// URLs can be downloaded.")
    if not host:
        raise ValueError("The URL has no host name.")
    return url


def filename_from_url(url: str) -> str:
    """The last path part of a URL, normalized (a suggestion for the file name field)."""
    try:
        path = urlsplit(url).path
    except ValueError:
        return ""
    return normalize_filename(path.rsplit("/", 1)[-1])


def download_body(content: str, url: str, filename: str, algorithm: Optional[str] = None,
                  checksum: Optional[str] = None, verify_certificates: bool = True,
                  compression: Optional[str] = None) -> Dict[str, Any]:
    """POST /nodes/{n}/storage/{s}/download-url body (validated)."""
    url = check_url(url)
    name = check_upload_name(content, filename)
    alg, ck = check_checksum(algorithm, checksum)
    body: Dict[str, Any] = {"url": url, "filename": name, "content": content,
                            "verify-certificates": 1 if verify_certificates else 0}
    if alg:
        body["checksum-algorithm"], body["checksum"] = alg, ck
    if compression:
        if content != "iso" or compression not in COMPRESSIONS:
            raise ValueError("Decompression is only for ISO images (gz, lzo, zst or bz2).")
        body["compression"] = compression
    return body


# ── Notes / protection ──────────────────────────────────────────────────────
def update_body(notes: Optional[str], protected: Optional[bool], content: Optional[str]) -> Dict[str, Any]:
    if notes is None and protected is None:
        raise ValueError("Nothing to change.")
    body: Dict[str, Any] = {}
    if notes is not None:
        if len(notes) > 64 * 1024:
            raise ValueError("The notes are longer than 64 KiB.")
        if "\x00" in notes:
            raise ValueError("The notes contain a NUL character.")
        body["notes"] = notes
    if protected is not None:
        if content not in (None, "backup"):
            raise ValueError("Only backups can be protected.")
        body["protected"] = 1 if protected else 0
    return body


# ── Restore ─────────────────────────────────────────────────────────────────
def check_vmid(vmid: Any) -> int:
    try:
        n = int(vmid)
    except (TypeError, ValueError):
        raise ValueError("The ID is a whole number.")
    if not 100 <= n <= 999_999_999:
        raise ValueError("The ID is between 100 and 999999999.")
    return n


def restore_body(kind: str, volid: str, vmid: int, target_storage: Optional[str] = None,
                 unique: bool = True, start: bool = False) -> Tuple[str, Dict[str, Any]]:
    """('qemu'|'lxc', body) for POST /nodes/{n}/qemu or /lxc. Never `force` (no overwriting a guest)."""
    if kind not in ("qemu", "lxc"):
        raise ValueError("Can't tell whether this backup is a VM or a container.")
    body: Dict[str, Any] = {"vmid": check_vmid(vmid)}
    if kind == "qemu":
        body["archive"] = volid
    else:
        body["ostemplate"] = volid
        body["restore"] = 1
    if target_storage:
        body["storage"] = check_storage(target_storage)
    if unique:
        body["unique"] = 1
    if start:
        body["start"] = 1
    return kind, body


# ── Template catalog (aplinfo) ──────────────────────────────────────────────
_TEMPLATE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]*\.tar\.(?:gz|xz|zst|bz2)$")


def check_template(name: str) -> str:
    if not isinstance(name, str) or len(name) > 255 or not _TEMPLATE_RE.match(name):
        raise ValueError("That isn't a template name from the catalog.")
    return name


def shape_catalog(items: Any, have: Iterable[str] = ()) -> List[Dict[str, Any]]:
    """aplinfo → LXC templates (amd64 or no architecture named), marking the ones already on this storage."""
    have_set = set(have)
    out = []
    for i in items if isinstance(items, list) else []:
        if not isinstance(i, dict) or i.get("type") != "lxc" or not i.get("template"):
            continue
        arch = i.get("architecture")
        if arch and arch not in ("amd64", "x86_64"):
            continue
        out.append({
            "template": i["template"], "package": i.get("package"), "os": i.get("os"), "version": i.get("version"),
            "section": i.get("section"), "headline": i.get("headline"),
            "description": str(i.get("description") or "")[:600], "source": i.get("source"),
            "downloaded": i["template"] in have_set,
        })
    out.sort(key=lambda r: (str(r["section"] or ""), str(r["package"] or r["template"]).lower(), r["template"]))
    return out


# ── RRD ─────────────────────────────────────────────────────────────────────
TIMEFRAMES = ("hour", "day", "week", "month", "year")


def shape_rrd(rows: Any) -> List[Dict[str, Any]]:
    out = []
    for r in rows if isinstance(rows, list) else []:
        if not isinstance(r, dict) or r.get("time") is None or r.get("used") is None or r.get("total") is None:
            continue
        try:
            out.append({"time": int(r["time"]), "used": float(r["used"]), "total": float(r["total"])})
        except (TypeError, ValueError):
            continue
    return sorted(out, key=lambda r: r["time"])


# ── Summary ─────────────────────────────────────────────────────────────────
CONFIG_FIELDS = ("path", "vgname", "thinpool", "pool", "server", "export", "share", "datastore", "nodes",
                 "is_mountpoint", "mountpoint", "prune-backups", "max-protected-backups", "shared", "disable", "monhost")


def shape_summary(storage: str, status: Mapping[str, Any], config: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    content = content_list(status.get("content") or (config or {}).get("content"))
    total, used = _int(status.get("total")), _int(status.get("used"))
    avail = _int(status.get("avail"))
    cfg = {k: config.get(k) for k in CONFIG_FIELDS if isinstance(config, Mapping) and config.get(k) is not None}
    return {
        "storage": storage,
        "type": status.get("type") or (config or {}).get("type"),
        "content": content,
        "tabs": tabs_for(content),
        "enabled": bool(status.get("enabled", 1)),
        "active": bool(status.get("active")),
        "shared": bool(status.get("shared")),
        "total": total, "used": used, "avail": avail,
        "used_fraction": (used / total) if (used is not None and total) else None,
        "config": cfg or None,
    }


# ── Permissions (ACL on /storage/<id>) ──────────────────────────────────────
ACL_KINDS = {"user": "users", "group": "groups", "token": "tokens"}
_USER_RE = re.compile(r"^[^\s:/@]{1,64}@[A-Za-z][A-Za-z0-9._-]{0,31}$")
_GROUP_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_TOKEN_RE = re.compile(r"^[^\s:/@]{1,64}@[A-Za-z][A-Za-z0-9._-]{0,31}![A-Za-z][A-Za-z0-9._-]{0,63}$")
_ROLE_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


def acl_path(storage: str) -> str:
    return f"/storage/{storage}"


def check_acl(kind: str, ugid: str, role: str) -> Tuple[str, str, str]:
    if kind not in ACL_KINDS:
        raise ValueError("Pick a user, group or API token.")
    rx = {"user": _USER_RE, "group": _GROUP_RE, "token": _TOKEN_RE}[kind]
    if not isinstance(ugid, str) or not rx.match(ugid):
        raise ValueError({"user": "A user looks like name@realm.", "group": "That isn't a valid group name.",
                          "token": "An API token looks like name@realm!token."}[kind])
    if not isinstance(role, str) or not _ROLE_RE.match(role):
        raise ValueError("That isn't a valid role name.")
    return kind, ugid, role


def acl_body(storage: str, kind: str, ugid: str, role: str, propagate: bool = True, delete: bool = False) -> Dict[str, Any]:
    kind, ugid, role = check_acl(kind, ugid, role)
    body: Dict[str, Any] = {"path": acl_path(storage), "roles": role, ACL_KINDS[kind]: ugid,
                            "propagate": 1 if propagate else 0}
    if delete:
        body["delete"] = 1
    return body


def shape_acl(entries: Any, storage: str) -> Dict[str, List[Dict[str, Any]]]:
    """Entries on /storage/<id> (direct) and the ones it inherits from '/' and '/storage' (propagate on)."""
    path = acl_path(storage)
    direct, inherited = [], []
    for e in entries if isinstance(entries, list) else []:
        if not isinstance(e, dict) or not e.get("path"):
            continue
        row = {"path": e["path"], "type": e.get("type"), "ugid": e.get("ugid"), "role": e.get("roleid"),
               "propagate": bool(e.get("propagate", 1))}
        if e["path"] == path:
            direct.append(row)
        elif e["path"] in ("/", "/storage") and row["propagate"]:
            inherited.append(row)
    key = lambda r: (str(r["type"]), str(r["ugid"]), str(r["role"]))  # noqa: E731
    return {"direct": sorted(direct, key=key), "inherited": sorted(inherited, key=lambda r: (r["path"],) + key(r))}


def acl_has(entries: Any, storage: str, kind: str, ugid: str, role: str) -> bool:
    return any(r["type"] == kind and r["ugid"] == ugid and r["role"] == role
               for r in shape_acl(entries, storage)["direct"])
