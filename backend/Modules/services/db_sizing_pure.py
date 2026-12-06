"""
Database sizing (Settings → Database): validation of the saved settings and the recommendations computed from the
admin's estimate (how many VMs and agents, how many people at once, and the database machine). Pure: no I/O.

Saved settings (services/db_settings_store.py, a JSON file next to the backend):
  estimate   {vms, agents, users, db_ram_gb, db_cores, ssd}   what the admin expects; only used for recommendations
  pool       {pool_size, max_overflow, pool_timeout_s, pool_recycle_s}   the backend's SQLAlchemy pool (next start)
  retention  {audit_days, sessions_days}   0 audit days = keep the audit log forever (the behaviour before this)

How the load model was derived (2026-12-05, from the code):
  - every online agent writes its last-seen time once a minute (routes/agents.py LAST_SEEN_WRITE_S) and, after a
    backend restart, reconnects with about three queries (look-up, hello, last-seen);
  - audit entries are the main growth (an agent action, a VM action, a sign-in each write one row; ~0.8 KB/row
    measured on the dev database incl. indexes);
  - each sign-in writes a `user_sessions` row (~1.2 KB, raw tickets) that nothing deleted before retention existed.
The per-day rates below are assumptions, shown in the UI; the measured row size replaces the default when the
audit log is big enough to measure.
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional

MB = 1024 * 1024
GB = 1024 * MB


class SizingError(ValueError):
    pass


# ── limits and defaults ──────────────────────────────────────────────────────

# name: (min, max, default)
ESTIMATE_FIELDS: Dict[str, tuple] = {
    "vms": (0, 100_000, 20),
    "agents": (0, 100_000, 10),
    "users": (1, 1_000, 3),          # people using the app at the same time
    "db_ram_gb": (1, 1_024, 4),      # RAM of the machine PostgreSQL runs on
    "db_cores": (1, 256, 2),
}
ESTIMATE_BOOLS = {"ssd": True}

POOL_FIELDS: Dict[str, tuple] = {
    "pool_size": (1, 100, 5),
    "max_overflow": (0, 200, 10),
    "pool_timeout_s": (1, 300, 30),
    "pool_recycle_s": (60, 86_400, 1_800),
}

# audit_days: 0 = forever, otherwise at least 30 days (the audit log is the security record).
AUDIT_DAYS_MIN = 30
RETENTION_FIELDS: Dict[str, tuple] = {
    "audit_days": (0, 3_650, 0),
    "sessions_days": (1, 365, 7),
    "history_days": (0, 3_650, 30),   # terminal history (§16); 0 = keep forever
}

# Assumed activity (rows per day), shown next to the estimate.
AUDIT_ROWS_PER_VM_DAY = 2.0       # power actions, snapshots, edits
AUDIT_ROWS_PER_AGENT_DAY = 6.0    # actions, file transfers, tray events
AUDIT_ROWS_PER_USER_DAY = 15.0    # sign-ins, mode switches, settings, user management
LOGINS_PER_USER_DAY = 3.0
AUDIT_ROW_BYTES_DEFAULT = 900
SESSION_ROW_BYTES = 1_200
AGENT_ROW_BYTES = 4_000           # sysinfo / config JSON
VM_ROW_BYTES = 1_500              # vm_metadata + disk_metadata
BASE_BYTES = 16 * MB              # catalogs, empty tables and indexes
BLOAT = 1.3                       # dead rows, index slack
QUERY_S = 0.02                    # one short query over a LAN
RECONNECT_WINDOW_S = 10.0         # agents reconnecting after a backend restart


def _int_field(name: str, value: Any, lo: int, hi: int) -> int:
    if isinstance(value, bool) or value is None:
        raise SizingError(f"{name}: a whole number is needed")
    try:
        n = int(value)
    except (TypeError, ValueError):
        raise SizingError(f"{name}: a whole number is needed")
    if isinstance(value, float) and value != n:
        raise SizingError(f"{name}: a whole number is needed")
    if not lo <= n <= hi:
        raise SizingError(f"{name}: between {lo} and {hi}")
    return n


def defaults() -> Dict[str, Any]:
    return {
        "estimate": {**{k: v[2] for k, v in ESTIMATE_FIELDS.items()}, **ESTIMATE_BOOLS},
        "pool": {k: v[2] for k, v in POOL_FIELDS.items()},
        "retention": {k: v[2] for k, v in RETENTION_FIELDS.items()},
    }


def _section(name: str, body: Any, fields: Dict[str, tuple], bools: Optional[Dict[str, bool]] = None,
             base: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    if not isinstance(body, dict):
        raise SizingError(f"{name}: an object is needed")
    bools = bools or {}
    unknown = set(body) - set(fields) - set(bools)
    if unknown:
        raise SizingError(f"{name}: unknown field {sorted(unknown)[0]}")
    out = dict(base or {})
    for k, (lo, hi, _d) in fields.items():
        if k in body:
            out[k] = _int_field(f"{name}.{k}", body[k], lo, hi)
    for k in bools:
        if k in body:
            if not isinstance(body[k], bool):
                raise SizingError(f"{name}.{k}: true or false")
            out[k] = body[k]
    return out


def validate_settings(body: Any, current: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """A full settings dict from a (possibly partial) body on top of `current` (or the defaults)."""
    if not isinstance(body, dict):
        raise SizingError("settings: an object is needed")
    unknown = set(body) - {"estimate", "pool", "retention"}
    if unknown:
        raise SizingError(f"unknown section {sorted(unknown)[0]}")
    cur = normalize(current)
    out = {
        "estimate": _section("estimate", body.get("estimate", {}), ESTIMATE_FIELDS, ESTIMATE_BOOLS, cur["estimate"]),
        "pool": _section("pool", body.get("pool", {}), POOL_FIELDS, None, cur["pool"]),
        "retention": _section("retention", body.get("retention", {}), RETENTION_FIELDS, None, cur["retention"]),
    }
    a = out["retention"]["audit_days"]
    if 0 < a < AUDIT_DAYS_MIN:
        raise SizingError(f"retention.audit_days: 0 (keep forever) or at least {AUDIT_DAYS_MIN}")
    return out


def normalize(stored: Any) -> Dict[str, Any]:
    """Stored settings merged over the defaults; anything invalid falls back to its default (never raises)."""
    out = defaults()
    if not isinstance(stored, dict):
        return out
    for sec, fields, bools in (("estimate", ESTIMATE_FIELDS, ESTIMATE_BOOLS), ("pool", POOL_FIELDS, {}),
                               ("retention", RETENTION_FIELDS, {})):
        body = stored.get(sec)
        if not isinstance(body, dict):
            continue
        for k, (lo, hi, _d) in fields.items():
            try:
                out[sec][k] = _int_field(k, body[k], lo, hi)
            except (KeyError, SizingError):
                pass
        for k in bools:
            if isinstance(body.get(k), bool):
                out[sec][k] = body[k]
    a = out["retention"]["audit_days"]
    if 0 < a < AUDIT_DAYS_MIN:
        out["retention"]["audit_days"] = AUDIT_DAYS_MIN
    return out


def estimate_input(body: Any) -> Dict[str, Any]:
    """The estimate part of a request (missing fields get defaults)."""
    if body is None:
        body = {}
    return _section("estimate", body, ESTIMATE_FIELDS, ESTIMATE_BOOLS, defaults()["estimate"])


# ── recommendations ──────────────────────────────────────────────────────────

def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def _round_up(n: float, step: int) -> int:
    return int(math.ceil(n / step) * step)


def _mb(n_bytes: float) -> int:
    return int(n_bytes // MB)


def pg_size(n_bytes: float) -> str:
    """A PostgreSQL memory setting: whole GB when exact, else MB."""
    mb = max(1, _mb(n_bytes))
    return f"{mb // 1024}GB" if mb % 1024 == 0 else f"{mb}MB"


def human_bytes(n: float) -> str:
    for unit, size in (("GB", GB), ("MB", MB), ("KB", 1024)):
        if n >= size:
            v = n / size
            return f"{v:.1f} {unit}" if v < 10 else f"{v:.0f} {unit}"
    return f"{int(n)} B"


def recommend_pool(est: Dict[str, Any]) -> Dict[str, Any]:
    agents, users = est["agents"], est["users"]
    # Steady state: agents' last-seen writes + people's pages; peak: all agents reconnecting after a restart.
    steady = (agents / 60.0) * QUERY_S + users * 2
    storm = (agents / RECONNECT_WINDOW_S) * 3 * QUERY_S
    need = max(steady, storm) + 2
    pool_size = int(_clamp(math.ceil(need), 5, 40))
    max_overflow = int(_clamp(pool_size, 5, 40))
    return {"pool_size": pool_size, "max_overflow": max_overflow, "pool_timeout_s": 30, "pool_recycle_s": 1_800}


def audit_rows_per_day(est: Dict[str, Any]) -> float:
    return (est["vms"] * AUDIT_ROWS_PER_VM_DAY + est["agents"] * AUDIT_ROWS_PER_AGENT_DAY
            + est["users"] * AUDIT_ROWS_PER_USER_DAY)


def recommend_retention(est: Dict[str, Any], audit_row_bytes: float = AUDIT_ROW_BYTES_DEFAULT) -> Dict[str, Any]:
    """Keep a year of audit log; more when it stays small, less (never under 90 days) when it gets big."""
    per_year = audit_rows_per_day(est) * 365 * audit_row_bytes * BLOAT
    if per_year <= 2 * GB:
        audit_days = 730
    elif per_year <= 10 * GB:
        audit_days = 365
    else:
        audit_days = 180 if per_year <= 40 * GB else 90
    return {"audit_days": audit_days, "sessions_days": 7}


def size_estimate(est: Dict[str, Any], retention: Dict[str, Any],
                  audit_row_bytes: float = AUDIT_ROW_BYTES_DEFAULT) -> Dict[str, Any]:
    rows_day = audit_rows_per_day(est)
    audit_day_bytes = rows_day * audit_row_bytes
    audit_days = retention["audit_days"]
    sessions = est["users"] * LOGINS_PER_USER_DAY * (retention["sessions_days"] + 1) * SESSION_ROW_BYTES
    fixed = BASE_BYTES + est["agents"] * AGENT_ROW_BYTES + est["vms"] * VM_ROW_BYTES + sessions

    def total(days: float) -> float:
        kept = days if not audit_days else min(days, audit_days)
        return (fixed + audit_day_bytes * kept) * BLOAT

    steady = None if not audit_days else total(audit_days)
    return {
        "audit_rows_per_day": round(rows_day, 1),
        "audit_row_bytes": int(audit_row_bytes),
        "growth_per_month_bytes": int(audit_day_bytes * 30 * BLOAT),
        "after_1y_bytes": int(total(365)),
        "after_3y_bytes": int(total(3 * 365)),
        "steady_bytes": None if steady is None else int(steady),  # with retention, it stops growing here
        "hot_bytes": int(total(30)),  # what is read often: everything but old audit rows
    }


def recommend_machine(est: Dict[str, Any], data_bytes: float, hot_bytes: float, max_connections: int) -> Dict[str, Any]:
    load = est["vms"] + est["agents"]
    cores = 1 if load < 200 else 2 if load < 2_000 else 4 if load < 20_000 else 8
    # The often-read data cached (old audit rows are rarely read) + per-connection memory + PostgreSQL and the OS.
    ram_need = hot_bytes + max_connections * 10 * MB + 768 * MB
    ram_gb = next((g for g in (1, 2, 4, 8, 16, 32, 64) if g * GB >= ram_need), 64)
    disk_gb = max(10, math.ceil((2 * data_bytes + 2 * GB) / GB))  # room for vacuum, WAL, a backup copy
    return {"ram_gb": ram_gb, "cores": cores, "disk_gb": disk_gb}


# PostgreSQL settings that need a server restart (the rest take a reload).
RESTART_SETTINGS = {"max_connections", "shared_buffers", "wal_buffers"}


def recommend_postgres(est: Dict[str, Any], pool: Dict[str, Any]) -> List[Dict[str, Any]]:
    ram = est["db_ram_gb"] * GB
    needed = pool["pool_size"] + pool["max_overflow"] + 10  # + psql, backups, monitoring, reserved slots
    max_conn = max(100, _round_up(needed * 1.25, 10))
    shared = _clamp(ram * 0.25, 128 * MB, 8 * GB)
    work = _clamp((ram - shared) / (max_conn * 3), 4 * MB, 64 * MB)
    maint = _clamp(ram / 16, 64 * MB, 1 * GB)
    ssd = est["ssd"]
    rows = [
        ("max_connections", str(max_conn),
         f"Backend pool {pool['pool_size']} + {pool['max_overflow']} overflow, plus room for psql, backups and monitoring"),
        ("shared_buffers", pg_size(shared), "About 25% of the database machine's RAM"),
        ("effective_cache_size", pg_size(ram * 0.75), "About 75% of RAM: what PostgreSQL may expect the OS to cache"),
        ("work_mem", pg_size(work), "Per sort or hash in a query; kept small because the app's queries are simple"),
        ("maintenance_work_mem", pg_size(maint), "For VACUUM and index builds (the retention clean-up deletes in bulk)"),
        ("wal_buffers", "16MB" if shared >= 512 * MB else "-1", "-1 = automatic (enough for a small server)"),
        ("checkpoint_completion_target", "0.9", "Spreads checkpoint writes out"),
        ("min_wal_size", "256MB" if ram >= 2 * GB else "80MB", "WAL kept for reuse"),
        ("max_wal_size", "2GB" if ram >= 4 * GB else "1GB", "WAL between checkpoints"),
        ("random_page_cost", "1.1" if ssd else "4", "SSD storage" if ssd else "Spinning disks"),
        ("effective_io_concurrency", "200" if ssd else "2", "SSD storage" if ssd else "Spinning disks"),
    ]
    return [{"name": n, "value": v, "why": why, "restart": n in RESTART_SETTINGS} for n, v, why in rows]


def _sql_literal(v: str) -> str:
    return "'" + v.replace("'", "''") + "'"


def apply_commands(settings: List[Dict[str, Any]], db_name: str = "local_pve") -> Dict[str, str]:
    """Copy-paste text for the database machine (psql as the postgres superuser) and for docker compose."""
    alters = "\n".join(f"ALTER SYSTEM SET {s['name']} = {_sql_literal(s['value'])};" for s in settings)
    restart = any(s["restart"] for s in settings)
    psql = (
        "# On the database machine, as root (PostgreSQL's superuser is 'postgres'):\n"
        "sudo -u postgres psql <<'SQL'\n"
        f"{alters}\n"
        + ("SQL\n# Some of these need a restart:\nsudo systemctl restart postgresql\n" if restart
           else "SELECT pg_reload_conf();\nSQL\n")
        + "# Check:\nsudo -u postgres psql -c \"SELECT name, setting, unit, pending_restart FROM pg_settings "
        "WHERE name IN (" + ", ".join(_sql_literal(s["name"]) for s in settings) + ");\""
    )
    # A folded scalar (>) joins the lines with spaces: one `postgres -c a=b -c c=d …` command line.
    compose = (
        "# docker-compose.yml, under the \"postgres\" service, then: docker compose up -d postgres\n"
        "    command: >\n"
        "      postgres\n"
        + "".join(f"      -c {s['name']}={s['value']}\n" for s in settings)
    ).rstrip("\n")
    return {"psql": psql, "compose": compose}


def warnings(est: Dict[str, Any], pool: Dict[str, Any], machine: Dict[str, Any],
             server: Optional[Dict[str, Any]]) -> List[str]:
    out: List[str] = []
    if est["db_ram_gb"] < machine["ram_gb"]:
        out.append(f"The database machine has {est['db_ram_gb']} GB RAM; about {machine['ram_gb']} GB is recommended "
                   "for this size.")
    if est["db_cores"] < machine["cores"]:
        out.append(f"{machine['cores']} CPU cores are recommended for the database machine (you entered "
                   f"{est['db_cores']}).")
    mc = (server or {}).get("max_connections")
    try:
        mc = int(mc) if mc is not None else None
    except (TypeError, ValueError):
        mc = None
    if mc is not None and pool["pool_size"] + pool["max_overflow"] + 5 > mc:
        out.append(f"The pool can open {pool['pool_size'] + pool['max_overflow']} connections, but the server allows "
                   f"only {mc} (minus a few reserved). Raise max_connections first, or the backend will get "
                   "connection errors under load.")
    return out


def recommend(est: Dict[str, Any], pool: Dict[str, Any], retention: Dict[str, Any],
              audit_row_bytes: Optional[float] = None, server: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Everything the page shows for an estimate. `pool`/`retention` are the values being edited (the PostgreSQL
    settings and the size follow them); the recommended ones come back separately."""
    row_bytes = audit_row_bytes or AUDIT_ROW_BYTES_DEFAULT
    rec_pool = recommend_pool(est)
    rec_retention = recommend_retention(est, row_bytes)
    size = size_estimate(est, retention, row_bytes)
    pg = recommend_postgres(est, pool)
    max_conn = int(next(s["value"] for s in pg if s["name"] == "max_connections"))
    data = size["steady_bytes"] if size["steady_bytes"] is not None else size["after_3y_bytes"]
    machine = recommend_machine(est, data, size["hot_bytes"], max_conn)
    current = (server or {}).get("settings") or {}
    for s in pg:
        s["current"] = current.get(s["name"])
    return {
        "pool": rec_pool,
        "retention": rec_retention,
        "size": size,
        "machine": machine,
        "postgres": pg,
        "commands": apply_commands(pg),
        "warnings": warnings(est, pool, machine, {"max_connections": current.get("max_connections")}),
        "assumptions": {
            "audit_rows_per_vm_day": AUDIT_ROWS_PER_VM_DAY,
            "audit_rows_per_agent_day": AUDIT_ROWS_PER_AGENT_DAY,
            "audit_rows_per_user_day": AUDIT_ROWS_PER_USER_DAY,
            "logins_per_user_day": LOGINS_PER_USER_DAY,
            "agent_last_seen_writes_per_min": 1,
        },
    }


# ── retention ────────────────────────────────────────────────────────────────

APP_SESSION_MAX_S = 12 * 3600  # app_auth_pure: an app session lives 12 h at most


def cleanup_cutoffs(retention: Dict[str, Any], now) -> Dict[str, Any]:
    """What the clean-up deletes, as cut-off times (None = keep). `now` is an aware datetime."""
    from datetime import timedelta
    a = retention.get("audit_days") or 0
    s = retention.get("sessions_days") or RETENTION_FIELDS["sessions_days"][2]
    h = retention.get("history_days") or 0
    return {
        "audit_before": (now - timedelta(days=a)) if a else None,
        # user_sessions / app_sessions / legacy_sessions that ended more than `s` days ago
        "sessions_ended_before": now - timedelta(days=s),
        "app_sessions_created_before": now - timedelta(days=s, seconds=APP_SESSION_MAX_S),
        # terminal history rows older than `h` days (0 = keep forever)
        "history_before": (now - timedelta(days=h)) if h else None,
    }
