"""
Pure helpers for PVE Management → Task History (2026-12-06): UPID parsing, friendly task descriptions, list
filters, row shaping. No I/O; used by routes/pve_tasks.py and the offline check (check_pve_ceph_tasks.py).

A UPID is `UPID:<node>:<pid hex>:<pstart hex>:<starttime hex>:<type>:<id>:<user>:` (the id may be empty).
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

# The id can in theory hold ':' (it's the middle field), so it is matched greedily between type and user.
_UPID_RE = re.compile(
    r"^UPID:(?P<node>[A-Za-z0-9][A-Za-z0-9.\-]*):(?P<pid>[0-9A-Fa-f]{1,16}):(?P<pstart>[0-9A-Fa-f]{1,16}):"
    r"(?P<starttime>[0-9A-Fa-f]{1,16}):(?P<type>[^:\s]*):(?P<id>[^\s]*?):(?P<user>[^:\s]+):$"
)
MAX_UPID = 512


def parse_upid(upid: Any) -> Optional[Dict[str, Any]]:
    """UPID string → {node, pid, pstart, starttime, type, id, user}; None when it isn't a valid UPID."""
    if not isinstance(upid, str) or len(upid) > MAX_UPID or any(ord(c) < 32 for c in upid):
        return None
    m = _UPID_RE.match(upid)
    if not m:
        return None
    return {
        "node": m.group("node"),
        "pid": int(m.group("pid"), 16),
        "pstart": int(m.group("pstart"), 16),
        "starttime": int(m.group("starttime"), 16),
        "type": m.group("type"),
        "id": m.group("id"),
        "user": m.group("user"),
    }


