"""
Pure helpers for PVE Management → Ceph (2026-12-06): install-state detection, `ceph status` shaping, the OSD tree,
daemon/pool/FS lists, and validation of every write. No I/O; used by routes/pve_ceph.py and the offline check.

Install states (from GET /nodes/{n}/ceph/status and the node's package list):
  not_installed    "binary not installed: /usr/bin/ceph-mon" (Proxmox VE 9 says exactly this)
  not_initialized  "pveceph configuration not initialized" (packages there, no /etc/pve/ceph.conf yet)
  no_monitor       "rados_connect failed" / "got timeout" / "no monitor" (initialized, but no monitor answers)
  ok               the status came back
  forbidden        Proxmox refused the read (403)
  error            anything else (message kept)
"""
from __future__ import annotations

import ipaddress
import re
from typing import Any, Dict, Iterable, List, Optional

# ── Install state ────────────────────────────────────────────────────────────────────────────────────
_NOT_INSTALLED = ("binary not installed", "ceph is not installed", "not installed", "please install ceph")
_NOT_INITIALIZED = ("not initialized", "not initialised", "missing '/etc/pve/ceph.conf'", "/etc/pve/ceph.conf",
                    "no ceph.conf", "ceph configuration not")
_NO_MONITOR = ("rados_connect failed", "got timeout", "no monitor", "monclient", "unable to get monitor",
               "connection refused", "error connecting to the cluster", "timed out")

# Packages that only a Ceph server node has (ceph-fuse / ceph-common are also on plain PVE nodes as clients).
SERVER_PACKAGES = ("ceph", "ceph-mon", "ceph-osd", "ceph-mgr", "ceph-base")


def ceph_packages(versions: Any) -> Dict[str, str]:
    """GET /nodes/{n}/apt/versions → {package: version} for the Ceph packages that are installed."""
    out: Dict[str, str] = {}
    for p in versions if isinstance(versions, list) else []:
        if not isinstance(p, dict):
            continue
        name = str(p.get("Package") or "")
        if not name.startswith("ceph"):
            continue
        state = str(p.get("CurrentState") or "").lower()
        ver = p.get("Version") or p.get("OldVersion")
        if state in ("installed", "") and ver:
            out[name] = str(ver)
    return out


def classify_status_error(status: int, message: str, packages: Optional[Dict[str, str]] = None) -> str:
    """A failed GET …/ceph/status (HTTP status + Proxmox message) → install state."""
    low = (message or "").lower()
    if status == 401:
        return "unauthorized"
    if status == 403 or "permission check failed" in low:
        return "forbidden"
    if any(m in low for m in _NOT_INSTALLED):
        return "not_installed"
    if any(m in low for m in _NOT_INITIALIZED):
        return "not_initialized"
    if any(m in low for m in _NO_MONITOR):
        return "no_monitor"
    if packages is not None and not any(p in packages for p in SERVER_PACKAGES):
        return "not_installed"
    return "error"


def installed_version(packages: Dict[str, str]) -> Optional[str]:
    for p in ("ceph", "ceph-mon", "ceph-osd", "ceph-mgr", "ceph-base", "ceph-common"):
        if packages.get(p):
            return packages[p]
    return None


# ── Install (pveceph install through the node terminal) ──────────────────────────────────────────────
REPOSITORIES = (
    {"id": "no-subscription", "label": "No-Subscription", "hint": "Free updates; fine for test and home labs."},
    {"id": "enterprise", "label": "Enterprise", "hint": "Needs a valid Proxmox subscription on every node."},
    {"id": "test", "label": "Test", "hint": "Pre-release packages; not for production."},
)
_REPO_IDS = tuple(r["id"] for r in REPOSITORIES)
_RELEASE_RE = re.compile(r"^[a-z]{3,20}$")


