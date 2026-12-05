"""Windows: the active console session and running processes in it (contract §2.4).

The service runs as LocalSystem in session 0, which has no desktop. To capture the screen or start AnyDesk it
starts a process in the active console session with the logged-on user's token:
``WTSGetActiveConsoleSessionId`` -> ``WTSQueryUserToken`` -> ``CreateProcessAsUser``.
``WTSQueryUserToken`` needs SeTcbPrivilege, i.e. LocalSystem.
With nobody signed in there is no user token. A screenshot then runs as SYSTEM in the console session, on the
sign-in screen's ``Winlogon`` desktop (``run_as_system_in_session``).
"""

from __future__ import annotations

import logging
import os
import subprocess
import sys
from pathlib import Path

from .protocol import ActionError

log = logging.getLogger(__name__)

NO_SESSION = 0xFFFFFFFF


def active_session_id() -> int | None:
    """The interactive session with a logged-on user: the physical console if someone is on it, otherwise the
    first Active session with a user (so RDP sessions count, which is how most VMs are used)."""
    import win32ts

    console = win32ts.WTSGetActiveConsoleSessionId()
    console = None if console in (NO_SESSION, -1) else int(console)
    with_user: list[int] = []
    try:
        sessions = win32ts.WTSEnumerateSessions(win32ts.WTS_CURRENT_SERVER_HANDLE)
    except Exception:
        sessions = []
    for s in sessions:
        sid = int(s.get("SessionId", -1))
        if s.get("State") == win32ts.WTSActive and session_user(sid):
            with_user.append(sid)
    if console is not None and console in with_user:
        return console
    if with_user:
        return with_user[0]
    # Fall back to the console session even without a confirmed user (matches the old behaviour).
    return console


def user_sessions() -> dict[int, str]:
    """Every Active session with a logged-on user (console and RDP): ``{session id: "DOMAIN\\user"}``.
    Session 0 (services) never has an interactive user."""
    import win32ts

    try:
        sessions = win32ts.WTSEnumerateSessions(win32ts.WTS_CURRENT_SERVER_HANDLE)
    except Exception:
        return {}
    out: dict[int, str] = {}
    for s in sessions:
        sid = int(s.get("SessionId", -1))
        if sid <= 0 or s.get("State") != win32ts.WTSActive:
            continue
        user = session_user(sid)
        if user:
            out[sid] = user
    return out


def current_session_id() -> int:
    """The session this process runs in."""
    import win32api
    import win32ts

    return int(win32ts.ProcessIdToSessionId(win32api.GetCurrentProcessId()))


def session_user(session_id: int) -> str | None:
    import win32ts

    try:
        user = win32ts.WTSQuerySessionInformation(win32ts.WTS_CURRENT_SERVER_HANDLE, session_id, win32ts.WTSUserName)
        domain = win32ts.WTSQuerySessionInformation(
            win32ts.WTS_CURRENT_SERVER_HANDLE, session_id, win32ts.WTSDomainName
        )
    except Exception:
        return None
    if not user:
        return None
    return f"{domain}\\{user}" if domain else str(user)


def console_user() -> str | None:
    """``DOMAIN\\user`` of the active console session, or None if nobody is logged on there."""
    sid = active_session_id()
    if sid is None:
        return None
    return session_user(sid)


def helper_python() -> str:
    """A python.exe (pythonw.exe: no console window) for helpers; the service host is pythonservice.exe."""
    exe = Path(sys.executable)
    candidates = []
    if exe.name.lower().startswith("pythonservice"):
        root = Path(sys.exec_prefix)
        candidates += [root / "Scripts" / "pythonw.exe", root / "Scripts" / "python.exe", root / "pythonw.exe"]
    candidates += [exe.with_name("pythonw.exe"), exe]
    for cand in candidates:
        if cand.is_file():
            return str(cand)
    return str(exe)


def package_parent() -> str:
    """Directory that contains the ``lpve_agent`` package (helpers run ``-m lpve_agent.session_helper`` from it)."""
    return str(Path(__file__).resolve().parent.parent)


def helper_command(*args: str) -> list[str]:
    """argv for the session helper: ``lpve-agent.exe session-helper …`` in the exe build (no Python on the
    machine), else ``pythonw -m lpve_agent.session_helper …``."""
    if getattr(sys, "frozen", False):
        return [sys.executable, "session-helper", *args]
    return [helper_python(), "-m", "lpve_agent.session_helper", *args]


