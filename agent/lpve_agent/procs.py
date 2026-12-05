"""Processes: listing, guarded kill, and streamed shell commands."""

from __future__ import annotations

import asyncio
import base64
import codecs
import logging
import os
import signal
import subprocess
import sys
import threading
import time
from typing import Any, BinaryIO, Iterable

import psutil

from .dispatcher import JobContext
from .protocol import ActionError

log = logging.getLogger(__name__)

IS_WINDOWS = sys.platform == "win32"
IS_MACOS = sys.platform == "darwin"
CMDLINE_MAX = 300

# pid 0 (idle), 1 (init / systemd), 4 (Windows "System") are never killed (contract §3.3).
PROTECTED_PIDS = frozenset({0, 1, 4})
# Killing these takes the machine down (blue screen on Windows): refused by name or pid.
CRITICAL_WINDOWS = frozenset(
    {"system", "smss.exe", "csrss.exe", "wininit.exe", "winlogon.exe", "services.exe", "lsass.exe", "lsaiso.exe"}
)
CRITICAL_LINUX = frozenset({"systemd", "init", "kthreadd"})
# Lower-case (compared lower-cased): killing these logs everyone out or hangs the Mac.
CRITICAL_MACOS = frozenset(
    {"launchd", "kernel_task", "windowserver", "loginwindow", "opendirectoryd", "configd", "securityd", "logd"}
)


def _critical_names() -> frozenset[str]:
    if IS_WINDOWS:
        return CRITICAL_WINDOWS
    return CRITICAL_MACOS if IS_MACOS else CRITICAL_LINUX


def protected_pids(own_pid: int | None = None, parent_pid: int | None = None) -> frozenset[int]:
    own = os.getpid() if own_pid is None else own_pid
    parent = os.getppid() if parent_pid is None else parent_pid
    return PROTECTED_PIDS | {own, parent}


def is_critical_name(name: str | None) -> bool:
    return bool(name) and name.lower() in _critical_names()


def name_matches(proc_name: str | None, wanted: str) -> bool:
    """Case-insensitive on Windows, where ``notepad`` also matches ``notepad.exe``."""
    if not proc_name:
        return False
    if IS_WINDOWS:
        a, b = proc_name.lower(), wanted.lower()
        return a == b or a == b + ".exe"
    return proc_name == wanted


def check_kill_target(pid: int, name: str | None, guarded: Iterable[int]) -> None:
    if pid in set(guarded):
        raise ActionError("bad_params", f"refusing to kill pid {pid} (system, agent or its parent)")
    if is_critical_name(name):
        raise ActionError("bad_params", f"refusing to kill critical system process {name}")


def kill_targets(params: dict[str, Any], guarded: frozenset[int] | None = None) -> list[psutil.Process]:
    """Resolve the processes to kill; raises ``bad_params``/``failed`` per contract §3.3."""
    guarded = protected_pids() if guarded is None else guarded
    if "pid" in params:
        pid = params["pid"]
        if pid in guarded:
            check_kill_target(pid, None, guarded)
        try:
            proc = psutil.Process(pid)
            name = proc.name()
        except psutil.NoSuchProcess:
            raise ActionError("failed", f"no process with pid {pid}") from None
        except psutil.AccessDenied:
            name = None
            proc = psutil.Process(pid)
        check_kill_target(pid, name, guarded)
        return [proc]

    wanted = params["name"]
    if is_critical_name(wanted) or (IS_WINDOWS and is_critical_name(wanted + ".exe")):
        raise ActionError("bad_params", f"refusing to kill critical system process {wanted}")
    matches = []
    skipped = 0
    for proc in psutil.process_iter(["pid", "name"]):
        if not name_matches(proc.info.get("name"), wanted):
            continue
        if proc.info["pid"] in guarded:
            skipped += 1
            continue
        matches.append(proc)
    if not matches:
        if skipped:
            raise ActionError("bad_params", f"'{wanted}' matches only the agent itself or protected processes")
        raise ActionError("failed", f"no process named {wanted}")
    return matches