def fallback_releases(pve_version: Any) -> List[Dict[str, Any]]:
    """When GET /nodes/{n}/ceph/releases isn't there (Proxmox VE before 9.2): the default release per major version."""
    major = None
    m = re.match(r"^(\d+)", str(pve_version or ""))
    if m:
        major = int(m.group(1))
    if major is not None and major <= 8:
        return [{"release": "reef", "version": "18.2", "default": True, "available": True, "unsupported": False},
                {"release": "squid", "version": "19.2", "default": False, "available": True, "unsupported": False}]
    return [{"release": "squid", "version": "19.2", "default": True, "available": True, "unsupported": False}]


def shape_releases(items: Any) -> List[Dict[str, Any]]:
    out = []
    for r in items if isinstance(items, list) else []:
        if not isinstance(r, dict) or not _RELEASE_RE.match(str(r.get("release") or "")):
            continue
        out.append({"release": r["release"], "version": str(r.get("version") or ""),
                    "default": bool(r.get("is-default")), "available": bool(r.get("available", True)),
                    "unsupported": bool(r.get("unsupported"))})
    return out


def install_command(release: str, repository: str, releases: Iterable[Dict[str, Any]]) -> Dict[str, str]:
    """Validated termproxy arguments for `pveceph install`: cmd 'ceph_install', cmd-opts as NUL-separated words
    (the format Proxmox's own install wizard sends), and a readable preview."""
    known = {r["release"]: r for r in releases}
    if release not in known:
        raise ValueError(f"Choose a Ceph release this node offers ({', '.join(known) or 'none'}).")
    if not known[release].get("available", True):
        raise ValueError(f"Ceph {release} isn't available for this node.")
    if repository not in _REPO_IDS:
        raise ValueError(f"repository must be one of {', '.join(_REPO_IDS)}")
    words = ["--version", release, "--repository", repository]
    return {"cmd": "ceph_install", "cmd_opts": "\0".join(words), "preview": "pveceph install " + " ".join(words)}


# ── Status ───────────────────────────────────────────────────────────────────────────────────────────
def _num(v: Any) -> Optional[float]:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _i(v: Any) -> Optional[int]:
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def shape_status(s: Any) -> Dict[str, Any]:
    """`ceph status` JSON (GET /nodes/{n}/ceph/status or /cluster/ceph/status) → what the Status tab shows."""
    s = s if isinstance(s, dict) else {}
    health = s.get("health") if isinstance(s.get("health"), dict) else {}
    checks = []
    for name, c in (health.get("checks") or {}).items() if isinstance(health.get("checks"), dict) else []:
        c = c if isinstance(c, dict) else {}
        summ = c.get("summary") if isinstance(c.get("summary"), dict) else {}
        detail = [str(d.get("message")) for d in c.get("detail") or [] if isinstance(d, dict) and d.get("message")]
        checks.append({"name": name, "severity": c.get("severity") or "HEALTH_WARN",
                       "message": summ.get("message") or name, "count": summ.get("count"),
                       "muted": bool(c.get("muted")), "detail": detail[:20]})
    order = {"HEALTH_ERR": 0, "HEALTH_WARN": 1}
    checks.sort(key=lambda c: (order.get(c["severity"], 2), c["name"]))

    monmap = s.get("monmap") if isinstance(s.get("monmap"), dict) else {}
    mons = [m.get("name") for m in monmap.get("mons") or [] if isinstance(m, dict)]
    mgrmap = s.get("mgrmap") if isinstance(s.get("mgrmap"), dict) else {}
    standbys = [m.get("name") for m in mgrmap.get("standbys") or [] if isinstance(m, dict)]
    osdmap = s.get("osdmap") if isinstance(s.get("osdmap"), dict) else {}
    if isinstance(osdmap.get("osdmap"), dict):  # older Ceph nests it
        osdmap = osdmap["osdmap"]
    pgmap = s.get("pgmap") if isinstance(s.get("pgmap"), dict) else {}
    states = [{"state": p.get("state_name"), "count": _i(p.get("count")) or 0}
              for p in pgmap.get("pgs_by_state") or [] if isinstance(p, dict) and p.get("state_name")]
    states.sort(key=lambda p: -p["count"])
    fsmap = s.get("fsmap") if isinstance(s.get("fsmap"), dict) else {}
    return {
        "fsid": s.get("fsid"),
        "health": {"status": health.get("status") or "HEALTH_UNKNOWN", "checks": checks},
        "mon": {"total": len(mons) or _i(monmap.get("num_mons")) or 0, "names": mons,
                "quorum": [q for q in s.get("quorum_names") or [] if isinstance(q, str)]},
        "mgr": {"active": mgrmap.get("active_name") or None, "available": bool(mgrmap.get("available")),
                "standbys": standbys or [], "num_standbys": _i(mgrmap.get("num_standbys")) or len(standbys)},
        "osd": {"total": _i(osdmap.get("num_osds")) or 0, "up": _i(osdmap.get("num_up_osds")) or 0,
                "in": _i(osdmap.get("num_in_osds")) or 0},
        "pg": {"total": _i(pgmap.get("num_pgs")) or 0, "states": states, "pools": _i(pgmap.get("num_pools")) or 0,
               "objects": _i(pgmap.get("num_objects")) or 0},
        "usage": {"used": _num(pgmap.get("bytes_used")), "total": _num(pgmap.get("bytes_total")),
                  "avail": _num(pgmap.get("bytes_avail")), "data": _num(pgmap.get("data_bytes"))},
        "io": {"read_bps": _num(pgmap.get("read_bytes_sec")) or 0, "write_bps": _num(pgmap.get("write_bytes_sec")) or 0,
               "read_ops": _num(pgmap.get("read_op_per_sec")) or 0, "write_ops": _num(pgmap.get("write_op_per_sec")) or 0},
        "mds": {"up": _i(fsmap.get("up")) or 0, "in": _i(fsmap.get("in")) or 0,
                "standby": _i(fsmap.get("up:standby")) or 0},
    }


