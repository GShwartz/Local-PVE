"""
Settings → Database: the saved settings (services/db_sizing_pure.py) in a JSON file, not in the database, because
the backend needs the pool size before it can open its first connection. Read by Modules/database/connection.py
at import (the pool is built once per start) and by the retention clean-up on every run.

File: $DB_SETTINGS_FILE, default backend/db_settings.json (gitignored; created on the first save). Environment
variables DB_POOL_SIZE, DB_MAX_OVERFLOW, DB_POOL_TIMEOUT, DB_POOL_RECYCLE win over the file (the page shows them
as "set by the environment"). Deliberately no imports from Modules.database (connection.py imports this module).
"""
from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from Modules.services import db_sizing_pure as Z

_BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

ENV_POOL = {
    "pool_size": "DB_POOL_SIZE",
    "max_overflow": "DB_MAX_OVERFLOW",
    "pool_timeout_s": "DB_POOL_TIMEOUT",
    "pool_recycle_s": "DB_POOL_RECYCLE",
}


def settings_path() -> str:
    p = os.getenv("DB_SETTINGS_FILE") or "db_settings.json"
    return p if os.path.isabs(p) else os.path.join(_BACKEND_DIR, p)


def load_raw() -> Optional[Dict[str, Any]]:
    try:
        with open(settings_path(), "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def load() -> Dict[str, Any]:
    """The saved settings over the defaults (never raises; a bad file = defaults)."""
    raw = load_raw()
    out = Z.normalize(raw)
    meta = raw.get("meta") if isinstance(raw, dict) and isinstance(raw.get("meta"), dict) else {}
    out["meta"] = {k: meta.get(k) for k in ("updated_at", "updated_by")}
    return out


def save(settings: Dict[str, Any], who: Optional[str]) -> Dict[str, Any]:
    """Write validated settings atomically (temp file + replace)."""
    body = {k: settings[k] for k in ("estimate", "pool", "retention")}
    body["meta"] = {"updated_at": datetime.now(timezone.utc).isoformat(), "updated_by": who}
    path = settings_path()
    folder = os.path.dirname(path) or "."
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".db_settings.", suffix=".tmp", dir=folder)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(body, f, indent=2)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return load()


def env_pool_overrides() -> Dict[str, int]:
    out: Dict[str, int] = {}
    for key, env in ENV_POOL.items():
        v = os.getenv(env)
        if v is None or v.strip() == "":
            continue
        lo, hi, _d = Z.POOL_FIELDS[key]
        try:
            out[key] = Z._int_field(env, v.strip(), lo, hi)
        except Z.SizingError:
            pass  # a bad value is ignored (the file or the default applies)
    return out


def effective_pool() -> Dict[str, int]:
    """What the next start uses: the saved pool, then the environment on top."""
    return {**load()["pool"], **env_pool_overrides()}


def engine_kwargs(pool: Optional[Dict[str, int]] = None) -> Dict[str, Any]:
    p = pool or effective_pool()
    return {"pool_size": p["pool_size"], "max_overflow": p["max_overflow"], "pool_timeout": p["pool_timeout_s"],
            "pool_recycle": p["pool_recycle_s"]}
