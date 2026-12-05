"""Agent configuration: paths, load/save, server URL checks (contract §2.2, §7)."""

from __future__ import annotations

import ipaddress
import json
import logging
import os
import socket
import subprocess
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable, Iterable
from urllib.parse import urlsplit, urlunsplit

log = logging.getLogger(__name__)

IS_WINDOWS = sys.platform == "win32"
IS_MACOS = sys.platform == "darwin"

SYSTEM_SID = "S-1-5-18"
ADMINISTRATORS_SID = "S-1-5-32-544"


class ConfigError(Exception):
    pass


def data_dir() -> Path:
    """Machine-wide data directory (config, log, downloads)."""
    if IS_WINDOWS:
        return Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "LocalPVE-Agent"
    if IS_MACOS:
        return Path("/Library/Application Support/LocalPVE-Agent")
    return Path("/etc/lpve-agent")


def shared_dir() -> Path:
    """A directory both the SYSTEM service and a non-elevated session helper can read and write — used for the
    screenshot hand-off and the watcher's state/heartbeat files. ``C:\\Users\\Public`` is world-accessible, unlike
    the admin-only machine-wide data dir."""
    if IS_WINDOWS:
        base = Path(os.environ.get("PUBLIC", r"C:\Users\Public"))
        return base / "LocalPVE-Agent"
    return data_dir()


def default_config_path() -> Path:
    env = os.environ.get("LPVE_AGENT_CONFIG")
    if env:
        return Path(env)
    return data_dir() / "config.json"


def default_log_path() -> Path:
    if IS_WINDOWS:
        return data_dir() / "agent.log"
    if IS_MACOS:  # shows up in Console.app under Log Reports
        return Path("/Library/Logs/LocalPVE-Agent/agent.log")
    return Path("/var/log/lpve-agent.log")


def user_log_path() -> Path:
    """Fallback log path for a hand-started agent without rights on the machine-wide one."""
    if IS_WINDOWS:
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
        return base / "LocalPVE-Agent" / "agent.log"
    if IS_MACOS:
        return Path.home() / "Library" / "Logs" / "LocalPVE-Agent" / "agent.log"
    base = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local" / "state"))
    return base / "lpve-agent" / "agent.log"


@dataclass
class Config:
    server_url: str
    agent_id: str
    agent_secret: str
    verify_tls: bool = True
    # Allow plain http:// to a public address (contract §7, `--insecure`).
    insecure: bool = False

    def bearer(self) -> str:
        return f"Bearer {self.agent_id}.{self.agent_secret}"

    def redacted(self) -> dict[str, object]:
        data = asdict(self)
        data["agent_secret"] = "***" if self.agent_secret else ""
        return data


def normalize_server_url(url: str) -> str:
    """``http(s)://host[:port][/prefix]`` without a trailing slash, query or fragment."""
    if not isinstance(url, str) or not url.strip():
        raise ConfigError("server URL is empty")
    parts = urlsplit(url.strip())
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        raise ConfigError("server URL must start with http:// or https://")
    if not parts.hostname:
        raise ConfigError("server URL has no host")
    if parts.username or parts.password:
        raise ConfigError("server URL must not contain credentials")
    try:
        parts.port  # noqa: B018 - validates the port
    except ValueError as exc:
        raise ConfigError(f"bad port in server URL: {exc}") from None
    return urlunsplit((scheme, parts.netloc, parts.path.rstrip("/"), "", ""))


def ws_url(server_url: str, path: str = "/ws/agent") -> str:
    """``http`` -> ``ws``, ``https`` -> ``wss`` (contract §2.3)."""
    parts = urlsplit(normalize_server_url(server_url))
    scheme = "wss" if parts.scheme == "https" else "ws"
    return urlunsplit((scheme, parts.netloc, parts.path + path, "", ""))


def http_url(server_url: str, path: str) -> str:
    return normalize_server_url(server_url) + path