# ── Daemons, OSDs, pools, CephFS ─────────────────────────────────────────────────────────────────────
def shape_daemons(items: Any) -> List[Dict[str, Any]]:
    """GET …/ceph/mon | mgr | mds → [{name, host, addr, state, quorum?, rank?, version, fs_name?}]."""
    out = []
    for d in items if isinstance(items, list) else []:
        if not isinstance(d, dict) or not d.get("name"):
            continue
        row = {"name": str(d["name"]), "host": d.get("host"), "addr": d.get("addr"),
               "state": d.get("state") or "unknown", "version": d.get("ceph_version_short") or d.get("ceph_version"),
               "direxists": d.get("direxists")}
        if "quorum" in d:
            row["quorum"] = bool(d.get("quorum"))
        if d.get("rank") is not None:
            row["rank"] = d.get("rank")
        if "fs_name" in d:
            row["fs_name"] = d.get("fs_name")
        if "standby_replay" in d:
            row["standby_replay"] = bool(d.get("standby_replay"))
        out.append(row)
    return sorted(out, key=lambda r: r["name"])


def flatten_osd_tree(tree: Any) -> Dict[str, Any]:
    """GET …/ceph/osd ({root, flags}) → {osds: [rows], hosts: [names], flags: [..]} (OSDs under their host)."""
    tree = tree if isinstance(tree, dict) else {}
    osds: List[Dict[str, Any]] = []
    hosts: List[str] = []

    def walk(n: Any, host: Optional[str]) -> None:
        if not isinstance(n, dict):
            return
        t = n.get("type")
        if t == "host":
            host = n.get("name")
            if host and host not in hosts:
                hosts.append(host)
        if t == "osd":
            total = _num(n.get("total_space"))
            used = _num(n.get("bytes_used"))
            frac = _num(n.get("percent_used"))
            osds.append({
                "id": _i(n.get("id")), "name": n.get("name") or f"osd.{n.get('id')}", "host": n.get("host") or host,
                "up": n.get("status") == "up", "status": n.get("status") or "unknown", "in": bool(_i(n.get("in"))),
                "device_class": n.get("device_class"), "crush_weight": _num(n.get("crush_weight")),
                "reweight": _num(n.get("reweight")), "total": total, "used": used,
                "used_fraction": (frac / 100.0) if frac is not None else ((used / total) if used is not None and total else None),
                "apply_latency_ms": _num(n.get("apply_latency_ms")), "commit_latency_ms": _num(n.get("commit_latency_ms")),
                "osdtype": n.get("osdtype"), "blfsdev": n.get("blfsdev"), "dbdev": n.get("dbdev"), "waldev": n.get("waldev"),
                "version": n.get("version"),
            })
        for c in n.get("children") or []:
            walk(c, host)

    walk(tree.get("root"), None)
    flags = [f for f in str(tree.get("flags") or "").split(",") if f]
    osds.sort(key=lambda o: (o["id"] is None, o["id"] or 0))
    return {"osds": osds, "hosts": hosts, "flags": flags}