# ── Descriptions (after Proxmox's own task list, Utils.js format_task_description) ─────────────────────
# (kind, text): kind 'vm' → "VM <id> - <text>", 'ct' → "CT <id> - <text>", 'guest' → VM/CT unknown → "<id> - <text>",
# None → "<text>" plus " (<id>)" when an id is set.
TASK_TYPES: Dict[str, tuple] = {
    # Virtual machines
    "qmstart": ("vm", "Start"), "qmstop": ("vm", "Stop"), "qmshutdown": ("vm", "Shutdown"),
    "qmreboot": ("vm", "Reboot"), "qmreset": ("vm", "Reset"), "qmsuspend": ("vm", "Hibernate"),
    "qmpause": ("vm", "Pause"), "qmresume": ("vm", "Resume"), "qmcreate": ("vm", "Create"),
    "qmclone": ("vm", "Clone"), "qmdestroy": ("vm", "Destroy"), "qmmigrate": ("vm", "Migrate"),
    "qmrestore": ("vm", "Restore"), "qmconfig": ("vm", "Configure"), "qmtemplate": ("vm", "Convert to template"),
    "qmsnapshot": ("vm", "Snapshot"), "qmrollback": ("vm", "Rollback"), "qmdelsnapshot": ("vm", "Delete snapshot"),
    "qmmove": ("vm", "Move disk"), "qmigrate": ("vm", "Migrate"), "qmresize": ("vm", "Resize disk"),
    "qmimport": ("vm", "Import"), "qmremotemigrate": ("vm", "Remote migrate"), "qmsendkey": ("vm", "Send key"),
    "qmagent": ("vm", "Guest agent"), "qmdeletesnapshot": ("vm", "Delete snapshot"),
    "vncproxy": ("guest", "Console"), "spiceproxy": ("guest", "Console (SPICE)"),
    "termproxy": ("guest", "Console (xterm.js)"), "vncshell": (None, "Shell"), "spiceshell": (None, "Shell (SPICE)"),
    # Containers
    "vzstart": ("ct", "Start"), "vzstop": ("ct", "Stop"), "vzshutdown": ("ct", "Shutdown"),
    "vzreboot": ("ct", "Reboot"), "vzsuspend": ("ct", "Suspend"), "vzresume": ("ct", "Resume"),
    "vzcreate": ("ct", "Create"), "vzclone": ("ct", "Clone"), "vzdestroy": ("ct", "Destroy"),
    "vzmigrate": ("ct", "Migrate"), "vzrestore": ("ct", "Restore"), "vztemplate": ("ct", "Convert to template"),
    "vzsnapshot": ("ct", "Snapshot"), "vzrollback": ("ct", "Rollback"), "vzdelsnapshot": ("ct", "Delete snapshot"),
    "vzmount": ("ct", "Mount"), "vzumount": ("ct", "Unmount"), "move_volume": ("ct", "Move volume"),
    "vzresize": ("ct", "Resize disk"), "vzremotemigrate": ("ct", "Remote migrate"),
    # Backups, HA, bulk actions
    "vzdump": (None, "Backup"), "hamigrate": ("guest", "HA migrate"), "hastart": ("guest", "HA start"),
    "hastop": ("guest", "HA stop"), "harelocate": ("guest", "HA relocate"), "startall": (None, "Start all VMs and containers"),
    "stopall": (None, "Stop all VMs and containers"), "suspendall": (None, "Suspend all VMs"),
    "migrateall": (None, "Migrate all VMs and containers"), "pull_file": (None, "Pull file"),
    # Node, packages, services
    "aptupdate": (None, "Update package database"), "srvstart": (None, "Start service"), "srvstop": (None, "Stop service"),
    "srvrestart": (None, "Restart service"), "srvreload": (None, "Reload service"), "reboot": (None, "Reboot node"),
    "shutdown": (None, "Shut down node"), "auth-realm-sync": (None, "Realm sync"), "auth-realm-sync-test": (None, "Realm sync (preview)"),
    "pbs-download": (None, "Restore file"), "download": (None, "Download"), "imgcopy": (None, "Copy data"),
    "imgdel": (None, "Erase data"), "unknownimgdel": (None, "Destroy image from unknown guest"),
    "zfscreate": (None, "Create ZFS pool"), "zfsremove": (None, "Remove ZFS pool"), "lvmcreate": (None, "Create LVM volume group"),
    "lvmremove": (None, "Remove LVM volume group"), "lvmthincreate": (None, "Create LVM-thin pool"),
    "lvmthinremove": (None, "Remove LVM-thin pool"), "dircreate": (None, "Create directory storage"),
    "dirremove": (None, "Remove directory storage"), "diskinit": (None, "Initialize disk with GPT"),
    "wipedisk": (None, "Wipe disk"), "diskwipe": (None, "Wipe disk"), "acmenewcert": (None, "Order certificate"),
    "acmerenew": (None, "Renew certificate"), "acmerevoke": (None, "Revoke certificate"),
    "acmeregister": (None, "Register ACME account"), "acmedeactivate": (None, "Deactivate ACME account"),
    "acmeupdate": (None, "Update ACME account"), "acmerefresh": (None, "Refresh ACME account"),
    "reloadnetworkall": (None, "Apply network changes (all nodes)"), "srvreload-networking": (None, "Apply network changes"),
    "pvescheduler": (None, "Scheduler"), "vzdump-restore": (None, "Restore"), "zfsscrub": (None, "ZFS scrub"),
    "proxmox-firewall": (None, "Firewall"), "bulkstart": (None, "Bulk start"), "bulkstop": (None, "Bulk stop"),
    "bulkmigrate": (None, "Bulk migrate"), "bulksuspend": (None, "Bulk suspend"),
    # Ceph
    "cephcreatemon": (None, "Create Ceph monitor"), "cephdestroymon": (None, "Destroy Ceph monitor"),
    "cephcreatemgr": (None, "Create Ceph manager"), "cephdestroymgr": (None, "Destroy Ceph manager"),
    "cephcreateosd": (None, "Create Ceph OSD"), "cephdestroyosd": (None, "Destroy Ceph OSD"),
    "cephcreatepool": (None, "Create Ceph pool"), "cephdestroypool": (None, "Destroy Ceph pool"),
    "cephsetpool": (None, "Edit Ceph pool"), "cephcreatemds": (None, "Create Ceph metadata server"),
    "cephdestroymds": (None, "Destroy Ceph metadata server"), "cephfscreate": (None, "Create CephFS"),
    "cephcreatefs": (None, "Create CephFS"), "cephdestroyfs": (None, "Destroy CephFS"), "cephfsdestroy": (None, "Destroy CephFS"),
    "srvstart-ceph": (None, "Start Ceph service"), "cephinstall": (None, "Install Ceph"),
}


