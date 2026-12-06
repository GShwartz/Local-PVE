"""
Agents settings (Phase 4, docs/AGENTS_DESIGN.md §14): pure helpers, no I/O.

Two levels of action defaults:
- **global** (scope "global" in the `agent_settings` table): every field, built-in default when missing.
  It may also carry a global `screenshot_watcher` (same schema as the per-agent one in `agents.config`).
- **per agent** (scope = the agent id): a sparse override of any field; a missing or null field inherits.

Where they take effect:
- `apply_action_defaults` fills a parameter the UI left out when an action is sent (POST /agents/{id}/actions);
  explicit parameters always win.
- The agent cards pre-fill their controls from the effective settings (GET /agent-settings/agents/{id}).
- `effective_agent_config` is the agent's watcher view: its own `agents.config`, plus the global screenshot
  watcher when the agent has none of its own. `pushed_config` adds the effective `tray` policy: that is what gets
  pushed to an agent (on connect, and when a save changes it).

Not an action default: `tray.allow_update` (agent 2.5.1, Windows): may a logged-on user update the agent from the
tray icon? Off by default (any user signed in to the machine could start it). The agent's service enforces it and
reports every tray-started update (done, failed, refused) as an audit event.
"""
from __future__ import annotations

import copy
from typing import Any, Dict, Optional, Tuple

from Modules.services import agent_history_pure
from Modules.services.agents_pure import ParamError, validate_agent_config

RECORDER_KEY = agent_history_pure.RECORDER_KEY  # "history_recorder" (§16), carried like the global watcher
# Config sections that live in agents.config (not SPEC action defaults) but may also have a global default here.
_CONFIG_KEYS = ("screenshot_watcher", RECORDER_KEY)

WIN_SHELLS = ("powershell", "cmd")
LINUX_SHELLS = ("bash", "sh")
WIN_INTERPRETERS = ("powershell", "cmd", "python")
LINUX_INTERPRETERS = ("bash", "sh", "python")
MESSAGE_BUTTONS = ("ok", "yesno")

# section -> field -> (kind, built-in default, limits). Kinds: enum (allowed values), int ((lo, hi)),
# bool (None), text (max length; non-empty), path (max length; non-empty, no NUL).
SPEC: Dict[str, Dict[str, Tuple[str, Any, Any]]] = {
    "shell": {
        "windows_shell": ("enum", "powershell", WIN_SHELLS),
        "linux_shell": ("enum", "bash", LINUX_SHELLS),
        "timeout_s": ("int", 300, (1, 3600)),
    },
    "script": {
        "windows_interpreter": ("enum", "powershell", WIN_INTERPRETERS),
        "linux_interpreter": ("enum", "bash", LINUX_INTERPRETERS),
        "timeout_s": ("int", 300, (1, 3600)),
    },
    "power": {
        "reboot_delay_s": ("int", 5, (0, 3600)),
    },
    "files": {
        "windows_start_path": ("path", "C:\\Users", 1024),
        "linux_start_path": ("path", "/home", 1024),
        "upload_overwrite": ("bool", True, None),
    },
    "message": {
        "title": ("text", "Message from IT", 200),
        "buttons": ("enum", "ok", MESSAGE_BUTTONS),
        "timeout_s": ("int", 0, (0, 86400)),
    },
    "screenshot": {
        "monitor": ("int", 1, (0, 16)),
    },
    "netscan": {
        "resolve_names": ("bool", True, None),
    },
    "apps": {
        "execute_in_user_session": ("bool", True, None),
    },
    "rdp": {
        "include_current_user": ("bool", True, None),
    },
    "tray": {
        "allow_update": ("bool", False, None),
    },
}
WATCHER_KEY = "screenshot_watcher"


def builtin_settings() -> Dict[str, Dict[str, Any]]:
    """Every section and field at its built-in default (no global watcher)."""
    return {sec: {k: copy.deepcopy(f[1]) for k, f in fields.items()} for sec, fields in SPEC.items()}


