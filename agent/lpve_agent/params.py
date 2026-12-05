"""Parameter validation per action (contract §3.3). Pure functions: they return the cleaned params
or raise ``ActionError("bad_params", …)``. Unknown fields are ignored (§3.2)."""

from __future__ import annotations

import re
from typing import Any, Callable

from . import rdp_pure
from .protocol import ActionError

Validator = Callable[[dict[str, Any]], dict[str, Any]]

SHELL_TIMEOUT_DEFAULT = 300
SHELL_TIMEOUT_MAX = 3600
# PowerShell gets the command as -EncodedCommand (UTF-16LE, base64 = x2.67);
# Windows command lines are capped at 32767 chars.
SHELL_COMMAND_MAX = 8000
REBOOT_DELAY_DEFAULT = 5
REBOOT_DELAY_MAX = 3600

WINDOWS_SHELLS = ("powershell", "cmd")
LINUX_SHELLS = ("bash", "sh")
MACOS_SHELLS = ("zsh", "bash", "sh")  # zsh is the macOS default; /bin/bash is 3.2

_SHA256 = re.compile(r"^[0-9a-fA-F]{64}$")
_VERSION = re.compile(r"^\d+(\.\d+){0,3}$")
_KB = re.compile(r"^(KB)?(\d{4,8})$", re.IGNORECASE)
_GUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")


def _bad(message: str) -> ActionError:
    return ActionError("bad_params", message)


def _int(params: dict[str, Any], key: str, default: int, lo: int, hi: int) -> int:
    value = params.get(key, default)
    if value is None:
        value = default
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise _bad(f"'{key}' must be an integer")
    if isinstance(value, float):
        if not value.is_integer():
            raise _bad(f"'{key}' must be an integer")
        value = int(value)
    if not lo <= value <= hi:
        raise _bad(f"'{key}' must be between {lo} and {hi}")
    return value


def _bool(params: dict[str, Any], key: str, default: bool) -> bool:
    value = params.get(key, default)
    if value is None:
        return default
    if not isinstance(value, bool):
        raise _bad(f"'{key}' must be true or false")
    return value


def _str(params: dict[str, Any], key: str, max_len: int, *, required: bool = True) -> str | None:
    value = params.get(key)
    if value is None and not required:
        return None
    if not isinstance(value, str) or not value.strip():
        raise _bad(f"'{key}' must be a non-empty string")
    if len(value) > max_len:
        raise _bad(f"'{key}' is too long (max {max_len} chars)")
    return value


def no_params(params: dict[str, Any]) -> dict[str, Any]:
    return {}


def processes_kill(params: dict[str, Any]) -> dict[str, Any]:
    has_pid = params.get("pid") is not None
    has_name = params.get("name") is not None
    if has_pid == has_name:
        raise _bad("give exactly one of 'pid' or 'name'")
    if has_pid:
        return {"pid": _int(params, "pid", 0, 0, 2**32 - 1)}
    name = _str(params, "name", 260)
    assert name is not None
    if "/" in name or "\\" in name:
        raise _bad("'name' is a process name, not a path")
    return {"name": name.strip()}


def power_reboot(params: dict[str, Any]) -> dict[str, Any]:
    return {"delay_s": _int(params, "delay_s", REBOOT_DELAY_DEFAULT, 0, REBOOT_DELAY_MAX)}


def make_shell_run(windows: bool, macos: bool = False) -> Validator:
    shells = WINDOWS_SHELLS if windows else MACOS_SHELLS if macos else LINUX_SHELLS

    def shell_run(params: dict[str, Any]) -> dict[str, Any]:
        shell = params.get("shell") or shells[0]
        if shell not in shells:
            raise _bad(f"'shell' must be one of: {', '.join(shells)}")
        command = _str(params, "command", SHELL_COMMAND_MAX)
        if command is not None and "\x00" in command:
            raise _bad("'command' contains a NUL character")
        timeout = _int(params, "timeout_s", SHELL_TIMEOUT_DEFAULT, 1, SHELL_TIMEOUT_MAX)
        return {"shell": shell, "command": command, "timeout_s": timeout}

    return shell_run