def kill_processes(procs: list[psutil.Process], timeout: float = 5.0) -> list[int]:
    killed: list[int] = []
    errors: list[str] = []
    for proc in procs:
        try:
            proc.kill()
            killed.append(proc.pid)
        except psutil.NoSuchProcess:
            killed.append(proc.pid)
        except psutil.AccessDenied:
            errors.append(f"access denied for pid {proc.pid}")
    psutil.wait_procs([p for p in procs if p.pid in killed], timeout=timeout)
    if not killed and errors:
        raise ActionError("failed", "; ".join(errors))
    return killed


def list_processes(sample_s: float = 0.5) -> list[dict[str, Any]]:
    procs = []
    for proc in psutil.process_iter():
        try:
            proc.cpu_percent(None)
            procs.append(proc)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    time.sleep(sample_s)
    ncpu = psutil.cpu_count() or 1
    out: list[dict[str, Any]] = []
    attrs = ["pid", "name", "username", "memory_info", "status", "cmdline"]
    for proc in procs:
        try:
            with proc.oneshot():
                info = proc.as_dict(attrs, ad_value=None)
                cpu = proc.cpu_percent(None)
        except psutil.NoSuchProcess:
            continue
        except psutil.AccessDenied:
            cpu = None
            info = {"pid": proc.pid, "name": None, "username": None, "memory_info": None, "status": None, "cmdline": None}
        cmd = " ".join(info.get("cmdline") or [])
        mem = info.get("memory_info")
        out.append(
            {
                "pid": info["pid"],
                "name": info.get("name"),
                "user": info.get("username"),
                # Share of the whole machine, like Task Manager (psutil counts per core).
                "cpu_percent": round(cpu / ncpu, 1) if cpu is not None else None,
                "memory_rss": getattr(mem, "rss", None),
                "status": info.get("status"),
                "cmdline": cmd[:CMDLINE_MAX],
            }
        )
    out.sort(key=lambda p: p["pid"])
    return out


# --- shell.run -------------------------------------------------------------------------------------------

def powershell_argv(command: str) -> list[str]:
    """PowerShell with -EncodedCommand: no quoting rules to get wrong; output forced to UTF-8."""
    script = "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8\n$ProgressPreference = 'SilentlyContinue'\n" + command
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    return ["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-EncodedCommand", encoded]


def cmd_commandline(command: str) -> str:
    """``cmd /d /s /c "<command>"``: with /s cmd strips the outer quotes and runs the rest verbatim."""
    return f'cmd.exe /d /s /c "{command}"'


def shell_invocation(shell: str, command: str) -> tuple[list[str] | str, str]:
    """(argv or Windows command line, output encoding) for ``shell.run``.

    The command is deliberately handed to the chosen shell as its script (that is what shell.run is);
    ``shell=True`` is never used.
    """
    if shell == "powershell":
        return powershell_argv(command), "utf-8"
    if shell == "cmd":
        return cmd_commandline(command), oem_encoding()
    if shell == "bash":
        return ["bash", "-c", command], "utf-8"
    if shell == "sh":
        return ["/bin/sh", "-c", command], "utf-8"
    if shell == "zsh":
        return ["/bin/zsh", "-c", command], "utf-8"
    raise ActionError("bad_params", f"unknown shell {shell}")


_SCRIPT_EXT = {"powershell": ".ps1", "cmd": ".bat", "bash": ".sh", "sh": ".sh", "python": ".py", "zsh": ".zsh"}


def script_extension(interpreter: str) -> str:
    return _SCRIPT_EXT.get(interpreter, ".txt")


