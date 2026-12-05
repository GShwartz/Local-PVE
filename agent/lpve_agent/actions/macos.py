"""macOS actions (agent 2.7.0, docs/AGENTS_DESIGN.md §15).

The agent runs as a root LaunchDaemon. A daemon has no access to the desktop, so ``screenshot`` and ``message.show``
run their tool in the console user's GUI session (``launchctl asuser <uid> sudo -u <user> …``); with nobody signed in
(the login window) they answer ``no_user_session``. ``run --foreground`` in a user's Terminal runs them directly.

Same action names and result shapes as on Windows where the idea is the same, so the existing cards work:
``startup.list/set`` (launchd jobs), ``firewall.get/set`` (the application firewall, one profile "Application"),
``security.audit`` (the shared keys plus macOS ones), ``message.show`` and ``screenshot``. macOS only:
``softwareupdate.list`` and ``softwareupdate.install``.
"""

from __future__ import annotations

import asyncio
import json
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

from .. import hostinfo, procs
from .. import macos_pure as M
from .. import screenshot as shots
from ..dispatcher import JobContext
from ..protocol import ActionError
from ..runtime import Runtime

log = logging.getLogger(__name__)

Runner = Callable[..., "tuple[int, str, str]"]

SOFTWAREUPDATE_INSTALL_TIMEOUT_S = 2 * 3600


def _console_user_or_raise(what: str) -> tuple[str, int]:
    who = M.console_user()
    if who is None:
        raise ActionError("no_user_session", f"nobody is signed in at the Mac's screen (login window), so {what}")
    return who


def tcc_executable() -> str:
    """The binary macOS asks Screen Recording permission for: the real interpreter behind the venv's symlink."""
    return os.path.realpath(sys.executable)


# ── sysinfo ──

def sysinfo_extra(runner: Runner = M.run) -> dict[str, Any]:
    extra: dict[str, Any] = {}
    rc, out, _ = runner(["/usr/bin/sw_vers"], timeout=10)
    if rc == 0:
        vers = M.parse_sw_vers(out)
        version = vers.get("ProductVersion")
        extra["macos"] = {"product": vers.get("ProductName"), "version": version,
                          "build": vers.get("BuildVersion"), "name": M.macos_name(version)}
    rc, out, _ = runner([M.SYSTEM_PROFILER, "SPHardwareDataType", "-json"], timeout=30)
    if rc == 0:
        try:
            hardware = M.hardware_from_profiler(json.loads(out))
        except ValueError:
            hardware = {}
        if hardware:
            extra["hardware"] = hardware
    model = M.sysctl("hw.model", runner)
    if model:
        extra["model"] = model
    vmm = M.sysctl("kern.hv_vmm_present", runner)
    if vmm is not None:
        extra["virtual_machine"] = vmm.strip() == "1"
    return extra


# ── running a tool with cancel support ──

