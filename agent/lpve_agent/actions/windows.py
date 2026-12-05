"""Windows-only actions: winupdate.*, rdp.*, startup.*, screenshot, anydesk.launch (contract §3.3).

System access goes through small module-level seams (``com_dispatch``, ``Registry``, ``groups_*``,
``console_user``) so the tests can drive every path with fakes.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import datetime as dt
import logging
import os
import socket
import struct
import subprocess
import time
import urllib.request
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Iterator

from .. import hostinfo, rdp_pure
from .. import screenshot as shots
from .. import win_session
from .. import winmsg
from ..config import data_dir
from ..dispatcher import JobContext
from ..protocol import ActionError
from ..runtime import Runtime
from ..session_helper import SECURE_DESKTOP

if TYPE_CHECKING:
    from ..rdp_tunnel import TunnelManager

log = logging.getLogger(__name__)

# --- seams -------------------------------------------------------------------------------------------------


def com_dispatch(progid: str) -> Any:
    import win32com.client

    return win32com.client.Dispatch(progid)


@contextlib.contextmanager
def com_apartment() -> Iterator[None]:
    """COM must be initialised in every worker thread that uses it."""
    import pythoncom

    pythoncom.CoInitialize()
    try:
        yield
    finally:
        pythoncom.CoUninitialize()


def console_user() -> str | None:
    return win_session.console_user()


class Registry:
    """Thin winreg wrapper; roots are ``"HKLM"`` or ``"HKU"`` (always the 64-bit view)."""

    def _open(self, root: str, path: str, write: bool = False, create: bool = False):
        import winreg

        hive = {"HKLM": winreg.HKEY_LOCAL_MACHINE, "HKU": winreg.HKEY_USERS}[root]
        access = (winreg.KEY_READ | winreg.KEY_SET_VALUE if write else winreg.KEY_READ) | winreg.KEY_WOW64_64KEY
        if create:
            return winreg.CreateKeyEx(hive, path, 0, access)
        return winreg.OpenKey(hive, path, 0, access)

    def key_exists(self, root: str, path: str) -> bool:
        try:
            self._open(root, path).Close()
            return True
        except OSError:
            return False

    def values(self, root: str, path: str) -> list[tuple[str, Any]]:
        import winreg

        try:
            key = self._open(root, path)
        except OSError:
            return []
        out = []
        with key:
            i = 0
            while True:
                try:
                    name, value, _typ = winreg.EnumValue(key, i)
                except OSError:
                    break
                out.append((name, value))
                i += 1
        return out

    def get(self, root: str, path: str, name: str) -> Any:
        import winreg

        try:
            with self._open(root, path) as key:
                return winreg.QueryValueEx(key, name)[0]
        except OSError:
            return None

    def set_dword(self, root: str, path: str, name: str, value: int) -> None:
        import winreg

        with self._open(root, path, write=True) as key:
            winreg.SetValueEx(key, name, 0, winreg.REG_DWORD, value)

    def set_binary(self, root: str, path: str, name: str, value: bytes) -> None:
        import winreg

        with self._open(root, path, write=True, create=True) as key:
            winreg.SetValueEx(key, name, 0, winreg.REG_BINARY, value)


registry = Registry()


def group_name(sid: str) -> str:
    """Local group name for a well-known SID (localised: "Remotedesktopbenutzer" on German Windows)."""
    import win32security

    name, _domain, _type = win32security.LookupAccountSid(None, win32security.ConvertStringSidToSid(sid))
    return name


def group_members(group: str) -> list[str]:
    import win32net

    members: list[str] = []
    resume = 0
    while True:
        data, _total, resume = win32net.NetLocalGroupGetMembers(None, group, 2, resume)
        members += [entry["domainandname"] for entry in data]
        if not resume:
            break
    return members


def group_add(group: str, user: str) -> None:
    import pywintypes
    import win32net

    try:
        win32net.NetLocalGroupAddMembers(None, group, 3, [{"domainandname": user}])
    except pywintypes.error as exc:
        if exc.winerror != 1378:  # ERROR_MEMBER_IN_ALIAS: already a member
            raise


def user_sid(user: str) -> str | None:
    import win32security

    try:
        sid, _domain, _type = win32security.LookupAccountName(None, user)
    except Exception:
        return None
    return win32security.ConvertSidToStringSid(sid)


# --- Windows Update ----------------------------------------------------------------------------------------

WU_CRITERIA = "IsInstalled=0 and Type='Software' and IsHidden=0"
WU_RESULT = {0: "not_started", 1: "in_progress", 2: "succeeded", 3: "succeeded_with_errors", 4: "failed", 5: "aborted"}


def _com_items(collection: Any) -> list[Any]:
    return [collection.Item(i) for i in range(int(collection.Count))]


def _com_date(value: Any) -> str | None:
    if value is None:
        return None
    try:
        if isinstance(value, dt.datetime):
            if value.tzinfo is None:
                value = value.replace(tzinfo=dt.timezone.utc)
            return value.astimezone(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    except (ValueError, OverflowError):
        return None
    return str(value)


def update_to_dict(update: Any) -> dict[str, Any]:
    kbs = [f"KB{kb}" for kb in _com_items(update.KBArticleIDs)] if hasattr(update.KBArticleIDs, "Count") else [
        f"KB{kb}" for kb in (update.KBArticleIDs or [])
    ]
    try:
        reboot = int(update.InstallationBehavior.RebootBehavior) != 0
    except Exception:
        reboot = None
    try:
        size = int(update.MaxDownloadSize)
    except Exception:
        size = None
    return {
        "id": str(update.Identity.UpdateID),
        "title": str(update.Title),
        "kb": kbs[0] if kbs else None,
        "severity": (str(update.MsrcSeverity) if update.MsrcSeverity else None),
        "size": size,
        "is_downloaded": bool(update.IsDownloaded),
        "reboot_required": reboot,
    }


def select_updates(updates: list[dict[str, Any]], wanted: list[str]) -> tuple[list[int], list[str]]:
    """Indexes of ``updates`` matching ``wanted`` (KB numbers or update ids; all if empty) + the missing ones."""
    if not wanted:
        return list(range(len(updates))), []
    picked: list[int] = []
    missing: list[str] = []
    for want in wanted:
        hits = [
            i
            for i, u in enumerate(updates)
            if (u.get("kb") or "").upper() == want.upper() or u.get("id", "").lower() == want.lower()
        ]
        if not hits:
            missing.append(want)
        for i in hits:
            if i not in picked:
                picked.append(i)
    return sorted(picked), missing


def _search(session: Any) -> list[Any]:
    searcher = session.CreateUpdateSearcher()
    result = searcher.Search(WU_CRITERIA)
    return _com_items(result.Updates)


def _new_session() -> Any:
    session = com_dispatch("Microsoft.Update.Session")
    with contextlib.suppress(Exception):
        session.ClientApplicationID = "Local-PVE agent"
    return session


def winupdate_status_sync() -> dict[str, Any]:
    with com_apartment():
        session = _new_session()
        last_search_now = dt.datetime.now(dt.timezone.utc)
        try:
            pending = [update_to_dict(u) for u in _search(session)]
        except Exception as exc:
            raise ActionError("failed", f"Windows Update search failed: {exc}") from None
        try:
            reboot_pending = bool(com_dispatch("Microsoft.Update.SystemInfo").RebootRequired)
        except Exception:
            reboot_pending = None
        last_search = _com_date(last_search_now)
        last_install = None
        try:
            results = com_dispatch("Microsoft.Update.AutoUpdate").Results
            last_install = _com_date(results.LastInstallationSuccessDate)
        except Exception:
            pass
        return {
            "pending": pending,
            "reboot_pending": reboot_pending,
            "last_search": last_search,
            "last_install": last_install,
        }


def winupdate_run_sync(ctx: JobContext, kb_ids: list[str]) -> dict[str, Any]:
    def say(text: str) -> None:
        ctx.emit("progress", text + "\n")

    with com_apartment():
        session = _new_session()
        say("Searching for updates")
        updates = _search(session)
        infos = [update_to_dict(u) for u in updates]
        picked, missing = select_updates(infos, kb_ids)
        for want in missing:
            say(f"Not found or already installed: {want}")
        installed: list[dict[str, Any]] = []
        failed: list[dict[str, Any]] = []
        reboot = False
        total = len(picked)
        if not total:
            say("Nothing to install")
        for n, index in enumerate(picked, start=1):
            ctx.check_cancelled()
            update, info = updates[index], infos[index]
            label = f"[{n}/{total}] {info['kb'] or ''} {info['title']}".replace("  ", " ")
            entry = {"id": info["id"], "title": info["title"], "kb": info["kb"]}
            try:
                if not bool(update.EulaAccepted):
                    update.AcceptEula()
                coll = com_dispatch("Microsoft.Update.UpdateColl")
                coll.Add(update)
                if not bool(update.IsDownloaded):
                    say(f"{label}: downloading")
                    downloader = session.CreateUpdateDownloader()
                    downloader.Updates = coll
                    dl = downloader.Download()
                    if int(dl.ResultCode) not in (2, 3):
                        raise RuntimeError(f"download {WU_RESULT.get(int(dl.ResultCode), dl.ResultCode)}")
                ctx.check_cancelled()
                say(f"{label}: installing")
                installer = session.CreateUpdateInstaller()
                installer.Updates = coll
                res = installer.Install()
                code = int(res.ResultCode)
                if code in (2, 3):
                    installed.append(entry)
                    reboot = reboot or bool(res.RebootRequired)
                    say(f"{label}: {WU_RESULT[code]}")
                else:
                    raise RuntimeError(WU_RESULT.get(code, str(code)))
            except ActionError:
                raise
            except Exception as exc:
                failed.append({**entry, "error": str(exc)[:300]})
                say(f"{label}: failed ({str(exc)[:200]})")
        return {"installed": installed, "failed": failed, "reboot_required": reboot}


async def winupdate_status(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
    return await asyncio.to_thread(winupdate_status_sync)


async def winupdate_run(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
    return await asyncio.to_thread(winupdate_run_sync, ctx, params["kb_ids"])


# --- Remote Desktop ------------------------------------------------------------------------------------------

TS_KEY = r"SYSTEM\CurrentControlSet\Control\Terminal Server"
RDP_TCP_KEY = TS_KEY + r"\WinStations\RDP-Tcp"
# The "Remote Desktop" firewall rule group, as its language-independent resource string.
RDP_FW_GROUP = "@FirewallAPI.dll,-28752"
NET_FW_PROFILE2_ALL = 0x7FFFFFFF
RDP_USERS_SID = "S-1-5-32-555"
ADMINS_SID = "S-1-5-32-544"


def _split_user(name: str) -> tuple[str, str]:
    domain, sep, user = name.rpartition("\\")
    return (domain.lower() if sep else ""), user.lower()


def same_account(a: str, b: str, local_domain: str = "") -> bool:
    """``PC\\gil`` == ``gil`` == ``.\\gil`` (local account); different domains differ."""
    da, ua = _split_user(a)
    db, ub = _split_user(b)
    if ua != ub:
        return False
    local = {"", ".", local_domain.lower()}
    return da == db or (da in local and db in local)


def user_allowed(user: str | None, rdp_users: list[str], admins: list[str], local_domain: str = "") -> bool | None:
    if not user:
        return None
    return any(same_account(user, m, local_domain) for m in [*rdp_users, *admins])


def _safe(fn: Callable[[], Any], default: Any = None) -> Any:
    try:
        return fn()
    except Exception as exc:
        log.debug("rdp status part failed: %s", exc)
        return default


CURRENT_VERSION_KEY = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion"


def edition_info() -> dict[str, Any]:
    """``EditionID`` (``Professional``, ``Core`` = Home, ``ServerStandard``…), ``InstallationType`` and the build
    ``CurrentBuild.UBR``. Read-only; a missing value is None."""
    edition = registry.get("HKLM", CURRENT_VERSION_KEY, "EditionID")
    installation = registry.get("HKLM", CURRENT_VERSION_KEY, "InstallationType")
    build = rdp_pure.build_string(
        registry.get("HKLM", CURRENT_VERSION_KEY, "CurrentBuild"), registry.get("HKLM", CURRENT_VERSION_KEY, "UBR")
    )
    return {
        "edition": str(edition) if edition else None,
        "installation_type": str(installation) if installation else None,
        "build": build,
    }


def rdp_port() -> int:
    """``RDP-Tcp\\PortNumber``; missing or outside 1–65535 → 3389."""
    return rdp_pure.valid_port(registry.get("HKLM", RDP_TCP_KEY, "PortNumber"))


def rdp_enabled() -> bool:
    deny = registry.get("HKLM", TS_KEY, "fDenyTSConnections")
    return deny is not None and int(deny) == 0


def port_listening(port: int) -> bool:
    """A TCP LISTEN socket on ``port`` (psutil); if that can't be read, a 1 s connect to 127.0.0.1:<port>."""
    try:
        import psutil

        return any(
            c.status == psutil.CONN_LISTEN and c.laddr and c.laddr.port == port
            for c in psutil.net_connections(kind="tcp")
        )
    except Exception as exc:
        log.debug("listening check via psutil failed: %s", exc)
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1):
            return True
    except OSError:
        return False