def _field(section: str, key: str, value: Any) -> Any:
    kind, _default, lim = SPEC[section][key]
    name = f"{section}.{key}"
    if kind == "enum":
        if value not in lim:
            raise ParamError(f"{name} must be one of: {', '.join(lim)}")
        return value
    if kind == "int":
        if isinstance(value, float) and value.is_integer():
            value = int(value)
        if isinstance(value, bool) or not isinstance(value, int):
            raise ParamError(f"{name} must be a whole number")
        lo, hi = lim
        if not lo <= value <= hi:
            raise ParamError(f"{name} must be between {lo} and {hi}")
        return value
    if kind == "bool":
        if not isinstance(value, bool):
            raise ParamError(f"{name} must be true or false")
        return value
    # text / path
    if not isinstance(value, str) or not value.strip():
        raise ParamError(f"{name} must not be empty")
    value = value.strip()
    if len(value) > lim:
        raise ParamError(f"{name} is longer than {lim} characters")
    if chr(0) in value:
        raise ParamError(f"{name} contains a NUL character")
    return value


def _sections(raw: Any, what: str) -> Dict[str, Any]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ParamError(f"{what} must be an object")
    for sec, fields in raw.items():
        if sec in _CONFIG_KEYS:
            continue
        if sec not in SPEC:
            raise ParamError(f"Unknown settings section: {sec}")
        if fields is None:
            continue
        if not isinstance(fields, dict):
            raise ParamError(f"{sec} must be an object")
        for key in fields:
            if key not in SPEC[sec]:
                raise ParamError(f"Unknown setting: {sec}.{key}")
    return raw


def _watcher(raw: Any) -> Optional[Dict[str, Any]]:
    if raw is None:
        return None
    return validate_agent_config({WATCHER_KEY: raw})[WATCHER_KEY]


def _recorder(raw: Any) -> Optional[Dict[str, Any]]:
    """Validate a global history_recorder (§16); raises ParamError on a bad value."""
    if raw is None:
        return None
    try:
        return agent_history_pure.validate_recorder(raw)
    except agent_history_pure.HistoryConfigError as exc:
        raise ParamError(str(exc))


def validate_global(raw: Any) -> Dict[str, Any]:
    """The global settings an admin saves: every field (missing -> built-in), plus an optional watcher."""
    raw = _sections(raw, "settings")
    out = builtin_settings()
    for sec, fields in raw.items():
        if sec in _CONFIG_KEYS or not fields:
            continue
        for key, value in fields.items():
            if value is not None:
                out[sec][key] = _field(sec, key, value)
    w = _watcher(raw.get(WATCHER_KEY))
    if w is not None:
        out[WATCHER_KEY] = w
    r = _recorder(raw.get(RECORDER_KEY))
    if r is not None:
        out[RECORDER_KEY] = r
    return out


def validate_overrides(raw: Any) -> Dict[str, Any]:
    """A per-agent override: only the fields given (null = inherit); empty sections dropped. No watcher here
    (the per-agent watcher lives in agents.config, PUT /agents/{id}/config)."""
    raw = _sections(raw, "overrides")
    if raw.get(WATCHER_KEY) is not None:
        raise ParamError("The per-agent screenshot watcher is set through the agent's config")
    if raw.get(RECORDER_KEY) is not None:
        raise ParamError("The per-agent history recorder is set through the agent's config")
    out: Dict[str, Dict[str, Any]] = {}
    for sec, fields in raw.items():
        if sec in _CONFIG_KEYS or not fields:
            continue
        clean = {k: _field(sec, k, v) for k, v in fields.items() if v is not None}
        if clean:
            out[sec] = clean
    return out


def normalize_global(stored: Any) -> Dict[str, Any]:
    """Stored global settings, tolerant: a field that no longer validates falls back to its built-in default."""
    out = builtin_settings()
    if not isinstance(stored, dict):
        return out
    for sec, fields in SPEC.items():
        got = stored.get(sec)
        if not isinstance(got, dict):
            continue
        for key in fields:
            if got.get(key) is None:
                continue
            try:
                out[sec][key] = _field(sec, key, got[key])
            except ParamError:
                pass
    try:
        w = _watcher(stored.get(WATCHER_KEY))
    except ParamError:
        w = None
    if w is not None:
        out[WATCHER_KEY] = w
    r = agent_history_pure.normalize_recorder(stored.get(RECORDER_KEY))
    if r is not None:
        out[RECORDER_KEY] = r
    return out


def normalize_overrides(stored: Any) -> Dict[str, Any]:
    """Stored per-agent overrides, tolerant: invalid or unknown fields are dropped."""
    out: Dict[str, Dict[str, Any]] = {}
    if not isinstance(stored, dict):
        return out
    for sec, fields in SPEC.items():
        got = stored.get(sec)
        if not isinstance(got, dict):
            continue
        for key in fields:
            if got.get(key) is None:
                continue
            try:
                out.setdefault(sec, {})[key] = _field(sec, key, got[key])
            except ParamError:
                pass
    return out