def _run_cancellable(ctx: JobContext, argv: list[str], timeout_s: float) -> tuple[int, str, str]:
    """Like ``macos_pure.run``, but a cancel from the backend kills the process (a popup waiting for the user)."""
    try:
        proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True, start_new_session=True)
    except FileNotFoundError:
        raise ActionError("not_supported", f"{argv[0]} not found") from None
    except OSError as exc:
        raise ActionError("failed", f"could not start {os.path.basename(argv[0])}: {exc}") from None
    ctx.on_cancel(lambda: procs.kill_tree(proc.pid))
    try:
        out, err = proc.communicate(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        procs.kill_tree(proc.pid)
        out, err = proc.communicate(timeout=10)
        return -1, out or "", (err or "") + "\ntimed out"
    ctx.check_cancelled()
    return proc.returncode, out or "", err or ""


# ── screenshot ──

def screen_capture_preflight() -> bool | None:
    """``CGPreflightScreenCaptureAccess()`` for this process (macOS 10.15+), or None if it can't be asked. Without the
    permission macOS still "captures", but the image shows only the desktop background and the menu bar."""
    try:
        import ctypes

        cg = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
        fn = cg.CGPreflightScreenCaptureAccess
        fn.restype = ctypes.c_bool
        fn.argtypes = []
        return bool(fn())
    except Exception:
        return None


def fit_png(path: Path, workdir: Path, runner: Runner = M.run, max_bytes: int = shots.MAX_PNG_BYTES) -> bytes:
    """The PNG, scaled down with ``sips`` until it fits the frame limit (a Retina screen is several MB)."""
    png = path.read_bytes()
    if len(png) <= max_bytes:
        return png
    width, _ = shots.png_size(png)
    for target in [w for w in shots.WIDTH_STEPS if w < width]:
        out = workdir / f"shot-{target}.png"
        rc, _, err = runner(M.sips_resize_argv(str(path), str(out), target), timeout=30)
        if rc != 0 or not out.is_file():
            raise ActionError("failed", f"could not scale the screenshot down: {err.strip() or rc}")
        png = out.read_bytes()
        if len(png) <= max_bytes:
            return png
    raise ActionError("failed", "screenshot is too large even when scaled down")


def screenshot_sync(runtime: Runtime, monitor: int = 1, runner: Runner = M.run,
                    preflight: Callable[[], bool | None] = screen_capture_preflight) -> dict[str, Any]:
    # /tmp, not the daemon's own TMPDIR: the user the capture runs as must be able to reach the folder.
    workdir = Path(tempfile.mkdtemp(prefix="lpve-shot-", dir="/tmp" if os.path.isdir("/tmp") else None))
    try:
        target = workdir / "shot.png"
        argv = M.screencapture_argv(str(target), monitor)
        if not runtime.foreground:
            user, uid = _console_user_or_raise("there is no screen to capture")
            os.chown(workdir, uid, -1)
            argv = M.asuser_argv(uid, user, argv)
        rc, _, err = runner(argv, timeout=30)
        if rc != 0 or not target.is_file() or target.stat().st_size == 0:
            code, message = M.screencapture_error(rc, err, tcc_executable())
            raise ActionError(code, message)
        result: dict[str, Any] = shots.to_result(fit_png(target, workdir, runner))
        if preflight() is False:
            result["warning"] = ("Screen Recording permission looks missing: the image may show only the desktop "
                                 "background. " + M.SCREEN_RECORDING_HINT.format(exe=tcc_executable()))
        return result
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def make_screenshot(runtime: Runtime):
    async def screenshot(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
        return await asyncio.to_thread(screenshot_sync, runtime, params.get("monitor", 1))

    return screenshot


# ── message.show ──

def make_message_show(runtime: Runtime):
    async def message_show(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
        shown = hostinfo.now_iso()
        argv = M.dialog_argv(params["title"], params["body"], params["buttons"], params["timeout_s"])
        if not runtime.foreground:
            who = M.console_user()
            if who is None:
                return {"response": "no_user_session", "code": None, "shown_at": shown,
                        "answered_at": hostinfo.now_iso()}
            argv = M.asuser_argv(who[1], who[0], argv)
        wait = float(params["timeout_s"] or 86400) + 30
        rc, out, err = await asyncio.to_thread(_run_cancellable, ctx, argv, wait)
        response = M.dialog_response(rc, out, err)
        if response == "failed":
            raise ActionError("failed", f"the dialog could not be shown: {err.strip()[:300] or rc}")
        return {"response": response, "code": rc, "shown_at": shown, "answered_at": hostinfo.now_iso()}

    return message_show


# ── startup.list / startup.set (launchd) ──

def _disabled_map(domain: str, runner: Runner) -> dict[str, bool]:
    rc, out, _ = runner([M.LAUNCHCTL, "print-disabled", domain], timeout=15)
    return M.parse_print_disabled(out) if rc == 0 else {}


def _gui_domain_overrides(uid: int, runner: Runner) -> dict[str, bool]:
    found = _disabled_map(f"gui/{uid}", runner)
    return found or _disabled_map(f"user/{uid}", runner)


def _regular_users() -> list[tuple[str, int, Path]]:
    """(name, uid, home) of the people with an account (uid >= 501, home under /Users)."""
    import pwd

    seen: set[str] = set()
    out = []
    for entry in pwd.getpwall():
        if entry.pw_uid < 501 or entry.pw_name in seen or entry.pw_name.startswith("_"):
            continue
        home = Path(entry.pw_dir or "")
        if not str(home).startswith("/Users/") or not home.is_dir():
            continue
        seen.add(entry.pw_name)
        out.append((entry.pw_name, entry.pw_uid, home))
    return out


def startup_list_sync(runner: Runner = M.run, users: Callable[[], list[tuple[str, int, Path]]] = _regular_users,
                      console: Callable[[], tuple[str, int] | None] = M.console_user,
                      roots: dict[str, Path] | None = None) -> dict[str, Any]:
    """LaunchDaemons and LaunchAgents of /Library and of each user's ~/Library (Apple's own in /System are left out,
    like Task Manager leaves out Windows' services). "All users" agents are switched for the signed-in user."""
    roots = roots or {"LaunchDaemons": Path("/Library/LaunchDaemons"), "LaunchAgents": Path("/Library/LaunchAgents")}
    items: list[dict[str, Any]] = []

    def add(folder: Path, location: str, user: str | None, overrides: dict[str, bool]) -> None:
        for path in M.plist_files(folder):
            data = M.read_plist(path)
            if data is None:
                continue
            item = M.startup_item(data, str(path), location, user, overrides)
            if item is not None:
                items.append(item)

    add(roots["LaunchDaemons"], "LaunchDaemons", None, _disabled_map("system", runner))
    who = console()
    add(roots["LaunchAgents"], "LaunchAgents", who[0] if who else None,
        _gui_domain_overrides(who[1], runner) if who else {})
    for name, uid, home in users():
        folder = home / "Library" / "LaunchAgents"
        if folder.is_dir():
            add(folder, "LaunchAgents_User", name, _gui_domain_overrides(uid, runner))
    return {"items": items}


def _uid_of(user: str) -> int:
    import pwd

    try:
        return pwd.getpwnam(user).pw_uid
    except KeyError:
        raise ActionError("bad_params", f"no user {user} on this Mac") from None


def startup_set_sync(item_id: str, enabled: bool, runner: Runner = M.run,
                     lister: Callable[[], dict[str, Any]] | None = None,
                     console: Callable[[], tuple[str, int] | None] = M.console_user,
                     uid_of: Callable[[str], int] = _uid_of) -> dict[str, Any]:
    """``launchctl enable|disable <domain>/<label>``: persistent, takes effect at the next boot or sign-in (a running
    job keeps running), like a switch in Task Manager's Startup tab."""
    try:
        location, user, label = M.parse_startup_id(item_id)
    except ValueError as exc:
        raise ActionError("bad_params", str(exc)) from None
    lister = lister or (lambda: startup_list_sync(runner))
    if not any(i["id"] == item_id for i in lister()["items"]):
        raise ActionError("bad_params", f"no startup item {item_id}")
    if location == "LaunchDaemons":
        domain = "system"
    elif location == "LaunchAgents":
        who = console()
        if who is None:
            raise ActionError("no_user_session",
                              "agents for all users are switched per signed-in user, and nobody is signed in")
        domain = f"gui/{who[1]}"
    else:
        domain = f"gui/{uid_of(user or '')}"
    rc, _, err = runner([M.LAUNCHCTL, "enable" if enabled else "disable", M.launchctl_target(domain, label)],
                        timeout=15)
    if rc != 0:
        raise ActionError("failed", f"launchctl {'enable' if enabled else 'disable'} failed: {err.strip() or rc}")
    for item in lister()["items"]:
        if item["id"] == item_id:
            return item
    raise ActionError("failed", "the item disappeared after the change")


async def startup_list(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
    return await asyncio.to_thread(startup_list_sync)


async def startup_set(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
    return await asyncio.to_thread(startup_set_sync, params["id"], params["enabled"])


# ── firewall.get / firewall.set (application firewall) ──

def firewall_get_sync(runner: Runner = M.run) -> dict[str, Any]:
    try:
        return M.firewall_state(runner)
    except RuntimeError as exc:
        raise ActionError("not_supported", str(exc)) from None


def firewall_set_sync(params: dict[str, Any], runner: Runner = M.run) -> dict[str, Any]:
    for argv in M.firewall_set_argvs(params):
        rc, out, err = runner(argv, timeout=20)
        if rc != 0:
            raise ActionError("failed", f"{' '.join(argv[1:])} failed: {(err or out).strip() or rc}")
    return firewall_get_sync(runner)


async def firewall_get(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
    return await asyncio.to_thread(firewall_get_sync)


async def firewall_set(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
    log.info("job %s: firewall.set %s", ctx.job_id, params)
    return await asyncio.to_thread(firewall_set_sync, params)


# ── security.audit ──

def _load_plist_any(path: Path) -> Any:
    import plistlib

    try:
        with open(path, "rb") as fh:
            return plistlib.load(fh)
    except (OSError, plistlib.InvalidFileException, ValueError, TypeError):
        return None


def listening_ports(limit: int = 200) -> list[dict[str, Any]]:
    """Non-loopback TCP listeners and their process (needs root to see every process)."""
    seen: set[tuple[int, str]] = set()
    out: list[dict[str, Any]] = []
    for conn in psutil.net_connections(kind="tcp"):
        if conn.status != psutil.CONN_LISTEN or not conn.laddr:
            continue
        address, port = conn.laddr.ip, conn.laddr.port
        if address.startswith("127.") or address in ("::1",) or (port, address) in seen:
            continue
        seen.add((port, address))
        name = None
        if conn.pid:
            try:
                name = psutil.Process(conn.pid).name()
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
        out.append({"port": port, "address": address, "process": name})
    out.sort(key=lambda p: (p["port"], p["address"]))
    return out[:limit]


def security_audit_sync(runner: Runner = M.run, ports: Callable[[], list[dict[str, Any]]] = listening_ports
                        ) -> dict[str, Any]:
    """Read-only. Keys shared with Windows (os, patch, firewall, local_admins, listening_ports) keep their shape;
    the macOS ones are filevault, gatekeeper, sip, auto_updates, xprotect, remote_login, screen_sharing and
    firewall_detail. Each section is guarded: a failing tool gives null, not a failed report."""

    def guard(fn: Callable[[], Any]) -> Any:
        try:
            return fn()
        except Exception as exc:  # one section must not sink the report
            log.debug("audit section failed: %s", exc)
            return None

    def os_section() -> dict[str, Any]:
        version = platform.mac_ver()[0]
        rc, out, _ = runner(["/usr/bin/sw_vers"], timeout=10)
        vers = M.parse_sw_vers(out) if rc == 0 else {}
        version = vers.get("ProductVersion") or version
        return {"name": M.macos_name(version), "version": version, "build": vers.get("BuildVersion"),
                "uptime_hours": round((time.time() - psutil.boot_time()) / 3600, 1)}

    def tool(argv: list[str], parse: Callable[[str], Any]) -> Any:
        rc, out, err = runner(argv, timeout=30)
        if rc == -1:
            return None
        return parse(out or err)

    fw = guard(lambda: M.firewall_state(runner))
    system_overrides = guard(lambda: _disabled_map("system", runner)) or {}

    def service_on(label: str) -> bool:
        # Remote Login (sshd) and Screen Sharing ship disabled; switching them on writes an "enabled" override.
        return system_overrides.get(label) is False

    xprotect = None
    for plist in M.XPROTECT_PLISTS:
        data = guard(lambda p=plist: M.read_plist(p))
        if data:
            xprotect = {"version": data.get("CFBundleShortVersionString") or data.get("CFBundleVersion")}
            break

    return {
        "platform": "macos",
        "os": guard(os_section),
        "patch": guard(lambda: M.last_updates(_load_plist_any(M.INSTALL_HISTORY) or [])),
        "firewall": [{"name": "Application firewall", "enabled": bool(fw["enabled"])}] if fw else None,
        "firewall_detail": ({k: fw[k] for k in ("block_all", "stealth", "allow_signed", "allow_signed_downloaded")}
                            if fw else None),
        "filevault": guard(lambda: tool([M.FDESETUP, "status"], M.parse_fdesetup)),
        "gatekeeper": guard(lambda: tool([M.SPCTL, "--status"], M.parse_spctl)),
        "sip": guard(lambda: tool([M.CSRUTIL, "status"], M.parse_csrutil)),
        "auto_updates": guard(lambda: M.auto_updates(M.read_plist(M.SOFTWARE_UPDATE_PREFS),
                                                     M.read_plist(M.COMMERCE_PREFS))),
        "xprotect": xprotect,
        "remote_login": guard(lambda: service_on("com.openssh.sshd")),
        "screen_sharing": guard(lambda: service_on("com.apple.screensharing")),
        "local_admins": guard(lambda: tool([M.DSCL, ".", "-read", "/Groups/admin", "GroupMembership"],
                                           M.parse_dscl_members)),
        "listening_ports": guard(ports),
        # No macOS equivalents in this report: a pending-reboot flag, Secure Boot policy (needs bputil), RDP.
        "pending_reboot": None,
        "secure_boot": None,
    }


async def security_audit(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
    return await asyncio.to_thread(security_audit_sync)


# ── softwareupdate.list / softwareupdate.install ──

def softwareupdate_list_sync(runner: Runner = M.run, timeout_s: float = 840) -> dict[str, Any]:
    """``softwareupdate --list`` asks Apple's servers: it can take minutes. Part of its output goes to stderr
    ("No new software available.")."""
    rc, out, err = runner([M.SOFTWAREUPDATE, "--list"], timeout=timeout_s)
    if rc == -1:
        raise ActionError("failed", err or "softwareupdate failed")
    text = f"{out}\n{err}"
    updates = M.parse_softwareupdate_list(text)
    if rc != 0 and not updates:
        raise ActionError("failed", f"softwareupdate --list failed (exit code {rc}): {err.strip()[-300:]}")
    return {"updates": updates, "count": len(updates), "restart_required": any(u["restart"] for u in updates),
            "checked_at": hostinfo.now_iso()}


async def softwareupdate_list(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
    return await asyncio.to_thread(softwareupdate_list_sync)


async def softwareupdate_install(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
    """Streams ``softwareupdate --install``. On Apple silicon, macOS updates themselves also need a volume owner's
    password (``--user``/``--stdinpass``), which this action does not take: they fail with a clear message from
    softwareupdate; app and security updates install."""
    argv = M.softwareupdate_install_argv(params["labels"], all_updates=params["all"], restart=params["restart"])
    log.warning("job %s: %s", ctx.job_id, " ".join(argv))
    result = await procs.run_streaming(ctx, argv, "utf-8", SOFTWAREUPDATE_INSTALL_TIMEOUT_S)
    result.update({"labels": params["labels"], "restart_requested": params["restart"]})
    return result
