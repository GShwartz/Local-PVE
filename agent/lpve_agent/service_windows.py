"""pywin32 Windows service wrapper (runs as LocalSystem, contract §2.4).

The service host is pywin32's ``pythonservice.exe`` in the venv root; it imports
``lpve_agent.service_windows.AgentService``. The installer puts a ``.pth`` file into the venv so the package
(``<install>\\app\\lpve_agent``) is importable from anywhere. Imports here are absolute for that reason.
"""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import servicemanager
import win32service
import win32serviceutil

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lpve_agent import __version__  # noqa: E402
from lpve_agent.config import ConfigError, default_config_path, load_config  # noqa: E402
from lpve_agent.logsetup import setup_logging  # noqa: E402
from lpve_agent.runtime import SERVICE_DISPLAY_NAME, SERVICE_NAME  # noqa: E402

log = logging.getLogger(__name__)

SERVICE_DESCRIPTION = "Connects this machine to the Local-PVE management server and runs its admin actions."
PYTHON_CLASS = "lpve_agent.service_windows.AgentService"


class AgentService(win32serviceutil.ServiceFramework):
    _svc_name_ = SERVICE_NAME
    _svc_display_name_ = SERVICE_DISPLAY_NAME
    _svc_description_ = SERVICE_DESCRIPTION

    def __init__(self, args: list[str]) -> None:
        super().__init__(args)
        self._loop: asyncio.AbstractEventLoop | None = None
        self._stop: asyncio.Event | None = None

    def SvcStop(self) -> None:  # noqa: N802 (pywin32 API)
        self.ReportServiceStatus(win32service.SERVICE_STOP_PENDING)
        loop, stop = self._loop, self._stop
        if loop is not None and stop is not None:
            loop.call_soon_threadsafe(stop.set)

    def SvcDoRun(self) -> None:  # noqa: N802
        setup_logging()
        servicemanager.LogInfoMsg(f"{SERVICE_DISPLAY_NAME} {__version__} starting")
        try:
            cfg = load_config(default_config_path())
        except ConfigError as exc:
            log.error("%s", exc)
            servicemanager.LogErrorMsg(f"{SERVICE_DISPLAY_NAME}: {exc}")
            return
        try:
            asyncio.run(self._main(cfg))
        except Exception:
            log.exception("agent crashed")
            raise
        servicemanager.LogInfoMsg(f"{SERVICE_DISPLAY_NAME} stopped")

    async def _main(self, cfg) -> None:
        from lpve_agent.agent import run_agent

        self._loop = asyncio.get_running_loop()
        self._stop = asyncio.Event()
        await run_agent(cfg, foreground=False, stop=self._stop)


def _copy_runtime_dlls() -> None:
    """pythonservice.exe sits in the venv root; make sure the Python and pywin32 DLLs sit next to it."""
    venv_root = Path(sys.prefix)
    base = Path(sys.base_prefix)
    names = [f"python{sys.version_info.major}{sys.version_info.minor}.dll", "python3.dll"]
    for name in names:
        src, dst = base / name, venv_root / name
        if src.is_file() and not dst.exists():
            shutil.copy2(src, dst)
    pywin32_sys32 = venv_root / "Lib" / "site-packages" / "pywin32_system32"
    if pywin32_sys32.is_dir():
        for dll in pywin32_sys32.glob("*.dll"):
            dst = venv_root / dll.name
            if not dst.exists():
                shutil.copy2(dll, dst)


def install_service(start: bool = True) -> None:
    _copy_runtime_dlls()
    try:
        win32serviceutil.InstallService(
            PYTHON_CLASS,
            SERVICE_NAME,
            SERVICE_DISPLAY_NAME,
            startType=win32service.SERVICE_AUTO_START,
            description=SERVICE_DESCRIPTION,
        )
        print(f"Service {SERVICE_NAME} installed.")
    except win32service.error as exc:
        if exc.winerror != 1073:  # ERROR_SERVICE_EXISTS
            raise
        win32serviceutil.ChangeServiceConfig(
            PYTHON_CLASS,
            SERVICE_NAME,
            displayName=SERVICE_DISPLAY_NAME,
            startType=win32service.SERVICE_AUTO_START,
            description=SERVICE_DESCRIPTION,
        )
        print(f"Service {SERVICE_NAME} updated.")
    _set_failure_actions()
    if start:
        _start_or_restart()


def _set_failure_actions() -> None:
    # Restart on crash (5 s, 5 s, then 60 s; counter resets after a day).
    subprocess.run(
        ["sc.exe", "failure", SERVICE_NAME, "reset=", "86400", "actions=", "restart/5000/restart/5000/restart/60000"],
        check=False,
        capture_output=True,
    )