def rdp_sessions() -> list[dict[str, Any]]:
    return win_session.rdp_sessions()


def rdp_status_sync() -> dict[str, Any]:
    with com_apartment():
        deny = registry.get("HKLM", TS_KEY, "fDenyTSConnections")
        nla = registry.get("HKLM", RDP_TCP_KEY, "UserAuthentication")
        port = rdp_pure.valid_port(registry.get("HKLM", RDP_TCP_KEY, "PortNumber"))
        firewall = _safe(lambda: bool(com_dispatch("HNetCfg.FwPolicy2").IsRuleGroupCurrentlyEnabled(RDP_FW_GROUP)))
        rdp_group = _safe(lambda: group_name(RDP_USERS_SID))
        admin_group = _safe(lambda: group_name(ADMINS_SID))
        rdp_users = _safe(lambda: group_members(rdp_group), []) if rdp_group else []
        admins = _safe(lambda: group_members(admin_group), []) if admin_group else []
        user = _safe(console_user)
        edition = _safe(edition_info, {}) or {}
        return {
            "enabled": deny is not None and int(deny) == 0,
            "nla": None if nla is None else int(nla) == 1,
            "port": port,
            "firewall_enabled": firewall,
            "rdp_users": rdp_users,
            "current_user": user,
            "current_user_allowed": user_allowed(user, rdp_users, admins, socket.gethostname()),
            # agent 2.6.0 (remote desktop design §16.4.3)
            "edition": edition.get("edition"),
            "installation_type": edition.get("installation_type"),
            "build": edition.get("build"),
            "can_host": rdp_pure.can_host(edition.get("edition")),
            "listening": bool(_safe(lambda: port_listening(port), False)),
            "sessions": _safe(rdp_sessions, []) or [],
        }


