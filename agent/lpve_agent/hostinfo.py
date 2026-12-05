"""Host facts for ``hello`` and ``sysinfo``: OS, users, MACs, IPs, boot time (contract §3.1)."""

from __future__ import annotations

import datetime as dt
import ipaddress
import logging
import os
import platform
import re
import socket
import sys
from typing import Any, Iterable

import psutil

log = logging.getLogger(__name__)

IS_WINDOWS = sys.platform == "win32"
IS_MACOS = sys.platform == "darwin"
OS_KEY = "windows" if IS_WINDOWS else "macos" if IS_MACOS else "linux"

_MAC_HEX = re.compile(r"^[0-9a-f]{12}$")


def iso_utc(timestamp: float) -> str:
    return dt.datetime.fromtimestamp(timestamp, dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def now_iso() -> str:
    return iso_utc(dt.datetime.now(dt.timezone.utc).timestamp())


def normalize_mac(value: str) -> str | None:
    """``BC-24-11-AA-BB-CC`` / ``bc24.11aa.bbcc`` -> ``bc:24:11:aa:bb:cc``; all-zero or malformed -> None."""
    if not isinstance(value, str):
        return None
    hexdigits = re.sub(r"[^0-9a-fA-F]", "", value).lower()
    if not _MAC_HEX.match(hexdigits) or hexdigits == "0" * 12:
        return None
    return ":".join(hexdigits[i : i + 2] for i in range(0, 12, 2))


def usable_ip(addr: str) -> str | None:
    """Drop loopback, link-local, unspecified and multicast addresses (and the ``%scope`` suffix)."""
    try:
        ip = ipaddress.ip_address(addr.split("%", 1)[0])
    except ValueError:
        return None
    if ip.is_loopback or ip.is_link_local or ip.is_unspecified or ip.is_multicast:
        return None
    return str(ip)


def collect_network(
    if_addrs: dict[str, list[Any]] | None = None, if_stats: dict[str, Any] | None = None,
    skip: Any = None,
) -> tuple[list[str], list[str]]:
    """(macs, ips) of interfaces that are up; IPv4 first. ``skip(name)`` drops interfaces (macOS default: AirDrop,
    VPN tunnels and the other virtual ones, whose MACs would only confuse VM matching)."""
    if skip is None and IS_MACOS:
        from .macos_pure import skip_interface as skip
    if_addrs = psutil.net_if_addrs() if if_addrs is None else if_addrs
    if if_stats is None:
        try:
            if_stats = psutil.net_if_stats()
        except OSError:
            if_stats = {}
    link_family = getattr(psutil, "AF_LINK", -1)
    macs: list[str] = []
    v4: list[str] = []
    v6: list[str] = []
    for name, addrs in if_addrs.items():
        if skip is not None and skip(name):
            continue
        stats = if_stats.get(name)
        if stats is not None and not getattr(stats, "isup", True):
            continue
        for addr in addrs:
            family = addr.family
            if family == link_family:
                mac = normalize_mac(addr.address)
                if mac and mac not in macs:
                    macs.append(mac)
            elif family in (socket.AF_INET, socket.AF_INET6):
                ip = usable_ip(addr.address)
                if ip is None:
                    continue
                bucket = v4 if family == socket.AF_INET else v6
                if ip not in bucket:
                    bucket.append(ip)
    return macs, v4 + v6


def parse_os_release(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        out[key.strip()] = value
    return out


def windows_product_name(product_name: str, build: int) -> str:
    """The registry still says "Windows 10" on Windows 11 (build >= 22000)."""
    if build >= 22000 and product_name.startswith("Windows 10"):
        return "Windows 11" + product_name[len("Windows 10") :]
    return product_name


def _windows_os_name() -> str:
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion") as key:
            product = str(winreg.QueryValueEx(key, "ProductName")[0])
            try:
                build = int(winreg.QueryValueEx(key, "CurrentBuildNumber")[0])
            except (OSError, ValueError):
                build = sys.getwindowsversion().build
        return windows_product_name(product, build)
    except OSError:
        return f"Windows {platform.release()}"


def os_name_version() -> tuple[str, str]:
    if IS_WINDOWS:
        return _windows_os_name(), platform.version()
    if IS_MACOS:
        from . import macos_pure

        version = platform.mac_ver()[0]
        return macos_pure.macos_name(version), version or platform.release()
    try:
        with open("/etc/os-release", encoding="utf-8") as fh:
            rel = parse_os_release(fh.read())
    except OSError:
        rel = {}
    name = rel.get("PRETTY_NAME") or rel.get("NAME") or "Linux"
    return name, rel.get("VERSION_ID") or platform.release()


def cpu_model() -> str:
    if IS_WINDOWS:
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0"
            ) as key:
                return str(winreg.QueryValueEx(key, "ProcessorNameString")[0]).strip()
        except OSError:
            return platform.processor()
    if IS_MACOS:
        from . import macos_pure

        return macos_pure.sysctl("machdep.cpu.brand_string") or platform.processor() or platform.machine()
    try:
        with open("/proc/cpuinfo", encoding="utf-8") as fh:
            for line in fh:
                if line.lower().startswith(("model name", "hardware", "processor\t: ")) and ":" in line:
                    value = line.split(":", 1)[1].strip()
                    if value and not value.isdigit():
                        return value
    except OSError:
        pass
    return platform.processor() or platform.machine()


def logged_in_users() -> list[dict[str, Any]]:
    out = []
    try:
        users = psutil.users()
    except Exception:
        return out
    for user in users:
        out.append(
            {
                "name": user.name,
                "terminal": user.terminal,
                "host": user.host or None,
                "started": iso_utc(user.started) if user.started else None,
            }
        )
    return out


def pick_linux_console_user(users: Iterable[dict[str, Any]]) -> str | None:
    """Prefer a graphical seat (``:0``/``seat0``), then a local tty, then anyone."""
    users = list(users)

    def first(pred) -> str | None:
        for user in users:
            if pred(user.get("terminal") or "", user.get("host") or ""):
                return user["name"]
        return None

    return (
        first(lambda term, host: term.startswith((":", "seat")) or host.startswith(":"))
        or first(lambda term, host: term.startswith("tty"))
        or (users[0]["name"] if users else None)
    )


def current_user() -> str | None:
    """The user at the console (Windows: the active console session's user, ``DOMAIN\\name``)."""
    if IS_WINDOWS:
        try:
            from . import win_session

            return win_session.console_user()
        except Exception as exc:  # pywin32 missing or WTS unavailable
            log.debug("console user lookup failed: %s", exc)
        users = logged_in_users()
        return users[0]["name"] if users else None
    if IS_MACOS:
        from . import macos_pure

        user = macos_pure.console_user()
        return user[0] if user else None
    return pick_linux_console_user(logged_in_users())


def boot_time() -> float:
    return psutil.boot_time()


def hello_info(capabilities: list[str], agent_version: str) -> dict[str, Any]:
    os_name, os_version = os_name_version()
    macs, ips = collect_network()
    hostname = socket.gethostname()
    try:
        fqdn = socket.getfqdn()
    except OSError:
        fqdn = hostname
    users = sorted({u["name"] for u in logged_in_users() if u.get("name")})
    return {
        "agent_version": agent_version,
        "os": OS_KEY,
        "os_name": os_name,
        "os_version": os_version,
        "hostname": hostname,
        "fqdn": fqdn,
        "current_user": current_user(),
        "users": users,
        "boot_time": iso_utc(boot_time()),
        "macs": macs,
        "ips": ips,
        "capabilities": capabilities,
    }


def dynamic_state() -> tuple[str | None, tuple[str, ...]]:
    """What triggers a new ``hello``: the console user and the IPs."""
    _, ips = collect_network()
    return current_user(), tuple(ips)


def pid_is_self_or_parent(pid: int) -> bool:
    return pid in (os.getpid(), os.getppid())