def describe(task_type: Any, task_id: Any = "") -> str:
    """Friendly description: qmstart + 100 → 'VM 100 - Start', vzdump → 'Backup', imgdel + local → 'Erase data (local)'."""
    t = str(task_type or "")
    i = str(task_id or "")
    kind, text = TASK_TYPES.get(t, (None, None))
    if text is None:
        return f"{t} ({i})" if (t and i) else (t or "Task")
    if kind == "vm":
        return f"VM {i} - {text}" if i else f"VM - {text}"
    if kind == "ct":
        return f"CT {i} - {text}" if i else f"CT - {text}"
    if kind == "guest":
        return f"{'VM/CT ' + i + ' - ' if i else ''}{text}"
    return f"{text} ({i})" if i else text


def guest_kind(task_type: Any) -> Optional[str]:
    k = TASK_TYPES.get(str(task_type or ""), (None, None))[0]
    return k if k in ("vm", "ct") else None


def task_state(status: Any, endtime: Any = None) -> str:
    """'running' | 'ok' | 'warning' | 'error' | 'unknown' from a task row's status (no status and no end = running)."""
    s = str(status or "").strip()
    if not s or s.lower() == "running":
        return "running" if not endtime else "unknown"
    if s.lower() == "unknown":
        return "unknown"
    if s == "OK":
        return "ok"
    if s.upper().startswith("WARNINGS"):
        return "warning"
    return "error"


def _int(v: Any) -> Optional[int]:
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def shape_task(t: Any) -> Optional[Dict[str, Any]]:
    """A /nodes/{n}/tasks or /cluster/tasks row → the row the frontend shows."""
    if not isinstance(t, dict) or not t.get("upid"):
        return None
    p = parse_upid(t.get("upid")) or {}
    ttype = t.get("type") or p.get("type") or ""
    tid = t.get("id") if t.get("id") is not None else p.get("id", "")
    start = _int(t.get("starttime")) or p.get("starttime")
    end = _int(t.get("endtime"))
    state = task_state(t.get("status"), end)
    vmid = _int(tid) if guest_kind(ttype) or TASK_TYPES.get(ttype, (None,))[0] == "guest" else None
    return {
        "upid": t["upid"],
        "node": t.get("node") or p.get("node"),
        "type": ttype,
        "id": tid or "",
        "user": t.get("user") or p.get("user"),
        "starttime": start,
        "endtime": end,
        "duration": (end - start) if (end and start and end >= start) else None,
        "state": state,
        "status": t.get("status") or ("running" if state == "running" else None),
        "description": describe(ttype, tid),
        "vmid": vmid,
        "kind": guest_kind(ttype),
    }


def shape_status(s: Any, upid: str) -> Dict[str, Any]:
    """GET /nodes/{n}/tasks/{upid}/status → {upid, node, type, id, user, starttime, running, state, exitstatus, description}."""
    s = s if isinstance(s, dict) else {}
    p = parse_upid(upid) or {}
    running = s.get("status") == "running"
    exitstatus = s.get("exitstatus")
    ttype = s.get("type") or p.get("type") or ""
    tid = s.get("id") if s.get("id") is not None else p.get("id", "")
    return {
        "upid": upid,
        "node": s.get("node") or p.get("node"),
        "type": ttype,
        "id": tid or "",
        "user": s.get("user") or p.get("user"),
        "starttime": _int(s.get("starttime")) or p.get("starttime"),
        "pid": _int(s.get("pid")) or p.get("pid"),
        "running": running,
        "state": "running" if running else task_state(exitstatus, 1),
        "exitstatus": exitstatus,
        "description": describe(ttype, tid),
    }