def is_private_address(addr: str) -> bool:
    try:
        ip = ipaddress.ip_address(addr.split("%", 1)[0])
    except ValueError:
        return False
    return ip.is_private or ip.is_loopback or ip.is_link_local


def resolve_host(host: str) -> list[str]:
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError:
        return []
    return sorted({str(info[4][0]) for info in infos})


def check_transport(
    server_url: str, insecure: bool, resolve: Callable[[str], Iterable[str]] = resolve_host
) -> None:
    """Refuse ``http://`` to a non-private address unless ``insecure`` (contract §7)."""
    parts = urlsplit(normalize_server_url(server_url))
    if parts.scheme == "https" or insecure:
        return
    host = parts.hostname or ""
    try:
        ipaddress.ip_address(host)
        addrs = [host]
    except ValueError:
        addrs = list(resolve(host))
    if not addrs:
        raise ConfigError(f"cannot resolve {host}; use https:// or --insecure")
    public = [a for a in addrs if not is_private_address(a)]
    if public:
        raise ConfigError(
            f"refusing plain http:// to a public address ({', '.join(public)}); use https:// or --insecure"
        )


def _expect(data: dict, key: str, typ: type) -> object:
    value = data.get(key)
    if not isinstance(value, typ) or (typ is str and not value):
        raise ConfigError(f"config: '{key}' is missing or not a {typ.__name__}")
    return value


def config_from_dict(data: object) -> Config:
    if not isinstance(data, dict):
        raise ConfigError("config must be a JSON object")
    cfg = Config(
        server_url=normalize_server_url(str(_expect(data, "server_url", str))),
        agent_id=str(_expect(data, "agent_id", str)),
        agent_secret=str(_expect(data, "agent_secret", str)),
        verify_tls=bool(data.get("verify_tls", True)),
        insecure=bool(data.get("insecure", False)),
    )
    if "." in cfg.agent_id:
        raise ConfigError("config: agent_id must not contain '.'")
    return cfg


def load_config(path: Path) -> Config:
    try:
        text = path.read_text(encoding="utf-8-sig")  # tolerate a BOM (Windows PowerShell 5.1 writes one)
    except FileNotFoundError:
        how = "lpve-agent.exe install" if getattr(sys, "frozen", False) else "python -m lpve_agent enroll"
        raise ConfigError(f"no config at {path}; run '{how}' first") from None
    except OSError as exc:
        raise ConfigError(f"cannot read {path}: {exc.strerror or exc}") from None
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise ConfigError(f"{path} is not valid JSON: {exc}") from None
    return config_from_dict(data)


def is_admin() -> bool:
    if IS_WINDOWS:
        try:
            import ctypes

            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:
            return False
    return os.geteuid() == 0


def restrict_permissions(path: Path, *, directory: bool = False) -> None:
    """SYSTEM + Administrators only (Windows) or 0600/0700 (Linux)."""
    if IS_WINDOWS:
        if not is_admin():
            log.warning("not elevated: leaving default ACL on %s", path)
            return
        grant = "(OI)(CI)F" if directory else "F"
        cmd = [
            "icacls",
            str(path),
            "/inheritance:r",
            "/grant:r",
            f"*{SYSTEM_SID}:{grant}",
            f"*{ADMINISTRATORS_SID}:{grant}",
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            log.warning("icacls failed on %s (rc=%s)", path, proc.returncode)
    else:
        os.chmod(path, 0o700 if directory else 0o600)


def save_config(path: Path, cfg: Config, *, restrict: bool = True) -> None:
    """Atomic write; the secret never touches a world-readable file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if restrict:
        restrict_permissions(path.parent, directory=True)
    tmp = path.with_name(path.name + ".tmp")
    data = json.dumps(asdict(cfg), indent=2)
    if not IS_WINDOWS:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(data)
    else:
        tmp.write_text(data, encoding="utf-8")
    os.replace(tmp, path)
    if restrict:
        restrict_permissions(path)