def _start_or_restart() -> None:
    try:
        win32serviceutil.StartService(SERVICE_NAME)
        print(f"Service {SERVICE_NAME} started.")
    except win32service.error as exc:
        if exc.winerror != 1056:  # already running
            raise
        win32serviceutil.RestartService(SERVICE_NAME)
        print(f"Service {SERVICE_NAME} restarted.")


# --- The exe build: the service runs ``"<install dir>\lpve-agent.exe" service`` ------------------------------


def run_dispatcher() -> None:
    """Entry point when the Service Control Manager starts ``lpve-agent.exe service``."""
    servicemanager.Initialize()
    servicemanager.PrepareToHostSingle(AgentService)
    servicemanager.StartServiceCtrlDispatcher()


def install_exe_service(exe: Path, start: bool = True) -> None:
    """Register (or re-point) the service at ``exe``, LocalSystem, automatic start."""
    bin_path = f'"{exe}" service'
    scm = win32service.OpenSCManager(None, None, win32service.SC_MANAGER_ALL_ACCESS)
    try:
        try:
            svc = win32service.CreateService(
                scm, SERVICE_NAME, SERVICE_DISPLAY_NAME, win32service.SERVICE_ALL_ACCESS,
                win32service.SERVICE_WIN32_OWN_PROCESS, win32service.SERVICE_AUTO_START,
                win32service.SERVICE_ERROR_NORMAL, bin_path, None, 0, None, None, None,
            )
            print(f"Service {SERVICE_NAME} installed.")
        except win32service.error as exc:
            if exc.winerror != 1073:  # ERROR_SERVICE_EXISTS
                raise
            svc = win32service.OpenService(scm, SERVICE_NAME, win32service.SERVICE_ALL_ACCESS)
            win32service.ChangeServiceConfig(
                svc, win32service.SERVICE_WIN32_OWN_PROCESS, win32service.SERVICE_AUTO_START,
                win32service.SERVICE_ERROR_NORMAL, bin_path, None, 0, None, None, None, SERVICE_DISPLAY_NAME,
            )
            print(f"Service {SERVICE_NAME} updated.")
        try:
            win32service.ChangeServiceConfig2(svc, win32service.SERVICE_CONFIG_DESCRIPTION, SERVICE_DESCRIPTION)
        except win32service.error:
            pass
        win32service.CloseServiceHandle(svc)
    finally:
        win32service.CloseServiceHandle(scm)
    _set_failure_actions()
    if start:
        _start_or_restart()


def stop_service(wait_s: int = 30) -> bool:
    """Stop the service if it runs; True if it exists."""
    try:
        win32serviceutil.StopService(SERVICE_NAME)
    except win32service.error as exc:
        if exc.winerror == 1060:  # doesn't exist
            return False
        if exc.winerror != 1062:  # not started
            raise
    for _ in range(wait_s):
        try:
            if win32serviceutil.QueryServiceStatus(SERVICE_NAME)[1] == win32service.SERVICE_STOPPED:
                break
        except win32service.error:
            break
        time.sleep(1)
    return True


def uninstall_service() -> None:
    try:
        win32serviceutil.StopService(SERVICE_NAME)
    except win32service.error as exc:
        if exc.winerror not in (1062, 1060):  # not started / doesn't exist
            raise
    for _ in range(30):
        try:
            state = win32serviceutil.QueryServiceStatus(SERVICE_NAME)[1]
        except win32service.error:
            break
        if state == win32service.SERVICE_STOPPED:
            break
        time.sleep(1)
    try:
        win32serviceutil.RemoveService(SERVICE_NAME)
        print(f"Service {SERVICE_NAME} removed.")
    except win32service.error as exc:
        if exc.winerror != 1060:
            raise
        print(f"Service {SERVICE_NAME} is not installed.")


STATE_NAMES = {
    win32service.SERVICE_STOPPED: "stopped",
    win32service.SERVICE_START_PENDING: "starting",
    win32service.SERVICE_STOP_PENDING: "stopping",
    win32service.SERVICE_RUNNING: "running",
    win32service.SERVICE_CONTINUE_PENDING: "continuing",
    win32service.SERVICE_PAUSE_PENDING: "pausing",
    win32service.SERVICE_PAUSED: "paused",
}


def service_state() -> str:
    try:
        state = win32serviceutil.QueryServiceStatus(SERVICE_NAME)[1]
    except win32service.error as exc:
        return "not installed" if exc.winerror == 1060 else f"unknown ({exc.strerror})"
    return STATE_NAMES.get(state, str(state))


if __name__ == "__main__":
    if len(sys.argv) == 1:
        servicemanager.Initialize()
        servicemanager.PrepareToHostSingle(AgentService)
        servicemanager.StartServiceCtrlDispatcher()
    else:
        win32serviceutil.HandleCommandLine(AgentService)
    os._exit(0)