def script_invocation(interpreter: str, script_path: str, args: list[str]) -> tuple[list[str], str]:
    """(argv, output encoding) to run a downloaded script file. Raises not_supported if the interpreter is absent."""
    import shutil

    args = list(args)
    if interpreter == "powershell":
        exe = shutil.which("powershell") or shutil.which("pwsh")
        if not exe:
            raise ActionError("not_supported", "PowerShell is not installed on this machine")
        return [exe, "-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
                script_path, *args], "utf-8"
    if interpreter == "cmd":
        return [shutil.which("cmd") or "cmd.exe", "/c", script_path, *args], oem_encoding()
    if interpreter == "bash":
        exe = shutil.which("bash")
        if not exe:
            raise ActionError("not_supported", "bash is not installed on this machine")
        return [exe, script_path, *args], "utf-8"
    if interpreter == "sh":
        return [shutil.which("sh") or "/bin/sh", script_path, *args], "utf-8"
    if interpreter == "zsh":
        exe = shutil.which("zsh")
        if not exe:
            raise ActionError("not_supported", "zsh is not installed on this machine")
        return [exe, script_path, *args], "utf-8"
    if interpreter == "python":
        # macOS: /usr/bin/python3 is a stub that wants the Command Line Tools (a GUI prompt nobody sees from a
        # daemon), so use the agent's own Python 3.11+.
        exe = sys.executable if IS_MACOS and not getattr(sys, "frozen", False) else None
        exe = exe or shutil.which("python3") or shutil.which("python")
        if not exe:
            raise ActionError("not_supported", "python is not installed on this machine")
        return [exe, script_path, *args], "utf-8"
    raise ActionError("bad_params", f"unknown interpreter {interpreter}")


def oem_encoding() -> str:
    if IS_WINDOWS:
        try:
            import ctypes

            return f"cp{ctypes.windll.kernel32.GetOEMCP()}"
        except Exception:
            pass
    return "utf-8"


def kill_tree(pid: int) -> None:
    """Kill a process and everything it started."""
    try:
        parent = psutil.Process(pid)
        children = parent.children(recursive=True)
    except psutil.NoSuchProcess:
        return
    if not IS_WINDOWS:
        try:
            os.killpg(pid, signal.SIGKILL)  # started with start_new_session: pgid == pid
        except (ProcessLookupError, PermissionError):
            pass
    for proc in [parent, *children]:
        try:
            proc.kill()
        except psutil.NoSuchProcess:
            pass
        except psutil.AccessDenied:
            log.warning("cannot kill pid %s", proc.pid)


def popen_kwargs() -> dict[str, Any]:
    if IS_WINDOWS:
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW}
    return {"start_new_session": True}


def _pump(stream: BinaryIO, name: str, encoding: str, ctx: JobContext) -> None:
    decoder = codecs.getincrementaldecoder(encoding)(errors="replace")
    reader = getattr(stream, "read1", stream.read)
    try:
        while True:
            chunk = reader(65536)
            if not chunk:
                break
            text = decoder.decode(chunk)
            if text:
                ctx.emit(name, text)
        tail = decoder.decode(b"", final=True)
        if tail:
            ctx.emit(name, tail)
    except (OSError, ValueError):
        pass
    finally:
        try:
            stream.close()
        except OSError:
            pass


async def run_streaming(ctx: JobContext, argv: list[str] | str, encoding: str, timeout_s: float) -> dict[str, Any]:
    """Run, stream stdout/stderr as ``output`` frames, kill the tree on timeout or cancel."""
    started = time.monotonic()
    try:
        proc = subprocess.Popen(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            **popen_kwargs(),
        )
    except FileNotFoundError as exc:
        raise ActionError("not_supported", f"shell not found: {exc.filename}") from None
    except OSError as exc:
        raise ActionError("failed", f"could not start the shell: {exc}") from None
    ctx.on_cancel(lambda: kill_tree(proc.pid))
    assert proc.stdout is not None and proc.stderr is not None
    pumps = [
        threading.Thread(target=_pump, args=(proc.stdout, "stdout", encoding, ctx), daemon=True),
        threading.Thread(target=_pump, args=(proc.stderr, "stderr", encoding, ctx), daemon=True),
    ]
    for pump in pumps:
        pump.start()

    timed_out = False
    try:
        await asyncio.to_thread(proc.wait, timeout_s)
    except subprocess.TimeoutExpired:
        timed_out = True
        kill_tree(proc.pid)
        await asyncio.to_thread(proc.wait, 10)
    for pump in pumps:
        await asyncio.to_thread(pump.join, 5)
    ctx.check_cancelled()
    return {"exit_code": proc.returncode, "timed_out": timed_out, "duration_s": round(time.monotonic() - started, 3)}
