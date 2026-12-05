"""launchd LaunchDaemon install/uninstall/status on macOS (runs as root; agent 2.7.0)."""

from __future__ import annotations

import os
import plistlib
import re
import subprocess
import sys
from pathlib import Path

from .runtime import LAUNCHD_LABEL

PLIST_PATH = Path("/Library/LaunchDaemons") / f"{LAUNCHD_LABEL}.plist"
LAUNCHCTL = "/bin/launchctl"
# launchd's own stdout/stderr of the agent (start-up crashes before logging is set up); the agent log is agent.log.
STDIO_LOG = "/Library/Logs/LocalPVE-Agent/launchd.log"
SERVICE_PATH = "/usr/bin:/bin:/usr/sbin:/sbin:/usr/local/bin:/opt/homebrew/bin"


def render_plist(python: str) -> bytes:
    """The LaunchDaemon: root, started at boot, restarted whenever it exits (``agent.update`` relies on that)."""
    if not python or any(c in python for c in "\n\r\x00"):
        raise ValueError("bad python path")
    return plistlib.dumps({
        "Label": LAUNCHD_LABEL,
        "ProgramArguments": [python, "-m", "lpve_agent", "run"],
        "RunAtLoad": True,
        "KeepAlive": True,
        "ThrottleInterval": 10,
        "ExitTimeOut": 20,
        "ProcessType": "Standard",
        "EnvironmentVariables": {"PATH": SERVICE_PATH, "PYTHONUNBUFFERED": "1"},
        "StandardOutPath": STDIO_LOG,
        "StandardErrorPath": STDIO_LOG,
    }, sort_keys=False)


def parse_print_state(text: str) -> str | None:
    """``state = running`` from ``launchctl print system/<label>``."""
    m = re.search(r"^\s*state\s*=\s*(.+?)\s*$", text or "", re.MULTILINE)
    return m.group(1) if m else None


def _launchctl(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([LAUNCHCTL, *args], capture_output=True, text=True, check=False)


def _loaded() -> bool:
    return _launchctl("print", f"system/{LAUNCHD_LABEL}").returncode == 0


def install_service(start: bool = True, python: str | None = None) -> None:
    Path(STDIO_LOG).parent.mkdir(parents=True, exist_ok=True)
    if _loaded():
        _launchctl("bootout", f"system/{LAUNCHD_LABEL}")
    tmp = PLIST_PATH.with_name(PLIST_PATH.name + ".tmp")
    tmp.write_bytes(render_plist(python or sys.executable))
    os.chmod(tmp, 0o644)
    os.chown(tmp, 0, 0)  # launchd refuses a daemon plist that isn't root:wheel
    os.replace(tmp, PLIST_PATH)
    _launchctl("enable", f"system/{LAUNCHD_LABEL}")
    if start:
        res = _launchctl("bootstrap", "system", str(PLIST_PATH))
        if res.returncode != 0 and not _loaded():
            raise RuntimeError(f"launchctl bootstrap failed: {(res.stderr or res.stdout).strip()}")
    print(f"{LAUNCHD_LABEL} installed{' and started' if start else ' (starts at the next boot)'}.")


def uninstall_service() -> None:
    _launchctl("bootout", f"system/{LAUNCHD_LABEL}")
    if PLIST_PATH.exists():
        PLIST_PATH.unlink()
    print(f"{LAUNCHD_LABEL} removed.")


def service_state() -> str:
    try:
        res = _launchctl("print", f"system/{LAUNCHD_LABEL}")
    except FileNotFoundError:
        return "unknown (no launchctl)"
    if res.returncode != 0:
        return "not loaded" if PLIST_PATH.exists() else "not installed"
    return parse_print_state(res.stdout) or "loaded"
