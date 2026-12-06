"""
Pure helpers for PVE Management → Disks (2026-12-06): validation and "is this disk free?" from Proxmox's
GET /nodes/{n}/disks/list?include-partitions=1. No I/O; used by routes/pve_disks.py and the offline check.

Proxmox's `used` strings (PVE::Diskmanage): a whole disk says 'partitions', 'LVM', 'ZFS', 'mounted',
'Device Mapper', a filesystem type ('ext4', 'xfs', …) or nothing (= unused). Partitions say 'BIOS boot',
'EFI', 'ZFS reserved', 'LVM', 'ZFS', a filesystem type, … and carry `mounted`, `parent`. Ceph OSDs show as
osdid >= 0 / osdid-list.

Two levels of "in use":
- free (create LVM / thin pool / directory / ZFS, initialize with GPT): a whole disk with no usage at all, no
  partitions, not mounted, no Ceph OSD. Proxmox's own rule for these calls (assert_disk_unused).
- wipeable (wipe a disk or a partition): nothing on it is mounted, held (LVM, ZFS, device mapper), a Ceph OSD,
  swap or a boot partition (BIOS boot / EFI = the Proxmox system disk). Leftover partitions or a filesystem
  signature that nothing uses are what Wipe is for, so they don't block it (Proxmox refuses mounted and held
  devices itself; this is stricter: boot partitions, swap and OSDs too).
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional, Tuple

DEVICE_RE = re.compile(r"^/dev/[a-zA-Z0-9][a-zA-Z0-9/_-]*$")
# Proxmox's pve-storage-id: ^[a-z][a-z0-9\-\_\.]*[a-z0-9]$ (case-insensitive).
STORAGE_ID_RE = re.compile(r"^[a-z][a-z0-9_.-]*[a-z0-9]$", re.IGNORECASE)
NODE_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9.-]{0,62}$")
UUID_RE = re.compile(r"^[a-fA-F0-9-]{1,36}$")

FILESYSTEMS = ("ext4", "xfs")
COMPRESSION = ("on", "off", "gzip", "lz4", "lzjb", "zle", "zstd")
RAID_LEVELS = ("single", "mirror", "raid10", "raidz", "raidz2", "raidz3", "draid", "draid2", "draid3")
# Proxmox's minimum device counts (PVE::API2::Disks::ZFS).
RAID_MIN = {"single": 1, "mirror": 2, "raid10": 4, "raidz": 3, "raidz2": 4, "raidz3": 5,
            "draid": 3, "draid2": 4, "draid3": 5}
DRAID_PARITY = {"draid": 1, "draid2": 2, "draid3": 3}
# zpool create refuses these names (and any name starting with c<digit>, a Solaris device name).
ZFS_RESERVED = ("mirror", "raidz", "raidz1", "raidz2", "raidz3", "draid", "draid1", "draid2", "draid3",
                "spare", "log", "cache", "special", "dedup")
ASHIFT_MIN, ASHIFT_MAX = 9, 16
NAME_MAX = 64

BOOT_USES = ("bios boot", "efi")
HELD_MARKS = ("lvm", "zfs", "device mapper", "mpath", "ceph", "osd", "bluestore", "raid")


class DiskError(ValueError):
    """A bad request: `status` 400 (invalid input), 404 (unknown device) or 409 (in use)."""

    def __init__(self, status: int, message: str, field: Optional[str] = None):
        super().__init__(message)
        self.status = status
        self.message = message
        self.field = field


# ── Validation ───────────────────────────────────────────────────────────────
def valid_node(node: Any) -> bool:
    return isinstance(node, str) and bool(NODE_RE.match(node))


def check_device(dev: Any, field: str = "device") -> str:
    d = str(dev or "").strip()
    if not d:
        raise DiskError(400, "Pick a disk.", field)
    if not DEVICE_RE.match(d) or ".." in d or "//" in d or d.endswith("/"):
        raise DiskError(400, f"'{d}' isn't a device path like /dev/sdb.", field)
    return d


def check_name(name: Any, field: str = "name", zfs: bool = False) -> str:
    n = str(name or "").strip()
    if not n:
        raise DiskError(400, "Enter a name.", field)
    if len(n) > NAME_MAX:
        raise DiskError(400, f"The name is too long (at most {NAME_MAX} characters).", field)
    if not STORAGE_ID_RE.match(n):
        raise DiskError(400, "Use letters, digits, '-', '_' and '.', starting with a letter and ending with a "
                             "letter or digit (at least 2 characters).", field)
    if zfs and (n.lower() in ZFS_RESERVED or re.match(r"^c[0-9]", n, re.IGNORECASE)):
        raise DiskError(400, f"ZFS reserves the name '{n}'. Pick another one.", field)
    return n


def check_confirm(confirm: Any, expected: str, what: str = "device path") -> None:
    if str(confirm or "").strip() != expected:
        raise DiskError(400, f"Type the {what} ({expected}) to confirm.", "confirm")


def check_filesystem(fs: Any) -> str:
    f = str(fs or "ext4").strip().lower()
    if f not in FILESYSTEMS:
        raise DiskError(400, "The filesystem must be ext4 or xfs.", "filesystem")
    return f


def check_ashift(v: Any) -> int:
    try:
        n = int(v if v is not None and v != "" else 12)
    except (TypeError, ValueError):
        raise DiskError(400, f"ashift must be a whole number from {ASHIFT_MIN} to {ASHIFT_MAX}.", "ashift")
    if isinstance(v, float) and v != int(v):
        raise DiskError(400, f"ashift must be a whole number from {ASHIFT_MIN} to {ASHIFT_MAX}.", "ashift")
    if not ASHIFT_MIN <= n <= ASHIFT_MAX:
        raise DiskError(400, f"ashift must be from {ASHIFT_MIN} to {ASHIFT_MAX} (12 = 4 KiB sectors).", "ashift")
    return n


def check_compression(v: Any) -> str:
    c = str(v or "on").strip().lower()
    if c not in COMPRESSION:
        raise DiskError(400, f"Compression must be one of: {', '.join(COMPRESSION)}.", "compression")
    return c


def raid_problem(level: str, count: int, draid_data: Optional[int] = None, draid_spares: Optional[int] = None) -> Optional[str]:
    """Why this RAID level can't use `count` devices (None = fine). Mirrors Proxmox's checks."""
    if level not in RAID_LEVELS:
        return f"Pick a RAID level ({', '.join(RAID_LEVELS)})."
    if count < 1:
        return "Pick at least one disk."
    if level == "single" and count != 1:
        return "Single disk mode takes exactly one disk."
    if level == "raid10" and count % 2:
        return "RAID10 needs an even number of disks."
    if level in DRAID_PARITY:
        parity = DRAID_PARITY[level]
        if draid_data is not None or draid_spares is not None:
            data = draid_data if draid_data is not None else 1
            spares = draid_spares if draid_spares is not None else 0
            if data < 1:
                return "dRAID needs at least 1 data device per group."
            if spares < 0:
                return "dRAID spares can't be negative."
            need = data + parity + spares
            if count < need:
                return f"{level} with {data} data, {parity} parity and {spares} spare(s) needs at least {need} disks."
    elif draid_data is not None or draid_spares is not None:
        return "dRAID settings only apply to the dRAID levels."
    if count < RAID_MIN[level]:
        return f"{level} needs at least {RAID_MIN[level]} disks."
    return None


def check_zfs(body: Dict[str, Any]) -> Dict[str, Any]:
    """Validate a create-ZFS body → the Proxmox form (devices still need the free check)."""
    name = check_name(body.get("name"), zfs=True)
    level = str(body.get("raidlevel") or "").strip().lower()
    devs_in = body.get("devices")
    if isinstance(devs_in, str):
        devs_in = [d for d in devs_in.split(",") if d.strip()]
    if not isinstance(devs_in, list):
        raise DiskError(400, "Pick the disks for the pool.", "devices")
    devices = [check_device(d, "devices") for d in devs_in]
    if len(set(devices)) != len(devices):
        raise DiskError(400, "Each disk can be picked only once.", "devices")

    def _int(key: str) -> Optional[int]:
        v = body.get(key)
        if v is None or v == "":
            return None
        try:
            return int(v)
        except (TypeError, ValueError):
            raise DiskError(400, f"{key.replace('_', ' ')} must be a whole number.", key)

    data, spares = _int("draid_data"), _int("draid_spares")
    problem = raid_problem(level, len(devices), data, spares)
    if problem:
        raise DiskError(400, problem, "raidlevel" if level not in RAID_LEVELS else "devices")
    form: Dict[str, Any] = {
        "name": name, "raidlevel": level, "devices": ",".join(devices),
        "ashift": check_ashift(body.get("ashift")), "compression": check_compression(body.get("compression")),
        "add_storage": 1 if body.get("add_storage") else 0,
    }
    if level in DRAID_PARITY and (data is not None or spares is not None):
        form["draid-config"] = f"data={data if data is not None else 1},spares={spares if spares is not None else 0}"
    return form


# ── The disk list ────────────────────────────────────────────────────────────
def _num(v: Any) -> Optional[int]:
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _used(d: Dict[str, Any]) -> str:
    u = d.get("used")
    return "" if u is None else str(u).strip()


def _osd(d: Dict[str, Any]) -> bool:
    osd = _num(d.get("osdid"))
    lst = d.get("osdid-list")
    return (osd is not None and osd >= 0) or (isinstance(lst, list) and any((_num(x) or -1) >= 0 for x in lst))


def blockers(d: Dict[str, Any]) -> List[str]:
    """Why a device (disk or partition) can't be wiped: mounted, held, OSD, swap, boot partition."""
    out: List[str] = []
    used = _used(d)
    low = used.lower()
    if d.get("mounted") or low == "mounted":
        out.append(f"{d.get('devpath')} is mounted")
    if low in BOOT_USES:
        out.append(f"{d.get('devpath')} is the {used} partition of the Proxmox system disk")
    elif any(m in low for m in HELD_MARKS):
        out.append(f"{d.get('devpath')} is in use by {used}")
    elif low == "swap":
        out.append(f"{d.get('devpath')} is swap space")
    if _osd(d):
        out.append(f"{d.get('devpath')} is a Ceph OSD")
    return out


