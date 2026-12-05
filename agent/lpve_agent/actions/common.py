"""Actions on every OS (Windows, Linux, macOS): ping, sysinfo, processes.*, power.reboot, shell.run, agent.update,
fs.*, script.run, net.scan (contract §3.3)."""

from __future__ import annotations

import asyncio
import logging
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable

import psutil

from .. import hostinfo, netscan, procs, transfer, update
from ..dispatcher import JobContext
from ..logsetup import clip
from ..protocol import ActionError
from ..runtime import Runtime, running_exe

log = logging.getLogger(__name__)

IS_WINDOWS = sys.platform == "win32"
IS_MACOS = sys.platform == "darwin"
SKIP_FSTYPES = frozenset({"squashfs", "overlay", "tmpfs", "devtmpfs", "iso9660", "udf"})


async def ping(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
    return {"pong": True, "time": hostinfo.now_iso()}


def disks() -> list[dict[str, Any]]:
    out = []
    try:
        parts = psutil.disk_partitions(all=False)
    except OSError:
        return out
    for part in parts:
        if "cdrom" in part.opts or not part.fstype or part.fstype.lower() in SKIP_FSTYPES:
            continue
        if IS_MACOS:
            from .. import macos_pure

            if macos_pure.skip_mount(part.mountpoint, part.fstype):
                continue
        try:
            usage = psutil.disk_usage(part.mountpoint)
        except (OSError, PermissionError):
            continue
        out.append(
            {"mount": part.mountpoint, "fs": part.fstype, "total": usage.total, "used": usage.used, "percent": usage.percent}
        )
    return out


def sysinfo_sync(extra: Callable[[], dict[str, Any]] | None = None) -> dict[str, Any]:
    os_name, os_version = hostinfo.os_name_version()
    macs, ips = hostinfo.collect_network()
    vm = psutil.virtual_memory()
    boot = hostinfo.boot_time()
    info: dict[str, Any] = {
        "hostname": platform.node(),
        "os_name": os_name,
        "os_version": os_version,
        "kernel": platform.version() if IS_WINDOWS else platform.release(),
        "arch": platform.machine(),
        "cpu": {
            "model": hostinfo.cpu_model(),
            "cores": psutil.cpu_count(logical=False),
            "threads": psutil.cpu_count(logical=True),
            "percent": psutil.cpu_percent(interval=0.5),
        },
        "memory": {"total": vm.total, "used": vm.total - vm.available, "percent": vm.percent},
        "disks": disks(),
        "boot_time": hostinfo.iso_utc(boot),
        "uptime_s": int(time.time() - boot),
        "users": hostinfo.logged_in_users(),
        "ips": ips,
        "macs": macs,
    }
    if extra is not None:
        info.update(extra())
    return info


def make_sysinfo(extra: Callable[[], dict[str, Any]] | None):
    async def sysinfo(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
        return await asyncio.to_thread(sysinfo_sync, extra)

    return sysinfo


async def processes_list(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
    return {"processes": await asyncio.to_thread(procs.list_processes)}


async def processes_kill(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
    def work() -> list[int]:
        targets = procs.kill_targets(params)
        return procs.kill_processes(targets)

    killed = await asyncio.to_thread(work)
    log.info("job %s: killed %s", ctx.job_id, killed)
    return {"killed": killed}


def reboot_argv(delay_s: int) -> list[str]:
    if IS_WINDOWS:
        return ["shutdown.exe", "/r", "/t", str(delay_s), "/c", "Restart requested by the Local-PVE agent"]
    if IS_MACOS:
        return ["/sbin/shutdown", "-r", "now"]
    return ["systemctl", "reboot"]


def _start_reboot(delay_s: int) -> None:
    try:
        subprocess.Popen(reboot_argv(delay_s), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        if IS_WINDOWS:
            raise
        subprocess.Popen(["shutdown", "-r", "now"], stdin=subprocess.DEVNULL)


async def power_reboot(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
    delay = params["delay_s"]
    loop = asyncio.get_running_loop()
    if IS_WINDOWS:
        # shutdown.exe counts the delay itself; start it once the result frame is on its way.
        loop.call_later(0.5, _start_reboot, delay)
    else:
        loop.call_later(max(delay, 0.5), _start_reboot, 0)
    log.warning("reboot scheduled in %s s", delay)
    return {"scheduled": True, "delay_s": delay}


async def shell_run(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
    log.info("job %s: shell.run %s: %s", ctx.job_id, params["shell"], clip(params["command"]))
    argv, encoding = procs.shell_invocation(params["shell"], params["command"])
    return await procs.run_streaming(ctx, argv, encoding, params["timeout_s"])


def make_agent_update(runtime: Runtime):
    async def agent_update(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
        if not runtime.can_self_update:
            raise ActionError("not_supported", "self-update needs the installed service")
        progress = lambda m: ctx.emit("progress", m)  # noqa: E731
        exe = running_exe()
        if exe is not None:  # lpve-agent.exe: swap the exe itself
            await asyncio.to_thread(update.apply_exe_update, runtime.config, exe, params, progress=progress)
        elif runtime.layout is not None:
            await asyncio.to_thread(update.apply_update, runtime.config, runtime.layout, params, progress=progress)
        else:
            raise ActionError("not_supported", "self-update needs the installed service")
        log.warning("updated to %s; restarting", params["version"])
        asyncio.get_running_loop().call_later(1.0, update.restart_service)
        return {"restarting": True}

    return agent_update


# ── Phase 1: files, scripts (every OS) ───────────────────────────────────────

_MAX_DIR_ENTRIES = 5000


def _list_dir(path: str) -> dict[str, Any]:
    p = Path(path)
    if not p.is_dir():
        raise ActionError("bad_params", f"not a directory: {path}")
    entries: list[dict[str, Any]] = []
    try:
        with os.scandir(p) as it:
            for e in it:
                try:
                    is_dir = e.is_dir()
                    st = e.stat()
                except OSError:
                    continue
                entries.append({"name": e.name, "is_dir": is_dir,
                                "size": 0 if is_dir else st.st_size, "mtime": hostinfo.iso_utc(st.st_mtime)})
                if len(entries) >= _MAX_DIR_ENTRIES:
                    break
    except OSError as exc:
        raise ActionError("failed", f"cannot list {path}: {exc.strerror or exc}") from None
    entries.sort(key=lambda x: (not x["is_dir"], x["name"].lower()))
    return {"path": str(p), "entries": entries, "truncated": len(entries) >= _MAX_DIR_ENTRIES}


async def fs_list(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
    return await asyncio.to_thread(_list_dir, params["path"])


def make_fs_read(runtime: Runtime):
    async def fs_read(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
        path = Path(params["path"])
        if not path.is_file():
            raise ActionError("bad_params", f"not a file: {params['path']}")
        log.info("job %s: fs.read %s", ctx.job_id, path)
        return await asyncio.to_thread(transfer.upload_file, runtime.config, path)

    return fs_read


def make_fs_write(runtime: Runtime):
    async def fs_write(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
        dest = Path(params["path"])
        if dest.exists():
            if dest.is_dir():
                raise ActionError("bad_params", f"{dest} is a directory")
            if not params["overwrite"]:
                raise ActionError("bad_params", f"{dest} already exists (set overwrite=true to replace it)")
        log.info("job %s: fs.write %s", ctx.job_id, dest)
        size = await asyncio.to_thread(
            transfer.download_to_file, runtime.config, params["url"], params["sha256"], dest
        )
        return {"path": str(dest), "size": size}

    return fs_write


def make_script_run(runtime: Runtime):
    async def script_run(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
        interp = params["interpreter"]
        log.info("job %s: script.run %s (%d args)", ctx.job_id, interp, len(params["args"]))
        workdir = Path(tempfile.mkdtemp(prefix="lpve-script-"))
        script = workdir / f"script{procs.script_extension(interp)}"
        try:
            await asyncio.to_thread(
                transfer.download_to_file, runtime.config, params["url"], params["sha256"], script
            )
            argv, encoding = procs.script_invocation(interp, str(script), params["args"])
            result = await procs.run_streaming(ctx, argv, encoding, params["timeout_s"])
            result["interpreter"] = interp
            return result
        finally:
            shutil.rmtree(workdir, ignore_errors=True)

    return script_run


# ── Phase 3: network device scan (every OS) ──────────────────────────────────

async def net_scan(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
    log.info("job %s: net.scan (resolve_names=%s)", ctx.job_id, params.get("resolve_names"))
    return await asyncio.to_thread(netscan.scan, bool(params.get("resolve_names", False)))
