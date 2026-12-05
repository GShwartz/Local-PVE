"""Service side of the Windows tray icon (``lpve-agent.exe tray``, ``tray.py``).

The service runs as LocalSystem in session 0, which has no desktop, so the icon is a separate per-user process. Once
a second this manager:
  - rewrites the **status file** the trays read (every ``STATUS_INTERVAL_S``, or at once when something changed);
  - picks up **requests** the trays leave ("check" / "update") and answers them in the status file. "update" runs
    only when the server allows it (``tray.allow_update`` in the pushed config, Settings -> Agents; off by default):
    the tray is never trusted for that. Every tray-started update that runs, fails or is refused is reported to the
    backend as an ``event`` (``events.py``) and lands in the audit log with the Windows user who asked;
  - every ``SUPERVISE_INTERVAL_S``, starts a tray in every Active user session (console and RDP) that has no live
    heartbeat, through WTS like the screenshot watcher (``win_session.run_in_session``). Polling covers logon,
    unlock, RDP connect and a crashed tray alike, without session-change notifications.
On stop it writes ``state: "stopped"``, and the trays quit. After an update the new service has another version; the
old trays see that, quit, and this manager starts the new exe's tray.

Everything that touches Windows is injectable, so the tests run it with fakes.
"""

from __future__ import annotations

import asyncio
import logging
import os
import stat
import sys
import time
from pathlib import Path
from typing import Any, Callable

from . import __version__, events as E, tray_shared as T
from .config import data_dir, default_log_path, shared_dir
from .protocol import ActionError
from .runtime import PACKAGING, Runtime, running_exe

log = logging.getLogger(__name__)

IS_WINDOWS = sys.platform == "win32"
TICK_S = 1.0
RESTART_DELAY_S = 1.0
EVENT_ACK_WAIT_S = 3.0  # before restarting after an update: give the "updated" event a moment to reach the backend
SUPERVISE_INTERVAL_S = 5.0
AUTHENTICATED_USERS_SID = "S-1-5-11"
FILE_ATTRIBUTE_REPARSE_POINT = 0x400


def grant_read_to_users(path: Path) -> None:
    """Add a read ACE for Authenticated Users to one file in the admin-only data dir. Users can open it by its full
    path (bypass traverse checking) but can't list, change or replace anything around it."""
    import ntsecuritycon as con
    import win32security

    sd = win32security.GetFileSecurity(str(path), win32security.DACL_SECURITY_INFORMATION)
    dacl = sd.GetSecurityDescriptorDacl() or win32security.ACL()
    sid = win32security.ConvertStringSidToSid(AUTHENTICATED_USERS_SID)
    dacl.AddAccessAllowedAce(win32security.ACL_REVISION, con.FILE_GENERIC_READ, sid)
    sd.SetSecurityDescriptorDacl(1, dacl, 0)
    win32security.SetFileSecurity(str(path), win32security.DACL_SECURITY_INFORMATION, sd)


def file_owner(path: Path) -> str | None:
    """``DOMAIN\\user`` owning ``path`` (Windows): who really wrote a request file, whatever session it names."""
    if not IS_WINDOWS:
        return None
    import win32security

    try:
        sd = win32security.GetFileSecurity(str(path), win32security.OWNER_SECURITY_INFORMATION)
        name, domain, _type = win32security.LookupAccountSid(None, sd.GetSecurityDescriptorOwner())
    except Exception:
        return None
    return f"{domain}\\{name}" if domain else name


def _is_reparse(path: Path) -> bool:
    try:
        st = os.lstat(path)
    except OSError:
        return False
    attrs = getattr(st, "st_file_attributes", 0)
    return bool(attrs & FILE_ATTRIBUTE_REPARSE_POINT) or stat.S_ISLNK(st.st_mode)