def merge_settings(global_settings: Any, overrides: Any = None) -> Dict[str, Any]:
    """Effective settings for one agent: built-in <- global <- per-agent override."""
    out = normalize_global(global_settings)
    for sec, fields in normalize_overrides(overrides).items():
        out[sec].update(fields)
    return out


def _missing(params: Dict[str, Any], key: str) -> bool:
    return params.get(key) is None or (isinstance(params.get(key), str) and not params[key].strip())


def apply_action_defaults(action: str, params: Any, agent_os: Optional[str],
                          settings: Dict[str, Any]) -> Any:
    """Fill the parameters the caller left out from the effective settings. Explicit values win; anything
    that isn't a dict is returned unchanged (validate_action reports it)."""
    if not isinstance(params, dict):
        return params
    s = settings if isinstance(settings, dict) else builtin_settings()
    win = (agent_os or "") == "windows"
    p = dict(params)

    def fill(key: str, value: Any) -> None:
        if _missing(p, key):
            p[key] = value

    if action == "shell.run":
        fill("shell", s["shell"]["windows_shell" if win else "linux_shell"])
        fill("timeout_s", s["shell"]["timeout_s"])
    elif action == "script.run":
        fill("interpreter", s["script"]["windows_interpreter" if win else "linux_interpreter"])
        fill("timeout_s", s["script"]["timeout_s"])
    elif action == "power.reboot":
        fill("delay_s", s["power"]["reboot_delay_s"])
    elif action == "fs.write":
        fill("overwrite", s["files"]["upload_overwrite"])
    elif action == "message.show":
        fill("title", s["message"]["title"])
        if not p.get("buttons"):
            p["buttons"] = ["yes", "no"] if s["message"]["buttons"] == "yesno" else ["ok"]
        fill("timeout_s", s["message"]["timeout_s"])
    elif action == "screenshot":
        fill("monitor", s["screenshot"]["monitor"])
    elif action == "net.scan":
        fill("resolve_names", s["netscan"]["resolve_names"])
    elif action == "apps.execute":
        fill("in_user_session", s["apps"]["execute_in_user_session"])
    elif action == "rdp.enable":
        fill("include_current_user", s["rdp"]["include_current_user"])
    return p


def effective_agent_config(agent_config: Any, global_settings: Any) -> Dict[str, Any]:
    """The config pushed to an agent: its own config; the global screenshot watcher fills in when the agent has
    none of its own. `{}` when there is nothing to push."""
    out = dict(agent_config) if isinstance(agent_config, dict) else {}
    g = normalize_global(global_settings)
    for key in _CONFIG_KEYS:
        if out.get(key) is None:
            out.pop(key, None)
            inherited = g.get(key)
            if inherited is not None:
                out[key] = inherited
    return out


def watcher_source(agent_config: Any, global_settings: Any) -> str:
    """'agent' (its own config), 'global' (inherited), or 'none'."""
    if isinstance(agent_config, dict) and agent_config.get(WATCHER_KEY) is not None:
        return "agent"
    return "global" if normalize_global(global_settings).get(WATCHER_KEY) is not None else "none"


def recorder_source(agent_config: Any, global_settings: Any) -> str:
    """'agent' (its own config), 'global' (inherited), or 'none' — for the history recorder (§16)."""
    if isinstance(agent_config, dict) and agent_config.get(RECORDER_KEY) is not None:
        return "agent"
    return "global" if normalize_global(global_settings).get(RECORDER_KEY) is not None else "none"


def tray_policy(settings: Any) -> Dict[str, Any]:
    """The `tray` slice an agent gets pushed, from effective (merged) settings."""
    t = settings.get("tray") if isinstance(settings, dict) else None
    return {"allow_update": bool(isinstance(t, dict) and t.get("allow_update") is True)}


def pushed_config(agent_config: Any, global_settings: Any, overrides: Any = None) -> Dict[str, Any]:
    """Everything pushed to an agent in a `config` frame: its own config, the global watcher when it has none, and
    the effective tray policy (global <- per-agent override). Agents before 2.5.1 ignore `tray`."""
    out = effective_agent_config(agent_config, global_settings)
    out["tray"] = tray_policy(merge_settings(global_settings, overrides))
    return out