def agent_command(*args: str) -> list[str]:
    """argv for an agent sub-command in a user session (the tray): ``lpve-agent.exe tray`` in the exe build, else
    ``pythonw -m lpve_agent tray`` (no console window)."""
    if getattr(sys, "frozen", False):
        return [sys.executable, *args]
    return [helper_python(), "-m", "lpve_agent", *args]


def helper_cwd() -> str:
    """Working directory for the helper: the exe's folder, or the one that holds the package."""
    if getattr(sys, "frozen", False):
        return str(Path(sys.executable).resolve().parent)
    return package_parent()


def run_in_session(
    argv: list[str], *, wait: bool, timeout_s: float = 60.0, cwd: str | None = None, session_id: int | None = None
) -> int | None:
    """Start ``argv`` in a user session (default: the active one) as its user. Returns the exit code if ``wait``."""
    import pywintypes
    import win32profile
    import win32ts

    if session_id is None:
        session_id = active_session_id()
    if session_id is None:
        raise ActionError("no_user_session", "no user is logged on at the console")
    try:
        token = win32ts.WTSQueryUserToken(session_id)
    except pywintypes.error as exc:
        # 1008 (no token): nobody logged on; 1314: we're not LocalSystem.
        if exc.winerror == 1314:
            raise ActionError("failed", "the agent must run as the service (LocalSystem) for this") from None
        raise ActionError("no_user_session", f"no user token for session {session_id}") from None
    try:
        try:
            env = win32profile.CreateEnvironmentBlock(token, False)
        except pywintypes.error:
            env = None
        return _start_with_token(token, argv, session_id=session_id, desktop="winsta0\\default", env=env,
                                 wait=wait, timeout_s=timeout_s, cwd=cwd)
    finally:
        token.Close()


def run_as_system_in_session(
    argv: list[str], *, session_id: int, wait: bool, timeout_s: float = 60.0, cwd: str | None = None,
    desktop: str = "winsta0\\Winlogon",
) -> int | None:
    """Start ``argv`` as LocalSystem in an interactive session. This is for when nobody is signed in there
    (the sign-in screen), so there is no user token to borrow.

    It duplicates the service's own token and moves the copy into ``session_id`` (``SetTokenInformation(
    TokenSessionId)``, which needs SeTcbPrivilege, so LocalSystem). The sign-in screen lives on the
    ``Winlogon`` desktop, which only SYSTEM can open. Keep it to short helpers that open no windows: a SYSTEM
    process on an interactive desktop must never take input from the user."""
    import pywintypes
    import win32api
    import win32con
    import win32security

    try:
        own = win32security.OpenProcessToken(
            win32api.GetCurrentProcess(),
            win32security.TOKEN_DUPLICATE | win32security.TOKEN_QUERY | win32security.TOKEN_ADJUST_PRIVILEGES,
        )
    except pywintypes.error as exc:
        raise ActionError("failed", f"cannot open the agent's own token ({exc.winerror})") from None
    token = None
    try:
        tcb = win32security.LookupPrivilegeValue(None, win32security.SE_TCB_NAME)
        win32security.AdjustTokenPrivileges(own, False, [(tcb, win32security.SE_PRIVILEGE_ENABLED)])
        token = win32security.DuplicateTokenEx(
            own, win32security.SecurityImpersonation, win32con.MAXIMUM_ALLOWED, win32security.TokenPrimary, None
        )
        win32security.SetTokenInformation(token, win32security.TokenSessionId, int(session_id))
    except pywintypes.error as exc:
        if token is not None:
            token.Close()
        own.Close()
        if exc.winerror == 1314:  # ERROR_PRIVILEGE_NOT_HELD: not LocalSystem
            raise ActionError("failed", "the agent must run as the service (LocalSystem) for this") from None
        raise ActionError("failed", f"cannot prepare a token for session {session_id} ({exc.winerror})") from None
    own.Close()
    try:
        return _start_with_token(token, argv, session_id=session_id, desktop=desktop, env=None,
                                 wait=wait, timeout_s=timeout_s, cwd=cwd)
    finally:
        token.Close()