def rdp_set_sync(enable: bool, include_current_user: bool, firewall: bool = True) -> dict[str, Any]:
    """``firewall=False`` (``rdp.enable {firewall: false}``, "local only"): the "Remote Desktop" rule group is left
    as it is; our agent tunnel reaches RDP over loopback, which the firewall doesn't filter."""
    with com_apartment():
        registry.set_dword("HKLM", TS_KEY, "fDenyTSConnections", 0 if enable else 1)
        log.warning("RDP %s%s", "enabled" if enable else "disabled", "" if firewall else " (firewall left as is)")
        if firewall:
            try:
                com_dispatch("HNetCfg.FwPolicy2").EnableRuleGroup(NET_FW_PROFILE2_ALL, RDP_FW_GROUP, enable)
            except Exception as exc:
                raise ActionError("failed", f"firewall rule group change failed: {exc}") from None
        if enable and include_current_user:
            user = console_user()
            if user:
                group = group_name(RDP_USERS_SID)
                admins = _safe(lambda: group_members(group_name(ADMINS_SID)), [])
                members = _safe(lambda: group_members(group), [])
                if not user_allowed(user, members, admins, socket.gethostname()):
                    group_add(group, user)
                    log.warning("added %s to %s", user, group)
    return rdp_status_sync()