def screenshot(params: dict[str, Any]) -> dict[str, Any]:
    fmt = params.get("format") or "png"
    if fmt != "png":
        raise _bad("'format' must be 'png'")
    # Extension: which monitor (1 = primary, the default; 0 = all monitors as one image).
    return {"format": "png", "monitor": _int(params, "monitor", 1, 0, 16)}


def parse_version(version: str) -> tuple[int, ...]:
    if not isinstance(version, str) or not _VERSION.match(version.strip()):
        raise _bad(f"bad version '{version}'")
    parts = tuple(int(p) for p in version.strip().split("."))
    return parts + (0,) * (4 - len(parts))


def agent_update(params: dict[str, Any]) -> dict[str, Any]:
    url = _str(params, "url", 2048)
    sha = params.get("sha256")
    if not isinstance(sha, str) or not _SHA256.match(sha):
        raise _bad("'sha256' must be 64 hex characters")
    version = _str(params, "version", 32)
    assert version is not None
    parse_version(version)
    return {"url": url, "sha256": sha.lower(), "version": version.strip()}


def normalize_kb(value: str) -> str:
    """``"5030219"``/``"kb5030219"`` -> ``"KB5030219"``; update GUIDs stay as they are (lower-case)."""
    value = value.strip()
    match = _KB.match(value)
    if match:
        return "KB" + match.group(2)
    if _GUID.match(value):
        return value.lower()
    raise _bad(f"'{value}' is not a KB number or update id")


def winupdate_run(params: dict[str, Any]) -> dict[str, Any]:
    ids = params.get("kb_ids") or []
    if not isinstance(ids, list) or len(ids) > 200:
        raise _bad("'kb_ids' must be a list (max 200)")
    cleaned: list[str] = []
    for item in ids:
        if not isinstance(item, str):
            raise _bad("'kb_ids' must contain strings")
        kb = normalize_kb(item)
        if kb not in cleaned:
            cleaned.append(kb)
    return {"kb_ids": cleaned}


def rdp_enable(params: dict[str, Any]) -> dict[str, Any]:
    # firewall=False: "local only" (D2): RDP listens, but the "Remote Desktop" firewall group stays as it is.
    return {
        "include_current_user": _bool(params, "include_current_user", True),
        "firewall": _bool(params, "firewall", True),
    }


def rdp_tunnel(params: dict[str, Any]) -> dict[str, Any]:
    """``{session_id, token}`` in the formats of the remote desktop design §16.1; nothing else is kept (the
    agent builds the tunnel URL from its own server URL: there is no host, port or URL parameter)."""
    session_id = params.get("session_id")
    token = params.get("token")
    if not rdp_pure.valid_session_id(session_id):
        raise _bad("'session_id' must be 16-64 base64url characters")
    if not rdp_pure.valid_token(token):
        raise _bad("'token' must be 32-128 base64url characters")
    return {"session_id": session_id, "token": token}


def startup_set(params: dict[str, Any]) -> dict[str, Any]:
    item_id = _str(params, "id", 2048)
    if "enabled" not in params:
        raise _bad("'enabled' is required")
    return {"id": item_id, "enabled": _bool(params, "enabled", True)}


def anydesk_launch(params: dict[str, Any]) -> dict[str, Any]:
    return {"install": _bool(params, "install", False)}


# ── Phase 1: file transfer, script run, popup message (cross-platform except message.show) ──

INTERPRETERS = ("powershell", "cmd", "bash", "sh", "python", "zsh")
PATH_MAX = 4096
MESSAGE_TITLE_MAX = 200
MESSAGE_BODY_MAX = 4000
MESSAGE_TIMEOUT_MAX = 86400
_URL = re.compile(r"^(/|https?://)")


def _path(params: dict[str, Any], key: str = "path") -> str:
    value = _str(params, key, PATH_MAX)
    assert value is not None
    if "\x00" in value:
        raise _bad(f"'{key}' contains a NUL character")
    return value


def _transfer_src(params: dict[str, Any]) -> tuple[str, str]:
    url = _str(params, "url", 2048)
    assert url is not None
    if not _URL.match(url):
        raise _bad("'url' must be http(s):// or a path on the server")
    sha = _str(params, "sha256", 64)
    assert sha is not None
    if not _SHA256.match(sha):
        raise _bad("'sha256' must be 64 hex characters")
    return url, sha.lower()