def shape_pools(items: Any) -> List[Dict[str, Any]]:
    out = []
    for p in items if isinstance(items, list) else []:
        if not isinstance(p, dict) or not p.get("pool_name"):
            continue
        apps = p.get("application_metadata")
        out.append({
            "name": p["pool_name"], "id": _i(p.get("pool")), "type": p.get("type") or "replicated",
            "size": _i(p.get("size")), "min_size": _i(p.get("min_size")), "pg_num": _i(p.get("pg_num")),
            "pg_num_final": _i(p.get("pg_num_final")), "pg_num_min": _i(p.get("pg_num_min")),
            "pg_autoscale_mode": p.get("pg_autoscale_mode"), "crush_rule": p.get("crush_rule_name") or p.get("crush_rule"),
            "used": _num(p.get("bytes_used")), "used_fraction": _num(p.get("percent_used")),
            "applications": sorted(apps.keys()) if isinstance(apps, dict) else [],
            "target_size": p.get("target_size"), "target_size_ratio": _num(p.get("target_size_ratio")),
        })
    return sorted(out, key=lambda p: p["name"])


def shape_fs(items: Any) -> List[Dict[str, Any]]:
    out = []
    for f in items if isinstance(items, list) else []:
        if isinstance(f, dict) and f.get("name"):
            out.append({"name": f["name"], "metadata_pool": f.get("metadata_pool"),
                        "data_pools": [str(x) for x in f.get("data_pools") or []] or ([f["data_pool"]] if f.get("data_pool") else [])})
    return sorted(out, key=lambda f: f["name"])


def shape_rules(items: Any) -> List[str]:
    return sorted(r["name"] for r in items if isinstance(r, dict) and r.get("name")) if isinstance(items, list) else []


# ── Validation of writes (each returns the Proxmox form body; raises ValueError) ─────────────────────
_ID_RE = re.compile(r"^[a-zA-Z0-9]([a-zA-Z0-9\-]*[a-zA-Z0-9])?$")
_POOL_RE = re.compile(r"^[^:/\s]+$")
_DEV_RE = re.compile(r"^/dev/[A-Za-z0-9][A-Za-z0-9/_.:\-]*$")
_CLASS_RE = re.compile(r"^[A-Za-z0-9_\-]{1,32}$")
_TARGET_RE = re.compile(r"^(\d+(\.\d+)?)([KMGT])?$")
APPLICATIONS = ("rbd", "cephfs", "rgw")
AUTOSCALE = ("on", "off", "warn")


def _blank(v: Any) -> bool:
    return v is None or (isinstance(v, str) and not v.strip())


def daemon_id(v: Any, what: str = "ID") -> str:
    s = str(v or "").strip()
    if not s or len(s) > 200 or not _ID_RE.match(s):
        raise ValueError(f"{what}: letters, digits and '-' (not at the start or end)")
    return s