class TrayManager:
    def __init__(
        self,
        conn: Any,
        runtime: Runtime,
        *,
        status_file: Path | None = None,
        shared: Path | None = None,
        sessions: Callable[[], dict[int, str]] | None = None,
        launch: Callable[[int], None] | None = None,
        kill_stale: Callable[[int, int], None] | None = None,
        fetch_info: Callable[[], dict[str, Any]] | None = None,
        apply_update: Callable[[dict[str, str]], None] | None = None,
        restart: Callable[[], None] | None = None,
        grant: Callable[[Path], None] | None = None,
        clock: Callable[[], float] = time.time,
        packaging: str = PACKAGING,
        allowed: Callable[[], bool] | None = None,
        report: Callable[[dict[str, Any]], None] | None = None,
        owner_of: Callable[[Path], str | None] | None = None,
    ) -> None:
        self.conn = conn
        self.runtime = runtime
        self.status_file = status_file or T.status_path(data_dir())
        self.shared = shared or shared_dir()
        self._sessions = sessions or self._wts_sessions
        self._launch = launch or self._wts_launch
        self._kill_stale = kill_stale or kill_tray_process
        self._fetch_info = fetch_info or self._fetch_package_info
        self._apply_update = apply_update or self._apply
        self._restart = restart
        self._grant = grant if grant is not None else (grant_read_to_users if IS_WINDOWS else (lambda p: None))
        self.clock = clock
        self.packaging = packaging
        # The server's tray.allow_update (pushed with the config; agent.py keeps it on the connection). Fail closed.
        self._allowed = allowed or (lambda: getattr(conn, "tray_allow_update", False) is True)
        self._report = report if report is not None else getattr(conn, "report_event", None)
        self._owner_of = owner_of or file_owner
        self._sessions_seen: dict[int, str] = {}
        self._last_refused_event = float("-inf")
        self._refused_suppressed = 0
        self.planner = T.TrayPlanner()
        self.replies: dict[str, dict[str, Any]] = {}
        self._last_written: tuple[Any, ...] | None = None
        self._last_write_ts = 0.0
        self._last_supervise = float("-inf")
        self._last_check: tuple[float, dict[str, Any]] | None = None
        self._last_update_ts = float("-inf")
        self._updating = False
        self._task: asyncio.Task[None] | None = None
        self._jobs: set[asyncio.Task[None]] = set()

    # ── lifecycle ──
    def start(self) -> None:
        self._init_status_file()
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run())

    def stop(self) -> None:
        """Say "stopped" (the trays quit) and stop supervising."""
        if self._task is not None:
            self._task.cancel()
        for job in list(self._jobs):
            job.cancel()
        self.write_status(state="stopped", force=True)

    async def _run(self) -> None:
        while True:
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("tray manager tick failed")
            await asyncio.sleep(TICK_S)

    async def tick(self) -> None:
        now = self.clock()
        for req in self.collect_requests():
            self._spawn(self.handle_request(req))
        self.write_status()
        if now - self._last_supervise >= SUPERVISE_INTERVAL_S:
            self._last_supervise = now
            await asyncio.to_thread(self.supervise)

    def _spawn(self, coro) -> None:
        task = asyncio.create_task(coro)
        self._jobs.add(task)
        task.add_done_callback(self._jobs.discard)

    # ── status file ──
    def _init_status_file(self) -> None:
        """Start from a fresh file so its ACL is the one we set (data dir: admin-only, plus users may read it)."""
        try:
            self.status_file.parent.mkdir(parents=True, exist_ok=True)
            self.status_file.unlink(missing_ok=True)
            self.status_file.write_text("{}", encoding="utf-8")
            self._grant(self.status_file)
        except Exception as exc:
            log.warning("tray status file %s: %s", self.status_file, exc)

    def status(self, state: str = "running") -> dict[str, Any]:
        cfg = self.runtime.config
        conn = self.conn
        return T.build_status(
            version=__version__,
            agent_id=cfg.agent_id,
            agent_name=getattr(conn, "agent_name", None),
            server_url=cfg.server_url,
            connected=bool(getattr(conn, "connected", None) and conn.connected.is_set()),
            connected_since=getattr(conn, "connected_since", None),
            last_error=getattr(conn, "last_error", None),
            packaging=self.packaging,
            can_update=self.runtime.can_self_update,
            log_path=str(default_log_path()),
            replies=self.replies,
            state=state,
            update_allowed=self.update_allowed(),
            now=self.clock(),
        )

    def update_allowed(self) -> bool:
        try:
            return bool(self._allowed())
        except Exception:
            return False

    def write_status(self, *, state: str = "running", force: bool = False) -> None:
        data = self.status(state)
        key = tuple((k, repr(v)) for k, v in data.items() if k != "ts")
        now = self.clock()
        if not force and key == self._last_written and now - self._last_write_ts < T.STATUS_INTERVAL_S:
            return
        try:
            # In place, not tmp + replace: the file keeps the read ACE it got at start. A tray reading mid-write
            # gets broken JSON and simply tries again at its next tick.
            import json

            with open(self.status_file, "w", encoding="utf-8") as fh:
                fh.write(json.dumps(data))
        except OSError as exc:
            log.debug("tray status not written: %s", exc)
            return
        self._last_written, self._last_write_ts = key, now

    # ── requests ──
    def collect_requests(self) -> list[dict[str, Any]]:
        out = []
        try:
            names = [p for p in self.shared.glob(f"{T.REQUEST_PREFIX}*.json")]
        except OSError:
            return out
        for path in names:
            if _is_reparse(path):
                req = None  # never follow a link someone planted in the shared folder
            else:
                req = T.parse_request(T.read_json(path, T.REQUEST_MAX_BYTES))
                if req is not None:
                    # For the audit: the session the file names, and who really wrote it (the file's owner).
                    req["session"] = T.request_session(path)
                    try:
                        req["owner"] = self._owner_of(path)
                    except Exception:
                        req["owner"] = None
            try:
                path.unlink()
            except OSError:
                pass
            if req is not None:
                out.append(req)
        return out

    def _answer(self, rid: str, r: dict[str, Any]) -> None:
        self.replies[rid] = r
        self.replies = T.trim_replies(self.replies)
        self.write_status(force=True)

    async def handle_request(self, req: dict[str, Any]) -> None:
        rid, action = req["id"], req["action"]
        log.info("tray request: %s", action)
        if action == "check":
            self._answer(rid, await self.check())
        elif action == "update":
            self._answer(rid, await self.start_update(req))

    def _target(self, info: dict[str, Any]) -> dict[str, str] | None:
        return T.pick_update(info, self.packaging)

    async def check(self) -> dict[str, Any]:
        now = self.clock()
        if self._updating:
            return T.reply("check", "busy", current=__version__, now=now)
        if self._last_check is not None and now - self._last_check[0] < T.CHECK_CACHE_S:
            cached = dict(self._last_check[1], ts=now)
            if cached.get("state") == "available":
                cached.update(self._offer())  # the policy may have changed since
            return cached
        r, _target = await self._ask_server(now)
        self._last_check = (now, r)
        return r

    async def _ask_server(self, now: float) -> tuple[dict[str, Any], dict[str, str] | None]:
        """(the "check" reply, the build to update to when it is newer)."""
        try:
            info = await asyncio.to_thread(self._fetch_info)
        except ActionError as exc:
            return T.reply("check", "error", current=__version__, message=exc.message, now=now), None
        except Exception as exc:  # network etc.
            return T.reply("check", "error", current=__version__, message=str(exc) or type(exc).__name__,
                           now=now), None
        r = self._compare(info, now)
        return r, (self._target(info) if r["state"] == "available" else None)

    def _compare(self, info: dict[str, Any], now: float) -> dict[str, Any]:
        from .update import is_newer

        target = self._target(info)
        if target is None:
            what = "lpve-agent.exe" if self.packaging == "exe" else "agent package"
            return T.reply("check", "unavailable", current=__version__, now=now,
                           message=f"The server has no {what} build to update from.")
        try:
            newer = is_newer(target["version"])
        except ActionError:
            return T.reply("check", "error", current=__version__, now=now,
                           message=f"the server reports a bad version '{target['version']}'")
        if not newer:
            return T.reply("check", "up_to_date", current=__version__, latest=target["version"], now=now)
        return T.reply("check", "available", current=__version__, latest=target["version"], now=now,
                       **self._offer())

    def _offer(self) -> dict[str, bool]:
        """Whether the tray may offer "Update now": the server allows it and this install can update itself."""
        allowed = self.update_allowed()
        return {"can_update": bool(allowed and self.runtime.can_self_update), "allowed": allowed}

    # ── who asked (for the audit) ──
    async def _who(self, req: dict[str, Any]) -> dict[str, Any]:
        sid = req.get("session")
        user = self._sessions_seen.get(sid) if isinstance(sid, int) else None
        if user is None and isinstance(sid, int):
            try:
                user = (await asyncio.to_thread(self._sessions)).get(sid)
            except Exception:
                user = None
        return {"session_id": sid if isinstance(sid, int) else None, "session_user": user,
                "requested_by": req.get("owner")}

    def _event(self, outcome: str, who: dict[str, Any], *, to_version: str | None, message: str | None = None,
               suppressed: int = 0) -> dict[str, Any] | None:
        """Report a tray-started update to the backend (queued until acked). Returns the event, or None."""
        if self._report is None:
            return None
        event = E.tray_update_event(outcome, from_version=__version__, to_version=to_version, message=message,
                                    suppressed=suppressed, now=self.clock(), **who)
        try:
            self._report(event)
        except Exception as exc:
            log.warning("could not report the tray update event: %s", exc)
            return None
        return event

    async def start_update(self, req: dict[str, Any] | None = None) -> dict[str, Any]:
        """Re-check with the server (never trust the tray for what to install), then update in the background.
        Refused unless the server allows tray updates for this agent (the tray is never trusted for that either)."""
        now = self.clock()
        req = req or {}
        if not self.update_allowed():
            log.warning("tray asked for an update, but tray updates are turned off for this agent")
            self._refused(await self._who(req), now)
            return T.reply("update", "refused", current=__version__, now=now, allowed=False,
                           message=T.NOT_ALLOWED_TEXT)
        if self._updating:
            return T.reply("update", "busy", current=__version__, now=now)
        if not self.runtime.can_self_update:
            return T.reply("update", "error", current=__version__, now=now,
                           message="this installation can't update itself")
        if now - self._last_update_ts < T.UPDATE_MIN_INTERVAL_S:
            return T.reply("update", "error", current=__version__, now=now,
                           message="an update was tried a few minutes ago; try again later")
        checked, target = await self._ask_server(now)
        self._last_check = (now, checked)
        if target is None:
            return dict(checked, action="update")
        self._updating = True
        self._last_update_ts = now
        self._spawn(self._do_update(target, await self._who(req)))
        return T.reply("update", "updating", current=__version__, latest=target["version"], now=now)

    def _refused(self, who: dict[str, Any], now: float) -> None:
        """One "refused" event a minute at most; the ones in between are counted in the next one."""
        if now - self._last_refused_event < T.REFUSED_EVENT_MIN_INTERVAL_S:
            self._refused_suppressed += 1
            return
        self._last_refused_event = now
        suppressed, self._refused_suppressed = self._refused_suppressed, 0
        self._event("refused", who, to_version=None, message="tray updates are turned off for this agent",
                    suppressed=suppressed)

    async def _do_update(self, target: dict[str, str], who: dict[str, Any] | None = None) -> None:
        who = who or {"session_id": None, "session_user": None, "requested_by": None}
        log.warning("tray asked for an update to %s (session %s, %s)", target["version"], who.get("session_id"),
                    who.get("session_user") or who.get("requested_by") or "unknown user")
        try:
            await asyncio.to_thread(self._apply_update, target)
        except Exception as exc:
            message = exc.message if isinstance(exc, ActionError) else str(exc)
            log.warning("tray-started update failed: %s", message)
            self._event("failed", who, to_version=target["version"], message=message)
            self._updating = False
            self._last_check = None
            # The tray shows the last reply for its request; this one has no request id, so post it as a notice.
            self._answer(f"update-failed-{int(self.clock())}",
                         T.reply("update", "error", current=__version__, message=message, now=self.clock()))
            return
        log.warning("updated to %s from the tray; restarting", target["version"])
        event = self._event("updated", who, to_version=target["version"])
        wait = getattr(self.conn, "wait_event_acked", None)
        if event is not None and wait is not None:
            # It is on disk already (the new version sends it if this one can't); a short wait usually saves that.
            try:
                await wait(event["event_id"], EVENT_ACK_WAIT_S)
            except Exception:
                pass
        restart = self._restart
        if restart is None:
            from .update import restart_service as restart
        asyncio.get_running_loop().call_later(RESTART_DELAY_S, restart)

    # The real implementations ────────────────────────────────────────────────────────────────────────────────
    def _fetch_package_info(self) -> dict[str, Any]:
        from .update import fetch_package_info

        return fetch_package_info(self.runtime.config)

    def _apply(self, target: dict[str, str]) -> None:
        from . import update

        exe = running_exe()
        if exe is not None:
            update.apply_exe_update(self.runtime.config, exe, target)
        elif self.runtime.layout is not None:
            update.apply_update(self.runtime.config, self.runtime.layout, target)
        else:
            raise ActionError("not_supported", "self-update needs the installed service")

    # ── sessions ──
    def supervise(self) -> None:
        """(thread) Start a tray where one is missing."""
        now = self.clock()
        try:
            sessions = self._sessions()
        except Exception as exc:
            log.debug("session list failed: %s", exc)
            return
        self._sessions_seen = dict(sessions)
        fresh: set[int] = set()
        for sid in sessions:
            beat = T.read_json(T.alive_path(self.shared, sid), 4096)
            if T.heartbeat_fresh(beat, now):
                fresh.add(sid)
            elif beat and beat.get("exiting"):
                self.planner.forget(sid)  # quit on purpose (new version): relaunch now
                try:
                    T.alive_path(self.shared, sid).unlink()
                except OSError:
                    pass
            elif beat and isinstance(beat.get("pid"), int):
                try:
                    self._kill_stale(int(beat["pid"]), sid)  # hung: it holds the per-session mutex
                except Exception as exc:
                    log.debug("could not end a stale tray: %s", exc)
        for sid in self.planner.plan(set(sessions), fresh, now):
            try:
                self._launch(sid)
                log.info("tray started in session %s (%s)", sid, sessions.get(sid))
            except Exception as exc:
                log.warning("could not start the tray in session %s: %s", sid, exc)
        exe = running_exe()
        if exe is not None:
            from .update import cleanup_old_exe

            cleanup_old_exe(exe)  # old trays held the replaced exe open; once they quit it can go

    @staticmethod
    def _wts_sessions() -> dict[int, str]:
        from . import win_session

        return win_session.user_sessions()

    @staticmethod
    def _wts_launch(session_id: int) -> None:
        from . import win_session

        win_session.run_in_session(win_session.agent_command("tray"), wait=False, cwd=win_session.helper_cwd(),
                                   session_id=session_id)