def fs_list(params: dict[str, Any]) -> dict[str, Any]:
    return {"path": _path(params)}


def fs_read(params: dict[str, Any]) -> dict[str, Any]:
    cap = 200 * 1024 * 1024
    return {"path": _path(params), "max_bytes": _int(params, "max_bytes", cap, 1, cap)}


def fs_write(params: dict[str, Any]) -> dict[str, Any]:
    url, sha = _transfer_src(params)
    return {"path": _path(params), "url": url, "sha256": sha, "overwrite": _bool(params, "overwrite", False)}


def script_run(params: dict[str, Any]) -> dict[str, Any]:
    interp = params.get("interpreter")
    if interp not in INTERPRETERS:
        raise _bad(f"'interpreter' must be one of: {', '.join(INTERPRETERS)}")
    url, sha = _transfer_src(params)
    args = params.get("args") or []
    if not isinstance(args, list) or len(args) > 64:
        raise _bad("'args' must be a list of up to 64 strings")
    if not all(isinstance(a, str) and len(a) <= 2048 for a in args):
        raise _bad("each argument must be a string (max 2048 chars)")
    if any("\x00" in a for a in args):
        raise _bad("an argument contains a NUL character")
    timeout = _int(params, "timeout_s", SHELL_TIMEOUT_DEFAULT, 1, SHELL_TIMEOUT_MAX)
    return {"interpreter": interp, "url": url, "sha256": sha, "args": args, "timeout_s": timeout}


def message_show(params: dict[str, Any]) -> dict[str, Any]:
    title = _str(params, "title", MESSAGE_TITLE_MAX)
    body = _str(params, "body", MESSAGE_BODY_MAX)
    buttons = params.get("buttons") or ["ok"]
    if buttons not in (["ok"], ["yes", "no"]):
        raise _bad("'buttons' must be [\"ok\"] or [\"yes\",\"no\"]")
    return {"title": title, "body": body, "buttons": buttons,
            "timeout_s": _int(params, "timeout_s", 0, 0, MESSAGE_TIMEOUT_MAX)}


# ── Phase 2 (Windows): firewall, registry, privacy, apps ──

FW_PROFILES = ("Domain", "Private", "Public", "All")
FW_ACTIONS = ("Allow", "Block")
REG_HIVES = ("HKLM", "HKCU", "HKCR", "HKU", "HKCC")
REG_TYPES = ("string", "expand", "dword", "qword", "multi", "binary")
PRIVACY_KEYS = ("telemetry", "advertising_id", "location", "activity_history", "app_diagnostics")


def firewall_set(params: dict[str, Any]) -> dict[str, Any]:
    profile = params.get("profile")
    if profile not in FW_PROFILES:
        raise _bad(f"'profile' must be one of: {', '.join(FW_PROFILES)}")
    out: dict[str, Any] = {"profile": profile}
    if "enabled" in params and params["enabled"] is not None:
        out["enabled"] = _bool(params, "enabled", True)
    for key in ("inbound", "outbound"):
        v = params.get(key)
        if v is not None:
            if v not in FW_ACTIONS:
                raise _bad(f"'{key}' must be Allow or Block")
            out[key] = v
    if len(out) == 1:
        raise _bad("give at least one of enabled, inbound, outbound")
    return out


def _reg_common(params: dict[str, Any]) -> tuple[str, str]:
    hive = (params.get("hive") or "").strip().upper()
    if hive not in REG_HIVES:
        raise _bad(f"'hive' must be one of: {', '.join(REG_HIVES)}")
    path = _str(params, "path", 512)
    assert path is not None
    if "\x00" in path:
        raise _bad("'path' contains a NUL character")
    return hive, path.lstrip("\\")


def registry_get(params: dict[str, Any]) -> dict[str, Any]:
    hive, path = _reg_common(params)
    name = _str(params, "name", 255, required=False)
    return {"hive": hive, "path": path, "name": name}