def cidr(v: Any, what: str) -> str:
    s = str(v or "").strip()
    if "/" not in s:
        raise ValueError(f"{what}: a network with a prefix length, e.g. 10.0.0.0/24")
    try:
        net = ipaddress.ip_network(s, strict=False)
    except ValueError:
        raise ValueError(f"{what}: '{s}' isn't a network (e.g. 10.0.0.0/24)")
    return str(net)


def _int_in(v: Any, lo: int, hi: int, what: str) -> int:
    try:
        n = int(v)
        if isinstance(v, float) and v != n:
            raise ValueError
    except (TypeError, ValueError):
        raise ValueError(f"{what} must be a whole number")
    if not lo <= n <= hi:
        raise ValueError(f"{what} must be between {lo} and {hi}")
    return n


def init_body(network: Any = None, cluster_network: Any = None, size: Any = None, min_size: Any = None) -> Dict[str, Any]:
    body: Dict[str, Any] = {}
    if not _blank(network):
        body["network"] = cidr(network, "Public network")
    if not _blank(cluster_network):
        body["cluster-network"] = cidr(cluster_network, "Cluster network")
    sz = _int_in(size, 1, 7, "Size") if not _blank(size) else None
    ms = _int_in(min_size, 1, 7, "Min. size") if not _blank(min_size) else None
    if sz is not None and ms is not None and ms > sz:
        raise ValueError("Min. size can't be larger than Size")
    if sz is not None:
        body["size"] = sz
    if ms is not None:
        body["min_size"] = ms
    return body


def mon_body(mon_address: Any = None) -> Dict[str, Any]:
    if _blank(mon_address):
        return {}
    addrs = [a.strip() for a in re.split(r"[,;\s]+", str(mon_address)) if a.strip()]
    for a in addrs:
        try:
            ipaddress.ip_address(a)
        except ValueError:
            raise ValueError(f"Monitor address: '{a}' isn't an IP address")
    return {"mon-address": ",".join(addrs)}


def device(v: Any, what: str) -> str:
    s = str(v or "").strip()
    if not _DEV_RE.match(s) or ".." in s or len(s) > 255:
        raise ValueError(f"{what}: a block device path such as /dev/sdb")
    return s


def osd_body(dev: Any, db_dev: Any = None, db_dev_size: Any = None, wal_dev: Any = None, wal_dev_size: Any = None,
             encrypted: Any = False, crush_device_class: Any = None) -> Dict[str, Any]:
    body: Dict[str, Any] = {"dev": device(dev, "Disk")}
    if not _blank(db_dev):
        body["db_dev"] = device(db_dev, "DB disk")
        if body["db_dev"] == body["dev"]:
            raise ValueError("The DB disk must be a different disk")
        if not _blank(db_dev_size):
            n = _num(db_dev_size)
            if n is None or n < 1:
                raise ValueError("DB size: at least 1 GiB")
            body["db_dev_size"] = n
    elif not _blank(db_dev_size):
        raise ValueError("DB size needs a DB disk")
    if not _blank(wal_dev):
        body["wal_dev"] = device(wal_dev, "WAL disk")
        if body["wal_dev"] == body["dev"]:
            raise ValueError("The WAL disk must be a different disk")
        if not _blank(wal_dev_size):
            n = _num(wal_dev_size)
            if n is None or n < 0.5:
                raise ValueError("WAL size: at least 0.5 GiB")
            body["wal_dev_size"] = n
    elif not _blank(wal_dev_size):
        raise ValueError("WAL size needs a WAL disk")
    if encrypted:
        body["encrypted"] = 1
    if not _blank(crush_device_class):
        c = str(crush_device_class).strip()
        if not _CLASS_RE.match(c):
            raise ValueError("Device class: letters, digits, '-' and '_' (e.g. hdd, ssd, nvme)")
        body["crush-device-class"] = c
    return body


_SERVICE_RE = re.compile(r"^(ceph|mon|mds|osd|mgr)(\.[a-zA-Z0-9]([a-zA-Z0-9\-]*[a-zA-Z0-9])?)?$")
SERVICE_ACTIONS = ("start", "stop", "restart")