def shape_list(items: Any) -> Dict[str, Any]:
    """Proxmox's flat disk + partition list → {disks: [... partitions: [...]], free: [devpath], summary}."""
    rows = [i for i in (items if isinstance(items, list) else []) if isinstance(i, dict) and i.get("devpath")]
    parts_by: Dict[str, List[Dict[str, Any]]] = {}
    disks_raw: List[Dict[str, Any]] = []
    for r in rows:
        if r.get("type") == "partition" or r.get("parent"):
            parts_by.setdefault(str(r.get("parent") or ""), []).append(r)
        else:
            disks_raw.append(r)

    def part(p: Dict[str, Any]) -> Dict[str, Any]:
        b = blockers(p)
        return {"devpath": p["devpath"], "parent": p.get("parent"), "used": _used(p), "size": _num(p.get("size")),
                "mounted": bool(p.get("mounted")), "gpt": bool(p.get("gpt")), "blockers": b, "wipeable": not b}

    disks = []
    for d in sorted(disks_raw, key=lambda x: str(x["devpath"])):
        parts = [part(p) for p in sorted(parts_by.get(d["devpath"], []), key=lambda x: str(x["devpath"]))]
        used = _used(d)
        own = blockers(d)
        all_blockers = own + [b for p in parts for b in p["blockers"]]
        system = any(p["used"].lower() in BOOT_USES for p in parts) or used.lower() in BOOT_USES
        free = (used in ("", "unused") and not parts and not d.get("mounted") and not _osd(d))
        wear = d.get("wearout")
        disks.append({
            "devpath": d["devpath"], "type": d.get("type") or "unknown", "used": used,
            "size": _num(d.get("size")), "gpt": bool(d.get("gpt")), "model": d.get("model") or "",
            "serial": d.get("serial") or "", "vendor": (d.get("vendor") or "").strip().rstrip(","),
            "wwn": d.get("wwn") or "", "health": d.get("health") or "", "rpm": _num(d.get("rpm")),
            "wearout": wear if wear not in (None, "") else "N/A", "transport": d.get("transport") or "",
            "mounted": bool(d.get("mounted")), "osd": _osd(d), "system": system,
            "partitions": parts, "free": free, "blockers": all_blockers, "wipeable": not all_blockers,
        })
    for orphan_parent, plist in parts_by.items():  # partitions whose disk isn't listed (shouldn't happen)
        if orphan_parent and not any(d["devpath"] == orphan_parent for d in disks):
            for p in plist:
                disks.append({**part(p), "type": "partition", "partitions": [], "free": False, "system": False,
                              "model": "", "serial": "", "vendor": "", "wwn": "", "health": "", "rpm": None,
                              "wearout": "N/A", "transport": "", "osd": _osd(p)})
    free = [d["devpath"] for d in disks if d["free"]]
    bad_health = [d["devpath"] for d in disks if d["health"] and d["health"].upper() not in ("OK", "PASSED", "UNKNOWN")]
    return {
        "disks": disks, "free": free,
        "summary": {"disks": len(disks), "unused": len(free), "total_size": sum(d["size"] or 0 for d in disks),
                    "health_problems": bad_health},
    }