def registry_set(params: dict[str, Any]) -> dict[str, Any]:
    hive, path = _reg_common(params)
    name = _str(params, "name", 255, required=False) or ""  # "" is the default value
    vtype = params.get("type")
    if vtype not in REG_TYPES:
        raise _bad(f"'type' must be one of: {', '.join(REG_TYPES)}")
    if "value" not in params:
        raise _bad("'value' is required")
    value = params["value"]
    if not isinstance(value, (str, int, list)) or isinstance(value, bool):
        raise _bad("'value' must be a string, integer or list")
    return {"hive": hive, "path": path, "name": name, "type": vtype, "value": value}


def registry_delete(params: dict[str, Any]) -> dict[str, Any]:
    hive, path = _reg_common(params)
    name = _str(params, "name", 255, required=False)
    return {"hive": hive, "path": path, "name": name}


def privacy_set(params: dict[str, Any]) -> dict[str, Any]:
    setting = params.get("setting")
    if setting not in PRIVACY_KEYS:
        raise _bad(f"'setting' must be one of: {', '.join(PRIVACY_KEYS)}")
    return {"setting": setting, "enabled": _bool(params, "enabled", True)}


def apps_install(params: dict[str, Any]) -> dict[str, Any]:
    wid = _str(params, "id", 256)
    assert wid is not None
    return {"id": wid.strip()}


def apps_uninstall(params: dict[str, Any]) -> dict[str, Any]:
    return apps_install(params)


def apps_execute(params: dict[str, Any]) -> dict[str, Any]:
    path = _path(params)
    args = params.get("args") or []
    if not isinstance(args, list) or len(args) > 64 or not all(isinstance(a, str) and len(a) <= 2048 for a in args):
        raise _bad("'args' must be a list of up to 64 strings")
    out: dict[str, Any] = {"path": path, "args": args, "in_user_session": _bool(params, "in_user_session", True)}
    cwd = _str(params, "cwd", 4096, required=False)
    if cwd:
        out["cwd"] = cwd
    return out


def net_scan(params: dict[str, Any]) -> dict[str, Any]:
    return {"resolve_names": _bool(params, "resolve_names", False)}


# ── macOS (agent 2.7.0) ──

MACOS_FW_PROFILES = ("Application", "All")  # one application firewall; "All" for callers that send the Windows name
SOFTWAREUPDATE_LABELS_MAX = 100
_SU_LABEL = re.compile(r"^[^\x00-\x1f\x7f-][^\x00-\x1f\x7f]{0,199}$")


def firewall_set_macos(params: dict[str, Any]) -> dict[str, Any]:
    """The application firewall: ``enabled``, ``inbound`` (Block = block all incoming connections) and ``stealth``.
    It never filters outbound traffic, so ``outbound`` can only be Allow."""
    profile = params.get("profile") or "Application"
    if profile not in MACOS_FW_PROFILES:
        raise _bad("macOS has one application firewall: 'profile' must be Application (or All)")
    out: dict[str, Any] = {"profile": "Application"}
    if params.get("enabled") is not None:
        out["enabled"] = _bool(params, "enabled", True)
    inbound = params.get("inbound")
    if inbound is not None:
        if inbound not in FW_ACTIONS:
            raise _bad("'inbound' must be Allow or Block")
        out["inbound"] = inbound
    outbound = params.get("outbound")
    if outbound is not None and outbound != "Allow":
        raise _bad("the macOS application firewall doesn't filter outbound traffic")
    if params.get("stealth") is not None:
        out["stealth"] = _bool(params, "stealth", False)
    if len(out) == 1:
        raise _bad("give at least one of enabled, inbound, stealth")
    return out


def softwareupdate_install(params: dict[str, Any]) -> dict[str, Any]:
    """``labels`` from softwareupdate.list (none = every recommended update, or every update with ``all``)."""
    labels = params.get("labels") or []
    if not isinstance(labels, list) or len(labels) > SOFTWAREUPDATE_LABELS_MAX:
        raise _bad(f"'labels' must be a list (max {SOFTWAREUPDATE_LABELS_MAX})")
    cleaned: list[str] = []
    for label in labels:
        if not isinstance(label, str) or not _SU_LABEL.match(label):
            raise _bad("each label must be 1-200 printable characters and not start with '-'")
        if label not in cleaned:
            cleaned.append(label)
    return {"labels": cleaned, "all": _bool(params, "all", False), "restart": _bool(params, "restart", False)}