# ── List filters ─────────────────────────────────────────────────────────────────────────────────────
SOURCES = ("archive", "active", "all")
STATUSES = ("ok", "error", "warning", "unknown")
_TYPE_RE = re.compile(r"^[A-Za-z0-9_\-]{1,40}$")
_USER_RE = re.compile(r"^[^\s:,;'\"\\]{1,128}$")
MAX_LIMIT = 500


def task_filters(*, start: Any = 0, limit: Any = 50, typefilter: Any = None, userfilter: Any = None,
                 vmid: Any = None, errors: Any = False, source: Any = None, statusfilter: Any = None,
                 since: Any = None, until: Any = None) -> Dict[str, Any]:
    """Validate the Task History filters → Proxmox query params. Raises ValueError with a readable message."""
    out: Dict[str, Any] = {}
    s = _int(start if start not in (None, "") else 0)
    if s is None or s < 0 or s > 10_000_000:
        raise ValueError("start must be a number of 0 or more")
    lim = _int(limit if limit not in (None, "") else 50)
    if lim is None or not 1 <= lim <= MAX_LIMIT:
        raise ValueError(f"limit must be between 1 and {MAX_LIMIT}")
    out["start"], out["limit"] = s, lim
    if typefilter not in (None, ""):
        if not _TYPE_RE.match(str(typefilter)):
            raise ValueError("type: letters, digits, '-' and '_' only (e.g. qmstart, vzdump)")
        out["typefilter"] = str(typefilter)
    if userfilter not in (None, ""):
        if not _USER_RE.match(str(userfilter)):
            raise ValueError("user: no spaces, quotes or ':'")
        out["userfilter"] = str(userfilter)
    if vmid not in (None, ""):
        v = _int(vmid)
        if v is None or not 100 <= v <= 999_999_999:
            raise ValueError("VM ID must be between 100 and 999999999")
        out["vmid"] = v
    if errors in (True, 1, "1", "true", "True"):
        out["errors"] = 1
    if source not in (None, ""):
        if source not in SOURCES:
            raise ValueError(f"source must be one of {', '.join(SOURCES)}")
        out["source"] = source
    if statusfilter not in (None, ""):
        parts = [p.strip().lower() for p in str(statusfilter).split(",") if p.strip()]
        bad = [p for p in parts if p not in STATUSES]
        if bad or not parts:
            raise ValueError(f"status must be a list of {', '.join(STATUSES)}")
        out["statusfilter"] = ",".join(dict.fromkeys(parts))
    for name, val in (("since", since), ("until", until)):
        if val not in (None, ""):
            v = _int(val)
            if v is None or v < 0:
                raise ValueError(f"{name} must be a UNIX time (seconds)")
            out[name] = v
    if "since" in out and "until" in out and out["since"] > out["until"]:
        raise ValueError("since must be before until")
    return out


def page_info(start: int, limit: int, rows: List[Any], total: Any) -> Dict[str, Any]:
    """Paging from a `limit + 1` request: {start, limit, total (Proxmox's, if sent), has_more}."""
    t = _int(total)
    has_more = len(rows) > limit if t is None else (start + min(len(rows), limit)) < t
    return {"start": start, "limit": limit, "total": t, "has_more": bool(has_more)}


def log_window(total: Any, start: Any, limit: int) -> int:
    """Where a log read starts: the given start, or (tail mode, start None) the last `limit` lines of `total`."""
    s = _int(start)
    if s is not None:
        return max(0, s)
    t = _int(total) or 0
    return max(0, t - limit)


def log_lines(items: Any) -> List[Dict[str, Any]]:
    """[{n, t}] (n = 1-based line number), skipping junk; sorted by n."""
    out = []
    for it in items if isinstance(items, list) else []:
        if isinstance(it, dict) and _int(it.get("n")) is not None:
            out.append({"n": int(it["n"]), "t": str(it.get("t") if it.get("t") is not None else "")})
    return sorted(out, key=lambda x: x["n"])