# ── tray processes (also used by install/uninstall, which must not leave a tray holding the exe open) ──
def is_tray_cmdline(cmdline: list[str]) -> bool:
    """``…\\lpve-agent.exe tray`` or ``python(w) -m lpve_agent tray``."""
    if not cmdline:
        return False
    args = [a.lower() for a in cmdline]
    exe = os.path.basename(args[0])
    if exe == "lpve-agent.exe" and len(args) >= 2 and args[1] == "tray":
        return True
    if "lpve_agent" in args:
        i = args.index("lpve_agent")
        return args[i + 1:i + 2] == ["tray"]
    return False


def tray_processes() -> list[Any]:
    import psutil

    found = []
    for proc in psutil.process_iter(["pid", "cmdline"]):
        try:
            if is_tray_cmdline(proc.info.get("cmdline") or []):
                found.append(proc)
        except (psutil.Error, ValueError):
            continue
    return found


def kill_tray_process(pid: int, session_id: int) -> None:
    """End one hung tray (only if that pid really is a tray in that session)."""
    import psutil

    try:
        proc = psutil.Process(pid)
        if not is_tray_cmdline(proc.cmdline()):
            return
        if IS_WINDOWS:
            import win32ts

            if int(win32ts.ProcessIdToSessionId(pid)) != int(session_id):
                return
        proc.kill()
        log.info("ended an unresponsive tray (pid %s, session %s)", pid, session_id)
    except (psutil.Error, OSError):
        return


def stop_all_trays(timeout_s: float = 5.0) -> int:
    """End every tray process (install/uninstall: they hold the exe open). Returns how many there were."""
    import psutil

    procs = tray_processes()
    for proc in procs:
        try:
            proc.terminate()
        except psutil.Error:
            pass
    psutil.wait_procs(procs, timeout=timeout_s)
    for proc in procs:
        try:
            if proc.is_running():
                proc.kill()
        except psutil.Error:
            pass
    return len(procs)


def remove_tray_files(shared: Path | None = None, status_file: Path | None = None) -> None:
    """Uninstall: the status, heartbeat and request files."""
    paths = [status_file or T.status_path(data_dir())]
    base = shared or shared_dir()
    try:
        paths += list(base.glob(f"{T.ALIVE_PREFIX}*.json")) + list(base.glob(f"{T.REQUEST_PREFIX}*.json"))
    except OSError:
        pass
    for p in paths:
        try:
            p.unlink(missing_ok=True)
        except OSError:
            pass