def _index(shaped: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    idx: Dict[str, Dict[str, Any]] = {}
    for d in shaped.get("disks", []):
        idx[d["devpath"]] = {**d, "kind": "disk"}
        for p in d.get("partitions", []):
            idx[p["devpath"]] = {**p, "kind": "partition"}
    return idx


def find(shaped: Dict[str, Any], dev: str) -> Optional[Dict[str, Any]]:
    return _index(shaped).get(dev)


def why_not_free(entry: Dict[str, Any]) -> str:
    dev = entry["devpath"]
    if entry.get("kind") == "partition":
        return f"{dev} is a partition. Pick a whole, unused disk."
    if entry.get("blockers"):
        return f"{dev} is in use: " + "; ".join(entry["blockers"]) + "."
    if entry.get("partitions"):
        return f"{dev} has partitions ({', '.join(p['devpath'] for p in entry['partitions'])}). Wipe it first."
    if entry.get("used"):
        return f"{dev} is in use ({entry['used']}). Wipe it first."
    return f"{dev} is in use."


def require_free(shaped: Dict[str, Any], devices: Iterable[str], field: str = "device") -> None:
    """Every device must be a whole disk the list reports as unused (404 unknown, 409 in use)."""
    for dev in devices:
        e = find(shaped, dev)
        if e is None:
            raise DiskError(404, f"{dev} isn't a disk on this node. Reload the disk list.", field)
        if e.get("kind") != "disk" or not e.get("free"):
            raise DiskError(409, why_not_free(e), field)


def require_wipeable(shaped: Dict[str, Any], dev: str) -> Dict[str, Any]:
    e = find(shaped, dev)
    if e is None:
        raise DiskError(404, f"{dev} isn't a disk or partition on this node. Reload the disk list.", "disk")
    if not e.get("wipeable"):
        raise DiskError(409, f"Refusing to wipe {dev}: " + "; ".join(e.get("blockers") or ["it is in use"]) + ".", "disk")
    if e.get("kind") == "disk" and e.get("system"):
        raise DiskError(409, f"Refusing to wipe {dev}: it holds the Proxmox system (boot partitions).", "disk")
    return e


def require_initgpt(shaped: Dict[str, Any], dev: str) -> None:
    e = find(shaped, dev)
    if e is None:
        raise DiskError(404, f"{dev} isn't a disk on this node. Reload the disk list.", "disk")
    if e.get("kind") != "disk":
        raise DiskError(400, f"{dev} is a partition: only a whole disk gets a GPT.", "disk")
    if not e.get("free"):
        raise DiskError(409, why_not_free(e), "disk")


# ── LVM / thin / directory / ZFS lists ───────────────────────────────────────
def system_disks(shaped: Dict[str, Any]) -> List[str]:
    return [d["devpath"] for d in shaped.get("disks", []) if d.get("system")]


def disk_of(shaped: Dict[str, Any], dev: str) -> str:
    """The whole disk a device (partition or disk) lives on."""
    e = find(shaped, dev)
    if e and e.get("kind") == "partition" and e.get("parent"):
        return str(e["parent"])
    return dev


def shape_lvm(tree: Any, shaped: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    sysd = set(system_disks(shaped or {}))
    out = []
    for vg in (tree or {}).get("children", []) if isinstance(tree, dict) else []:
        if not isinstance(vg, dict) or not vg.get("name"):
            continue
        pvs = [{"name": pv.get("name"), "size": _num(pv.get("size")), "free": _num(pv.get("free"))}
               for pv in vg.get("children") or [] if isinstance(pv, dict)]
        on_system = vg["name"] == "pve" or any(disk_of(shaped or {}, str(pv["name"])) in sysd for pv in pvs)
        out.append({"name": vg["name"], "size": _num(vg.get("size")), "free": _num(vg.get("free")),
                    "lvcount": _num(vg.get("lvcount")) or 0, "pvs": pvs, "system": on_system})
    return sorted(out, key=lambda v: v["name"])


def shape_thin(items: Any, vgs: Optional[List[Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
    system_vgs = {v["name"] for v in vgs or [] if v.get("system")}
    out = []
    for t in items if isinstance(items, list) else []:
        if not isinstance(t, dict) or not t.get("lv"):
            continue
        out.append({"lv": t["lv"], "vg": t.get("vg") or "", "size": _num(t.get("lv_size")), "used": _num(t.get("used")),
                    "metadata_size": _num(t.get("metadata_size")), "metadata_used": _num(t.get("metadata_used")),
                    "system": (t.get("vg") or "") in system_vgs})
    return sorted(out, key=lambda t: (t["vg"], t["lv"]))


def dir_name(path: str) -> str:
    """'/mnt/pve/vms' → 'vms' (Proxmox mounts directory storages under /mnt/pve/<name>)."""
    p = str(path or "").rstrip("/")
    return p[len("/mnt/pve/"):] if p.startswith("/mnt/pve/") else p.rsplit("/", 1)[-1]


def shape_dirs(items: Any) -> List[Dict[str, Any]]:
    out = []
    for d in items if isinstance(items, list) else []:
        if not isinstance(d, dict) or not d.get("path"):
            continue
        out.append({"name": dir_name(d["path"]), "path": d["path"], "device": d.get("device") or "",
                    "type": d.get("type") or "", "options": d.get("options") or "", "unitfile": d.get("unitfile") or ""})
    return sorted(out, key=lambda d: d["path"])


def shape_zfs(items: Any) -> List[Dict[str, Any]]:
    out = []
    for z in items if isinstance(items, list) else []:
        if not isinstance(z, dict) or not z.get("name"):
            continue
        out.append({"name": z["name"], "size": _num(z.get("size")), "alloc": _num(z.get("alloc")),
                    "free": _num(z.get("free")), "frag": _num(z.get("frag")), "dedup": z.get("dedup"),
                    "health": z.get("health") or "", "system": z["name"] == "rpool"})
    return sorted(out, key=lambda z: z["name"])


def shape_zfs_detail(d: Any) -> Dict[str, Any]:
    def kid(c: Dict[str, Any]) -> Dict[str, Any]:
        return {"name": c.get("name"), "state": c.get("state"), "read": c.get("read"), "write": c.get("write"),
                "cksum": c.get("cksum"), "msg": c.get("msg") or "",
                "children": [kid(x) for x in c.get("children") or [] if isinstance(x, dict)]}
    d = d if isinstance(d, dict) else {}
    return {"name": d.get("name"), "state": d.get("state"), "status": d.get("status") or "", "action": d.get("action") or "",
            "scan": d.get("scan") or "", "errors": d.get("errors") or "",
            "children": [kid(c) for c in d.get("children") or [] if isinstance(c, dict)]}


def names_taken(kind: str, name: str, vgs: List[Dict[str, Any]], thins: List[Dict[str, Any]],
                dirs: List[Dict[str, Any]], pools: List[Dict[str, Any]], storages: Optional[List[str]] = None,
                add_storage: bool = False) -> Optional[str]:
    """Why `name` can't be used for a new `kind` (lvm|lvmthin|directory|zfs), or None."""
    low = name.lower()
    if kind in ("lvm", "lvmthin") and any(v["name"].lower() == low for v in vgs):
        return f"A volume group named '{name}' already exists."
    if kind == "lvmthin" and any(t["lv"].lower() == low for t in thins):
        return f"A thin pool named '{name}' already exists."
    if kind == "directory" and any(d["name"].lower() == low for d in dirs):
        return f"A directory /mnt/pve/{name} already exists."
    if kind == "zfs" and any(z["name"].lower() == low for z in pools):
        return f"A ZFS pool named '{name}' already exists."
    if add_storage and storages and any(s.lower() == low for s in storages):
        return f"A storage named '{name}' already exists: untick 'Add storage' or pick another name."
    return None


def delete_refusal(kind: str, name: str, vgs: List[Dict[str, Any]], thins: List[Dict[str, Any]],
                   dirs: List[Dict[str, Any]], pools: List[Dict[str, Any]], vg: Optional[str] = None) -> Tuple[int, Optional[str]]:
    """(status, message) when removing `name` must be refused (404 unknown, 409 system), else (200, None)."""
    if kind == "lvm":
        v = next((x for x in vgs if x["name"] == name), None)
        if v is None:
            return 404, f"There is no volume group '{name}' on this node."
        if v["system"]:
            return 409, f"Refusing to remove volume group '{name}': it holds the Proxmox system."
    elif kind == "lvmthin":
        t = next((x for x in thins if x["lv"] == name and x["vg"] == vg), None)
        if t is None:
            return 404, f"There is no thin pool '{vg}/{name}' on this node."
        if t["system"]:
            return 409, f"Refusing to remove thin pool '{vg}/{name}': it lives in the Proxmox system volume group."
    elif kind == "directory":
        if not any(d["name"] == name for d in dirs):
            return 404, f"There is no directory storage /mnt/pve/{name} on this node."
    elif kind == "zfs":
        z = next((x for x in pools if x["name"] == name), None)
        if z is None:
            return 404, f"There is no ZFS pool '{name}' on this node."
        if z["system"]:
            return 409, f"Refusing to destroy ZFS pool '{name}': it holds the Proxmox system."
    return 200, None
