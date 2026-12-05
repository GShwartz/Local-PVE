"""systemd unit install/uninstall/status (runs as root)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from .runtime import SYSTEMD_UNIT

UNIT_PATH = Path("/etc/systemd/system") / SYSTEMD_UNIT

UNIT_TEMPLATE = """[Unit]
Description=Local-PVE Agent
Documentation=https://github.com/GShwartz/Local-PVE
Wants=network-online.target
After=network-online.target

[Service]
Type=simple
User=root
ExecStart={python} -m lpve_agent run
Restart=always
RestartSec=5
# The agent re-execs nothing itself: agent.update swaps its files and asks systemd to restart it.
KillMode=mixed
TimeoutStopSec=20

[Install]
WantedBy=multi-user.target
"""


def render_unit(python: str) -> str:
    if any(c in python for c in "\n\r") or " " in python:
        raise ValueError("python path must not contain spaces or newlines")
    return UNIT_TEMPLATE.format(python=python)


def _systemctl(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["systemctl", *args], capture_output=True, text=True, check=False)


def install_service(start: bool = True, python: str | None = None) -> None:
    UNIT_PATH.write_text(render_unit(python or sys.executable), encoding="utf-8")
    UNIT_PATH.chmod(0o644)
    _systemctl("daemon-reload")
    res = _systemctl("enable", SYSTEMD_UNIT)
    if res.returncode != 0:
        raise RuntimeError(f"systemctl enable failed: {res.stderr.strip()}")
    if start:
        _systemctl("restart", SYSTEMD_UNIT)
    print(f"{SYSTEMD_UNIT} installed{' and started' if start else ''}.")


def uninstall_service() -> None:
    _systemctl("disable", "--now", SYSTEMD_UNIT)
    if UNIT_PATH.exists():
        UNIT_PATH.unlink()
    _systemctl("daemon-reload")
    print(f"{SYSTEMD_UNIT} removed.")


def service_state() -> str:
    try:
        res = _systemctl("is-active", SYSTEMD_UNIT)
    except FileNotFoundError:
        return "unknown (no systemctl)"
    state = (res.stdout or "").strip() or "unknown"
    if state in ("inactive", "unknown") and not UNIT_PATH.exists():
        return "not installed"
    return state