async def rdp_status(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
    return await asyncio.to_thread(rdp_status_sync)


async def rdp_enable(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
    return await asyncio.to_thread(
        rdp_set_sync, True, params["include_current_user"], params.get("firewall", True)
    )


async def rdp_disable(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
    return await asyncio.to_thread(rdp_set_sync, False, False)


def tunnel_precheck() -> None:
    """Step 2 of §16.4.2: the edition can host and RDP is on (``fDenyTSConnections == 0``)."""
    if not rdp_pure.can_host(edition_info().get("edition")):
        raise ActionError("not_supported", "this Windows edition (Home) can't host Remote Desktop")
    if not rdp_enabled():
        raise ActionError("disabled", "Remote Desktop is turned off on this machine")


def make_rdp_tunnel(runtime: Runtime, manager: "TunnelManager | None" = None):
    """``rdp.tunnel {session_id, token}`` → ``{connected: true, port}`` once the backend paired the tunnel; the
    relay then runs in the manager. Recheck, ports and the dial: ``rdp_tunnel.TunnelManager``."""
    from ..rdp_tunnel import TunnelManager

    tunnels = manager or TunnelManager(runtime.config, sessions=rdp_sessions, port=rdp_port)

    async def rdp_tunnel(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
        await asyncio.to_thread(tunnel_precheck)
        port = await tunnels.open(params["session_id"], params["token"])
        if ctx.cancelled.is_set():  # cancelled while pairing finished: don't leave a tunnel nobody expects
            tunnel = tunnels.find(params["session_id"])
            if tunnel is not None:
                await tunnels.close(tunnel)
            raise ActionError("cancelled", "cancelled")
        return {"connected": True, "port": port}

    rdp_tunnel.manager = tunnels  # type: ignore[attr-defined]  # for tests
    return rdp_tunnel


# --- Startup items -------------------------------------------------------------------------------------------

RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN32 = r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Run"
APPROVED = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved"
USER_SHELL_FOLDERS = r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"
PROFILE_LIST = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\ProfileList"
SHELL_FOLDERS_HKLM = r"Software\Microsoft\Windows\CurrentVersion\Explorer\Shell Folders"

# location -> (root, Run key or None for a folder, StartupApproved subkey, per-user?)
LOCATIONS: dict[str, tuple[str, str | None, str, bool]] = {
    "HKLM_Run": ("HKLM", RUN, "Run", False),
    "HKLM_Run32": ("HKLM", RUN32, "Run32", False),
    "HKCU_Run": ("HKU", RUN, "Run", True),
    "Startup_User": ("HKU", None, "StartupFolder", True),
    "Startup_Common": ("HKLM", None, "StartupFolder", False),
}

FILETIME_EPOCH_OFFSET = 11644473600


def approved_enabled(data: Any) -> bool:
    """StartupApproved: missing or an even first byte (02, 06) = enabled; odd (03, 07) = disabled."""
    if not data or not isinstance(data, (bytes, bytearray)):
        return True
    return data[0] & 1 == 0


def approved_value(enabled: bool, now: float | None = None) -> bytes:
    """Task Manager's format: 02 + 11 zero bytes, or 03 00 00 00 + FILETIME of the change."""
    if enabled:
        return b"\x02" + b"\x00" * 11
    stamp = int(((time.time() if now is None else now) + FILETIME_EPOCH_OFFSET) * 10_000_000)
    return b"\x03\x00\x00\x00" + struct.pack("<Q", stamp)


def make_item_id(location: str, sid: str | None, name: str) -> str:
    return f"{location}|{sid or ''}|{name}"


def parse_item_id(item_id: str) -> tuple[str, str | None, str]:
    parts = item_id.split("|", 2)
    if len(parts) != 3 or parts[0] not in LOCATIONS or not parts[2]:
        raise ActionError("bad_params", "unknown startup item id")
    location, sid, name = parts
    if LOCATIONS[location][3] and not sid:
        raise ActionError("bad_params", "startup item id lacks the user SID")
    return location, (sid or None), name


def expand_profile_path(raw: str, profile_dir: str | None) -> str | None:
    """Expand a User Shell Folders value for *that* user (we are SYSTEM, our own %USERPROFILE% is wrong)."""
    if not raw:
        return None
    value = raw
    if profile_dir:
        for var in ("%USERPROFILE%", "%userprofile%"):
            value = value.replace(var, profile_dir)
        value = value.replace("%APPDATA%", os.path.join(profile_dir, "AppData", "Roaming"))
        value = value.replace("%LOCALAPPDATA%", os.path.join(profile_dir, "AppData", "Local"))
    if "%" in value:
        return None
    return value


@dataclass
class UserContext:
    name: str
    sid: str
    startup_dir: Path | None


def resolve_user(reg: Registry, user: str | None, sid_lookup: Callable[[str], str | None] = user_sid) -> UserContext | None:
    if not user:
        return None
    sid = sid_lookup(user)
    if not sid or not reg.key_exists("HKU", sid):
        return None  # hive not loaded
    profile = reg.get("HKLM", f"{PROFILE_LIST}\\{sid}", "ProfileImagePath")
    raw = reg.get("HKU", f"{sid}\\{USER_SHELL_FOLDERS}", "Startup")
    path = expand_profile_path(str(raw), str(profile) if profile else None) if raw else None
    if path is None and profile:
        path = os.path.join(str(profile), r"AppData\Roaming\Microsoft\Windows\Start Menu\Programs\Startup")
    return UserContext(name=user, sid=sid, startup_dir=Path(path) if path else None)


def common_startup_dir(reg: Registry) -> Path:
    raw = reg.get("HKLM", SHELL_FOLDERS_HKLM, "Common Startup")
    if raw:
        return Path(str(raw))
    return Path(os.environ.get("ProgramData", r"C:\ProgramData")) / r"Microsoft\Windows\Start Menu\Programs\StartUp"


def shortcut_command(path: Path) -> str:
    """Target + arguments of a .lnk (WScript.Shell); the path itself for anything else."""
    if path.suffix.lower() != ".lnk":
        return str(path)
    try:
        link = com_dispatch("WScript.Shell").CreateShortcut(str(path))
        target = str(link.TargetPath or "")
        args = str(link.Arguments or "")
        return f'"{target}" {args}'.strip() if target else str(path)
    except Exception:
        return str(path)


def _approved_key(root: str, sid: str | None, sub: str) -> str:
    key = f"{APPROVED}\\{sub}"
    return f"{sid}\\{key}" if root == "HKU" else key


def list_startup(reg: Registry, user: UserContext | None, common_dir: Path) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for location, (root, run_key, sub, per_user) in LOCATIONS.items():
        if per_user and user is None:
            continue
        sid = user.sid if per_user and user else None
        approved = dict(reg.values(root, _approved_key(root, sid, sub)))
        entries: list[tuple[str, str, str]] = []  # (id name, display name, command)
        if run_key is not None:
            path = f"{sid}\\{run_key}" if root == "HKU" else run_key
            for name, value in reg.values(root, path):
                if name:
                    entries.append((name, name, str(value)))
        else:
            folder = user.startup_dir if per_user and user else common_dir
            if folder is not None and folder.is_dir():
                for child in sorted(folder.iterdir()):
                    if child.is_file() and child.name.lower() != "desktop.ini":
                        entries.append((child.name, child.stem, shortcut_command(child)))
        for id_name, display, command in entries:
            item = {
                "id": make_item_id(location, sid, id_name),
                "name": display,
                "command": command,
                "location": location,
                "enabled": approved_enabled(approved.get(id_name)),
            }
            if per_user and user:
                item["user"] = user.name
            items.append(item)
    return items


def set_startup(reg: Registry, item_id: str, enabled: bool, user: UserContext | None, common_dir: Path) -> dict[str, Any]:
    location, sid, name = parse_item_id(item_id)
    root, _run_key, sub, per_user = LOCATIONS[location]
    if per_user and (user is None or user.sid != sid):
        raise ActionError("bad_params", "that item belongs to a user who is not logged on at the console")
    current = {i["id"]: i for i in list_startup(reg, user, common_dir)}
    if item_id not in current:
        raise ActionError("bad_params", "no such startup item")
    reg.set_binary(root, _approved_key(root, sid, sub), name, approved_value(enabled))
    log.warning("startup item %s %s", name, "enabled" if enabled else "disabled")
    updated = {i["id"]: i for i in list_startup(reg, user, common_dir)}
    return updated[item_id]


def _startup_context() -> tuple[UserContext | None, Path]:
    return resolve_user(registry, console_user()), common_startup_dir(registry)


def startup_list_sync() -> dict[str, Any]:
    with com_apartment():
        user, common = _startup_context()
        return {"items": list_startup(registry, user, common)}


def startup_set_sync(item_id: str, enabled: bool) -> dict[str, Any]:
    with com_apartment():
        user, common = _startup_context()
        return set_startup(registry, item_id, enabled, user, common)


async def startup_list(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
    return await asyncio.to_thread(startup_list_sync)


async def startup_set(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
    return await asyncio.to_thread(startup_set_sync, params["id"], params["enabled"])


# --- Screenshot ------------------------------------------------------------------------------------------------


class _SecureDesktop(Exception):
    """The user's helper found the session on a secure desktop (a UAC prompt, the Ctrl+Alt+Del screen)."""


def screenshot_via_session(monitor: int = 1, timeout_s: float = 45.0) -> bytes:
    """Service mode: capture in the user's session through the helper and read back its PNG.

    SYSTEM captures instead, on the session's input desktop (``Winlogon``), when there is no user token (nobody
    signed in: the sign-in screen) or when the user's helper reports a secure desktop (a UAC prompt), which a
    user token can't capture. A plain lock on Windows 11 needs neither: the user's capture shows it."""
    session_id = win_session.active_session_id()  # falls back to the console session
    try:
        return _screenshot_with(
            Path(win_session.temp_dir_for_session_files()), monitor, [],
            lambda argv: win_session.run_in_session(argv, wait=True, timeout_s=timeout_s,
                                                    cwd=win_session.helper_cwd(), session_id=session_id),
        )
    except _SecureDesktop:
        why = "locked or on a secure desktop"
    except ActionError as exc:
        if exc.code != "no_user_session":
            raise
        why = "nobody signed in"
    if session_id is None:
        raise ActionError("failed", "this machine has no console session to capture")
    log.info("%s: capturing session %s as SYSTEM", why, session_id)
    # SYSTEM writes the file, so it goes to the admin-only data dir, not the world-writable hand-off dir.
    out_dir = data_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    return _screenshot_with(
        out_dir, monitor, ["--input-desktop"],
        lambda argv: win_session.run_as_system_in_session(argv, session_id=session_id, wait=True,
                                                          timeout_s=timeout_s, cwd=win_session.helper_cwd()),
    )


def _screenshot_with(out_dir: Path, monitor: int, extra: list[str], run) -> bytes:
    out = out_dir / f"lpve-shot-{uuid.uuid4().hex}.png"
    argv = win_session.helper_command("screenshot", str(out), "--monitor", str(monitor), *extra)
    try:
        rc = run(argv)
        if rc == 3:
            raise ActionError("bad_params", f"no monitor {monitor}")
        if rc == SECURE_DESKTOP and "--input-desktop" not in extra:
            raise _SecureDesktop()
        if rc != 0 or not out.is_file():
            raise ActionError("failed", f"screenshot helper failed (exit code {rc})")
        return out.read_bytes()
    finally:
        with contextlib.suppress(OSError):
            out.unlink()


def make_screenshot(runtime: Runtime):
    async def screenshot(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
        if runtime.foreground:
            png = await asyncio.to_thread(shots.capture_png, params.get("monitor", 1))
        else:
            png = await asyncio.to_thread(screenshot_via_session, params.get("monitor", 1))
        return shots.to_result(png)

    return screenshot


# --- Popup message with acknowledgement (message.show) ---------------------------------------------------------


def _message_show_sync(runtime: Runtime, params: dict[str, Any]) -> dict[str, Any]:
    shown = hostinfo.now_iso()
    buttons = params["buttons"]
    timeout_s = params["timeout_s"]
    if runtime.foreground:
        # We already run in the user's session: show the box directly.
        code = winmsg.show_message(params["title"], params["body"], buttons, timeout_s)
    else:
        argv = win_session.helper_command(
            "message", "--title", params["title"], "--body", params["body"],
            "--buttons", "yesno" if buttons == ["yes", "no"] else "ok", "--timeout", str(timeout_s),
        )
        # Give the helper the popup's own timeout plus slack; 0 (no timeout) waits up to a day.
        code = win_session.run_in_session(argv, wait=True, timeout_s=(timeout_s or 86400) + 30,
                                          cwd=win_session.helper_cwd())
    return {"response": winmsg.response_for(code or 0), "code": code,
            "shown_at": shown, "answered_at": hostinfo.now_iso()}


def make_message_show(runtime: Runtime):
    async def message_show(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
        return await asyncio.to_thread(_message_show_sync, runtime, params)

    return message_show


# --- AnyDesk ---------------------------------------------------------------------------------------------------

ANYDESK_URL = "https://download.anydesk.com/AnyDesk.exe"
ANYDESK_SIGNERS = ("anydesk software gmbh", "philandro software gmbh")


def anydesk_candidates() -> list[Path]:
    pf86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    pf = os.environ.get("ProgramFiles", r"C:\Program Files")
    return [
        Path(pf86) / "AnyDesk" / "AnyDesk.exe",
        Path(pf) / "AnyDesk" / "AnyDesk.exe",
        data_dir() / "bin" / "AnyDesk.exe",
    ]


def find_anydesk(candidates: list[Path] | None = None) -> Path | None:
    for cand in candidates or anydesk_candidates():
        if cand.is_file():
            return cand
    return None


def signer_ok(status: str, subject: str) -> bool:
    subject = subject.lower()
    return status == "Valid" and any(f"cn={s}" in subject or f'cn="{s}' in subject for s in ANYDESK_SIGNERS)


def authenticode(path: Path) -> tuple[str, str]:
    """(Status, signer subject) from Get-AuthenticodeSignature."""
    literal = str(path).replace("'", "''")
    script = (
        f"$s = Get-AuthenticodeSignature -LiteralPath '{literal}'; "
        "\"$($s.Status)`n$($s.SignerCertificate.Subject)\""
    )
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    proc = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    lines = (proc.stdout or "").strip().splitlines()
    return (lines[0].strip() if lines else ""), (lines[1].strip() if len(lines) > 1 else "")


def download_anydesk(dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".download")
    req = urllib.request.Request(ANYDESK_URL, headers={"User-Agent": "lpve-agent"})
    with urllib.request.urlopen(req, timeout=120) as resp, open(tmp, "wb") as fh:
        remaining = 100 * 1024 * 1024
        while True:
            chunk = resp.read(1 << 16)
            if not chunk:
                break
            remaining -= len(chunk)
            if remaining < 0:
                raise ActionError("failed", "AnyDesk download is unexpectedly large")
            fh.write(chunk)
    status, subject = authenticode(tmp)
    if not signer_ok(status, subject):
        tmp.unlink(missing_ok=True)
        raise ActionError("failed", f"AnyDesk download failed the signature check ({status or 'unknown'})")
    os.replace(tmp, dest)
    return dest


def install_anydesk(installer: Path) -> None:
    """Silent install to Program Files (x86); needs admin (the service is LocalSystem)."""
    target = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "AnyDesk"
    proc = subprocess.run(
        [str(installer), "--install", str(target), "--start-with-win", "--create-shortcuts", "--silent"],
        capture_output=True,
        timeout=300,
        check=False,
    )
    if proc.returncode != 0:
        log.warning("AnyDesk silent install exited %s; using the portable copy", proc.returncode)


def launch_anydesk(path: Path, foreground: bool) -> None:
    if foreground:
        subprocess.Popen([str(path)], close_fds=True, creationflags=subprocess.DETACHED_PROCESS)
    else:
        win_session.run_in_session([str(path)], wait=False)


def anydesk_launch_sync(install: bool, foreground: bool, ctx: JobContext | None = None) -> dict[str, Any]:
    path = find_anydesk()
    if path is None:
        if not install:
            raise ActionError("not_installed", "AnyDesk is not installed")
        if not foreground and win_session.active_session_id() is None:
            raise ActionError("no_user_session", "no user is logged on at the console")
        if ctx:
            ctx.emit("progress", "Downloading AnyDesk\n")
        downloaded = download_anydesk(data_dir() / "bin" / "AnyDesk.exe")
        if not foreground:
            if ctx:
                ctx.emit("progress", "Installing AnyDesk\n")
            install_anydesk(downloaded)
        path = find_anydesk() or downloaded
    launch_anydesk(path, foreground)
    log.info("AnyDesk launched")
    return {"launched": True}


def make_anydesk(runtime: Runtime):
    async def anydesk_launch(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
        return await asyncio.to_thread(anydesk_launch_sync, params["install"], runtime.foreground, ctx)

    return anydesk_launch


# --- sysinfo extras -------------------------------------------------------------------------------------------


def oem_codepage() -> str:
    try:
        import ctypes

        return f"cp{ctypes.windll.kernel32.GetOEMCP()}"
    except Exception:
        return "utf-8"


def systeminfo_text(timeout_s: float = 90) -> str | None:
    try:
        proc = subprocess.run(
            ["systeminfo"],
            capture_output=True,
            timeout=timeout_s,
            check=False,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    return proc.stdout.decode(oem_codepage(), errors="replace").strip()


def sysinfo_extra() -> dict[str, Any]:
    raw = systeminfo_text()
    return {"raw": raw} if raw else {}