def service_name(v: Any) -> str:
    """A Ceph service for POST …/ceph/start|stop|restart: 'ceph' (all), 'osd.3', 'mon.pve', 'mgr', …"""
    s = str(v or "").strip()
    if len(s) > 210 or not _SERVICE_RE.match(s):
        raise ValueError("Service: ceph, or mon|mgr|mds|osd with an optional .<id> (e.g. osd.3)")
    return s


def osd_id(v: Any) -> int:
    return _int_in(v, 0, 1_000_000, "OSD ID")


def pool_name(v: Any) -> str:
    s = str(v or "").strip()
    if not s or len(s) > 128 or not _POOL_RE.match(s):
        raise ValueError("Pool name: no spaces, ':' or '/'")
    return s


def pool_body(data: Dict[str, Any], create: bool) -> Dict[str, Any]:
    """Create (create=True: name required, add_storages allowed) or edit (only the fields that were sent)."""
    body: Dict[str, Any] = {}
    if create:
        body["name"] = pool_name(data.get("name"))
    if not _blank(data.get("size")):
        body["size"] = _int_in(data["size"], 1, 7, "Size")
    if not _blank(data.get("min_size")):
        body["min_size"] = _int_in(data["min_size"], 1, 7, "Min. size")
    if "size" in body and "min_size" in body and body["min_size"] > body["size"]:
        raise ValueError("Min. size can't be larger than Size")
    if not _blank(data.get("pg_num")):
        body["pg_num"] = _int_in(data["pg_num"], 1, 32768, "PGs")
    if not _blank(data.get("pg_num_min")):
        body["pg_num_min"] = _int_in(data["pg_num_min"], 0, 32768, "Min. PGs")
    if not _blank(data.get("pg_autoscale_mode")):
        if data["pg_autoscale_mode"] not in AUTOSCALE:
            raise ValueError("PG autoscale mode must be on, off or warn")
        body["pg_autoscale_mode"] = data["pg_autoscale_mode"]
    if not _blank(data.get("application")):
        if data["application"] not in APPLICATIONS:
            raise ValueError("Application must be rbd, cephfs or rgw")
        body["application"] = data["application"]
    if not _blank(data.get("crush_rule")):
        r = str(data["crush_rule"]).strip()
        if not re.match(r"^[A-Za-z0-9_.\-]{1,64}$", r):
            raise ValueError("CRUSH rule: a rule name such as replicated_rule")
        body["crush_rule"] = r
    if not _blank(data.get("target_size")):
        t = str(data["target_size"]).strip().upper()
        if not _TARGET_RE.match(t):
            raise ValueError("Target size: a number with an optional K, M, G or T (e.g. 500G)")
        body["target_size"] = t
    if not _blank(data.get("target_size_ratio")):
        r = _num(data["target_size_ratio"])
        if r is None or r < 0:
            raise ValueError("Target ratio must be 0 or more")
        body["target_size_ratio"] = r
    if create and data.get("add_storages"):
        body["add_storages"] = 1
    if not create and not body:
        raise ValueError("Nothing to change")
    return body


def fs_body(name: Any = None, pg_num: Any = None, add_storage: Any = False) -> Dict[str, Any]:
    n = "cephfs" if _blank(name) else str(name).strip()
    if not _POOL_RE.match(n) or len(n) > 128:
        raise ValueError("CephFS name: no spaces, ':' or '/'")
    body: Dict[str, Any] = {"name": n}
    if not _blank(pg_num):
        body["pg_num"] = _int_in(pg_num, 8, 32768, "PGs")
    if add_storage:
        body["add-storage"] = 1
    return body


def log_lines(items: Any) -> List[Dict[str, Any]]:
    out = []
    for it in items if isinstance(items, list) else []:
        if isinstance(it, dict) and _i(it.get("n")) is not None:
            out.append({"n": int(it["n"]), "t": str(it.get("t") if it.get("t") is not None else "")})
    return sorted(out, key=lambda x: x["n"])