def _start_with_token(
    token, argv: list[str], *, session_id: int, desktop: str, env, wait: bool, timeout_s: float, cwd: str | None
) -> int | None:
    import win32con
    import win32event
    import win32process

    process = thread = None
    try:
        startup = win32process.STARTUPINFO()
        startup.lpDesktop = desktop
        flags = win32process.CREATE_UNICODE_ENVIRONMENT | win32process.CREATE_NO_WINDOW
        cmdline = subprocess.list2cmdline(argv)
        process, thread, pid, _tid = win32process.CreateProcessAsUser(
            token, None, cmdline, None, None, False, flags, env, cwd, startup
        )
        log.info("started pid %s in session %s (%s)", pid, session_id, desktop)
        if not wait:
            return None
        rc = win32event.WaitForSingleObject(process, int(timeout_s * 1000))
        if rc == win32con.WAIT_TIMEOUT:
            win32process.TerminateProcess(process, 1)
            raise ActionError("timeout", "session helper did not finish in time")
        return int(win32process.GetExitCodeProcess(process))
    finally:
        for handle in (thread, process):
            if handle is not None:
                handle.Close()


def temp_dir_for_session_files() -> str:
    """A world-accessible hand-off dir: the non-elevated session helper writes here, SYSTEM reads and deletes.
    (``C:\\Windows\\Temp`` is not writable by a standard-user token, which is what an RDP session often has.)"""
    from .config import shared_dir

    d = shared_dir()
    try:
        d.mkdir(parents=True, exist_ok=True)
    except OSError:
        return os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "Temp")
    return str(d)


# --- remote desktop: the session detector (agent 2.6.0, design §6.3 / §16.4.3) ----------------------------------

WTS_SESSION_INFO_EX = 25  # WTS_INFO_CLASS.WTSSessionInfoEx (pywin32 can't decode it: ctypes)


def _session_flags(session_id: int) -> int | None:
    """``WTSINFOEX_LEVEL1.SessionFlags`` (lock state), or None when it can't be read.

    Layout (x64 and x86 alike): DWORD Level @0, the union is 8-byte aligned (it holds LARGE_INTEGERs), so
    SessionId @8, SessionState @12, SessionFlags @16."""
    import ctypes
    from ctypes import wintypes

    try:
        wtsapi = ctypes.WinDLL("wtsapi32", use_last_error=True)
        query = wtsapi.WTSQuerySessionInformationW
        query.argtypes = [
            wintypes.HANDLE,
            wintypes.DWORD,
            ctypes.c_int,
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(wintypes.DWORD),
        ]
        query.restype = wintypes.BOOL
        wtsapi.WTSFreeMemory.argtypes = [ctypes.c_void_p]
        wtsapi.WTSFreeMemory.restype = None
    except (OSError, AttributeError):
        return None
    buf = ctypes.c_void_p()
    size = wintypes.DWORD()
    if not query(None, session_id, WTS_SESSION_INFO_EX, ctypes.byref(buf), ctypes.byref(size)):
        return None
    try:
        if not buf.value or size.value < 20:
            return None
        level = ctypes.c_uint32.from_address(buf.value).value
        sid = ctypes.c_uint32.from_address(buf.value + 8).value
        if level != 1 or sid != session_id:
            return None
        return int(ctypes.c_int32.from_address(buf.value + 16).value)
    finally:
        wtsapi.WTSFreeMemory(buf)


def rdp_sessions() -> list[dict]:
    """Every signed-in session (id > 0 with a user) as the §16.4.3 Session object: state (active /
    disconnected / other), protocol (console / rdp / other), client name and address, lock state, ``ours``.

    The console session in state Connected with no user is the sign-in screen: nobody is signed in there, so it
    isn't listed. Enumeration failure raises (the tunnel's recheck then refuses); a field that can't be read is
    None. Read-only."""
    import win32ts

    from .rdp_pure import session_from_raw

    handle = win32ts.WTS_CURRENT_SERVER_HANDLE

    def query(sid: int, info: int):
        try:
            return win32ts.WTSQuerySessionInformation(handle, sid, info)
        except Exception:
            return None

    out: list[dict] = []
    for s in win32ts.WTSEnumerateSessions(handle):
        sid = int(s.get("SessionId", -1))
        if sid <= 0:
            continue
        user = query(sid, win32ts.WTSUserName)
        if not user:
            continue
        session = session_from_raw(
            {
                "id": sid,
                "state": s.get("State"),
                "user": user,
                "domain": query(sid, win32ts.WTSDomainName),
                "protocol": query(sid, win32ts.WTSClientProtocolType),
                "client_name": query(sid, win32ts.WTSClientName),
                "client_address": query(sid, win32ts.WTSClientAddress),
                "flags": _session_flags(sid),
            }
        )
        if session is not None:
            out.append(session)
    return out
