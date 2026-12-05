"""How this agent process runs: service or foreground, and where it is installed."""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
from pathlib import Path

from .config import Config

IS_WINDOWS = sys.platform == "win32"
# True inside the PyInstaller build (lpve-agent.exe): no Python on the machine, the exe is the whole agent.
FROZEN = bool(getattr(sys, "frozen", False))
PACKAGING = "exe" if FROZEN else "source"
EXE_NAME = "lpve-agent.exe"
SERVICE_NAME = "LPVEAgent"
SERVICE_DISPLAY_NAME = "Local-PVE Agent"
SYSTEMD_UNIT = "lpve-agent.service"
LAUNCHD_LABEL = "com.localpve.agent"  # /Library/LaunchDaemons/com.localpve.agent.plist (macOS)


@dataclass
class InstallLayout:
    """``<root>/app/lpve_agent`` + ``<root>/venv`` as the installers create it."""

    root: Path
    app: Path
    venv_python: Path

    @classmethod
    def detect(cls, package_dir: Path | None = None) -> "InstallLayout | None":
        pkg = (package_dir or Path(__file__).resolve().parent).resolve()
        app = pkg.parent
        if app.name != "app":
            return None
        root = app.parent
        venv_python = root / "venv" / ("Scripts/python.exe" if IS_WINDOWS else "bin/python")
        if not venv_python.exists():
            return None
        return cls(root=root, app=app, venv_python=venv_python)


def exe_install_dir() -> Path:
    """Where ``lpve-agent.exe install`` puts the exe: ``%ProgramFiles%/LocalPVE-Agent``."""
    import os

    return Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "LocalPVE-Agent"


def running_exe() -> Path | None:
    """The exe this process runs from (frozen build only)."""
    return Path(sys.executable).resolve() if FROZEN else None


def exe_is_installed() -> bool:
    """The frozen exe runs from the install dir, i.e. the service the ``install`` command set up."""
    exe = running_exe()
    return exe is not None and exe.parent == exe_install_dir().resolve()


def self_command(*args: str) -> list[str]:
    """argv that re-runs this agent with a sub-command: the exe itself, or ``python -m lpve_agent``."""
    if FROZEN:
        return [sys.executable, *args]
    return [sys.executable, "-m", "lpve_agent", *args]


@dataclass
class Runtime:
    config: Config
    foreground: bool = False
    layout: InstallLayout | None = field(default=None)

    @property
    def service(self) -> bool:
        return not self.foreground

    @property
    def can_self_update(self) -> bool:
        if not self.service:
            return False
        return exe_is_installed() if FROZEN else self.layout is not None
