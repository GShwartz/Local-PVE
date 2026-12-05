"""``lpve-agent.exe tray``: the system-tray icon in a user's session (Windows). Menu: About, Help, Check for updates.

The service starts one per logged-on session (``tray_manager.py``) with the user's own token: no admin rights. It
reads the status file the service writes and talks back only through request files (``tray_shared.py``); it never
reads the agent config or its secret, and it never replaces the exe: an update is the service's job.

``TrayController`` holds the behaviour and is tested with a fake UI; ``Win32TrayUI`` is the thin pywin32 shell
(``Shell_NotifyIcon``, a hidden window, a popup menu, message boxes). pywin32 is already a dependency, so the tray adds
no package to the exe (pystray would bring Pillow, about 5 MB, for the same three menu items).
"""

from __future__ import annotations

import logging
import os
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Protocol

from . import __version__, tray_shared as T

log = logging.getLogger(__name__)

APP_TITLE = "Local-PVE Agent"
MUTEX_NAME = "Local\\LPVEAgentTray"  # Local\ = one per session
NOTICE_PREFIX = "tray-notice-"

CMD_ABOUT = 1001
CMD_HELP = 1002
CMD_CHECK = 1003


class TrayUI(Protocol):
    def set_icon(self, state: str, tooltip: str) -> None: ...
    def info(self, text: str) -> None: ...
    def ask(self, text: str) -> bool: ...
    def balloon(self, title: str, text: str) -> None: ...
    def open_url(self, url: str) -> None: ...


def notice_path(shared: Path, session_id: int) -> Path:
    return shared / f"{NOTICE_PREFIX}{int(session_id)}.json"


class TrayController:
    def __init__(
        self,
        ui: TrayUI,
        *,
        status_file: Path,
        shared: Path,
        session_id: int,
        version: str = __version__,
        clock: Callable[[], float] = time.time,
        new_id: Callable[[], str] = lambda: uuid.uuid4().hex,
    ) -> None:
        self.ui = ui
        self.status_file = status_file
        self.shared = shared
        self.session_id = session_id
        self.version = version
        self.clock = clock
        self.new_id = new_id
        self.status: dict[str, Any] | None = None
        self.pending: dict[str, Any] | None = None  # {"id", "action", "ts"}: a request waiting for its reply
        self.update_since: float | None = None  # watching for a failed background update
        self.modal = False
        self._shown: tuple[str, str] | None = None
        self._last_beat = float("-inf")

    # ── start / stop ──
    def start(self) -> None:
        self.refresh()
        self._show_icon(force=True)
        self.heartbeat(force=True)
        notice = T.read_json(notice_path(self.shared, self.session_id), 4096)
        if notice:
            try:
                notice_path(self.shared, self.session_id).unlink()
            except OSError:
                pass
            text = notice.get("text")
            if isinstance(text, str) and text:
                self.ui.balloon(APP_TITLE, text[:250])

    def finish(self, reason: str) -> None:
        """Before quitting: a tray replaced by a new version says so (the service then starts the new one at once,
        and the new one shows the notice); otherwise it just removes its heartbeat."""
        log.info("tray exiting: %s", reason)
        alive = T.alive_path(self.shared, self.session_id)
        try:
            if "version" in reason:
                new = (self.status or {}).get("agent_version")
                T.write_json_atomic(notice_path(self.shared, self.session_id),
                                    {"text": f"The agent was updated to version {new}."})
                T.write_json_atomic(alive, {"pid": os.getpid(), "ts": 0, "exiting": True})
            else:
                alive.unlink(missing_ok=True)
        except OSError:
            pass

    # ── the timer ──
    def refresh(self) -> None:
        data = T.read_json(self.status_file)
        if data is not None:
            self.status = data  # a half-written file reads as None: keep the last good one (its ts ages it)

    def tick(self) -> str | None:
        """Once a second. Returns a reason to quit, or None."""
        now = self.clock()
        self.refresh()
        self.heartbeat()
        if not self.modal:
            reason = T.should_exit(self.status, self.version, now)
            if reason:
                return reason
            self._poll_replies(now)
        self._show_icon()
        return None

    def heartbeat(self, force: bool = False) -> None:
        now = self.clock()
        if not force and now - self._last_beat < T.HEARTBEAT_INTERVAL_S:
            return
        try:
            T.write_json_atomic(T.alive_path(self.shared, self.session_id),
                                {"pid": os.getpid(), "ts": now, "version": self.version})
            self._last_beat = now
        except OSError as exc:
            log.debug("heartbeat not written: %s", exc)

    def _show_icon(self, force: bool = False) -> None:
        now = self.clock()
        shown = (T.icon_state(self.status, now), T.tooltip_text(self.status, self.version, now))
        if force or shown != self._shown:
            self.ui.set_icon(*shown)
            self._shown = shown

    # ── menu ──
    def menu(self) -> list[tuple[int, str, bool]]:
        """(command id, label, enabled); id 0 = a separator, a disabled item is a caption."""
        now = self.clock()
        state = T.icon_state(self.status, now)
        caption = {T.CONNECTED: "Connected", T.DISCONNECTED: "Not connected",
                   T.NOT_RUNNING: "Agent service not running"}[state]
        checking = self.pending is not None
        return [
            (-1, f"{APP_TITLE} {self.version}", False),
            (-2, caption, False),
            (0, "", False),
            (CMD_ABOUT, "About...", True),
            (CMD_HELP, "Help...", True),
            (CMD_CHECK, "Checking for updates..." if checking else "Check for updates...", not checking),
        ]

    def command(self, cmd: int) -> None:
        if self.modal:
            return
        if cmd == CMD_ABOUT:
            self._modal(self.ui.info, T.about_text(self.status, self.version, self.clock()))
        elif cmd == CMD_HELP:
            self.help()
        elif cmd == CMD_CHECK:
            self.check()

    def _modal(self, fn: Callable[[str], Any], text: str) -> Any:
        self.modal = True
        try:
            return fn(text)
        finally:
            self.modal = False

    def help(self) -> None:
        url = T.help_url(self.status)
        if url is None:
            self._modal(self.ui.info, T.HELP_TEXT)
            return
        if self._modal(self.ui.ask, T.HELP_TEXT + f"\nOpen the server's page ({url}) in your browser?"):
            try:
                self.ui.open_url(url)
            except Exception as exc:
                self._modal(self.ui.info, f"Could not open {url}: {exc}")

    # ── updates ──
    def check(self) -> None:
        if self.pending is not None:
            return
        if not T.status_fresh(self.status, self.clock()):
            self._modal(self.ui.info, "The agent service is not running, so it can't check for updates.")
            return
        self._send("check")

    def _send(self, action: str) -> None:
        rid = self.new_id()
        try:
            T.write_json_atomic(T.request_path(self.shared, self.session_id),
                                T.make_request(action, rid, self.session_id, self.clock()))
        except OSError as exc:
            self._modal(self.ui.info, f"Could not reach the agent service: {exc}")
            return
        self.pending = {"id": rid, "action": action, "ts": self.clock()}

    def _poll_replies(self, now: float) -> None:
        replies = (self.status or {}).get("replies") or {}
        if not isinstance(replies, dict):
            replies = {}
        if self.pending is not None:
            r = replies.get(self.pending["id"])
            if isinstance(r, dict):
                self.pending = None
                self._show_reply(r)
            elif now - self.pending["ts"] > T.REPLY_TIMEOUT_S:
                self.pending = None
                self._modal(self.ui.info, "The agent service did not answer. Try again later.")
        if self.update_since is not None:
            for r in replies.values():
                if (isinstance(r, dict) and r.get("action") == "update" and r.get("state") == "error"
                        and float(r.get("ts", 0)) >= self.update_since):
                    self.update_since = None
                    self.ui.balloon(APP_TITLE, f"The update failed: {r.get('message') or 'unknown error'}")
                    break
            else:
                if now - self.update_since > 600:
                    self.update_since = None

    def _show_reply(self, r: dict[str, Any]) -> None:
        if r.get("state") == "updating":
            # Not a dialog: this tray quits when the new version starts, and an open box would hold it.
            self.update_since = float(r.get("ts", self.clock()))
            self.ui.balloon(APP_TITLE, f"Updating the agent to version {r.get('latest')}...")
            return
        text, offer = T.describe_reply(r)
        if offer:
            if self._modal(self.ui.ask, text):
                self._send("update")
        else:
            self._modal(self.ui.info, text)


# ── the Win32 shell ─────────────────────────────────────────────────────────────────────────────────────────────
WM_TRAY = 0x0400 + 20  # WM_USER + 20
TIMER_ID = 1


class Win32TrayUI:
    def __init__(self) -> None:
        import win32con
        import win32gui

        self.win32con = win32con
        self.win32gui = win32gui
        self.hwnd: int | None = None
        self.controller: TrayController | None = None
        self._icons: dict[str, int] = {}
        self._added = False
        self._state = T.NOT_RUNNING
        self._tip = APP_TITLE
        self._taskbar_created = win32gui.RegisterWindowMessage("TaskbarCreated")

    # TrayUI ─
    def set_icon(self, state: str, tooltip: str) -> None:
        self._state, self._tip = state, tooltip
        self._notify(modify=self._added)

    def info(self, text: str) -> None:
        import win32api

        win32api.MessageBox(self.hwnd or 0, text, APP_TITLE, self._box_flags(self.win32con.MB_ICONINFORMATION))

    def ask(self, text: str) -> bool:
        import win32api

        flags = self._box_flags(self.win32con.MB_ICONQUESTION | self.win32con.MB_YESNO)
        return win32api.MessageBox(self.hwnd or 0, text, APP_TITLE, flags) == self.win32con.IDYES

    def balloon(self, title: str, text: str) -> None:
        if not self._added:
            return
        gui = self.win32gui
        try:
            gui.Shell_NotifyIcon(gui.NIM_MODIFY, (self.hwnd, 0, gui.NIF_INFO, WM_TRAY, self._icon(self._state),
                                                  self._tip, text[:255], 10000, title[:63], 0x01))  # NIIF_INFO
        except gui.error as exc:
            log.debug("balloon failed: %s", exc)

    def open_url(self, url: str) -> None:
        os.startfile(url)  # type: ignore[attr-defined]  # Windows: the default browser

    def _box_flags(self, flags: int) -> int:
        c = self.win32con
        return flags | c.MB_SETFOREGROUND | c.MB_TOPMOST

    # icon ─
    def _icon(self, state: str) -> int:
        if state not in self._icons:
            import ctypes

            from .tray_icon import icon_bits

            user32 = ctypes.windll.user32
            size = user32.GetSystemMetrics(49) or 16  # SM_CXSMICON: follows the display scale (DPI aware)
            bits = icon_bits(size, state)
            user32.CreateIconFromResourceEx.restype = ctypes.c_void_p
            user32.CreateIconFromResourceEx.argtypes = [ctypes.c_char_p, ctypes.c_uint, ctypes.c_int, ctypes.c_uint,
                                                        ctypes.c_int, ctypes.c_int, ctypes.c_uint]
            handle = user32.CreateIconFromResourceEx(bits, len(bits), 1, 0x00030000, size, size, 0)
            if not handle:
                handle = self.win32gui.LoadIcon(0, self.win32con.IDI_APPLICATION)
            self._icons[state] = int(handle)
        return self._icons[state]

    def _notify(self, *, modify: bool) -> None:
        gui = self.win32gui
        if self.hwnd is None:
            return
        flags = gui.NIF_ICON | gui.NIF_MESSAGE | gui.NIF_TIP
        data = (self.hwnd, 0, flags, WM_TRAY, self._icon(self._state), self._tip)
        try:
            gui.Shell_NotifyIcon(gui.NIM_MODIFY if modify else gui.NIM_ADD, data)
        except gui.error as exc:
            # At logon the taskbar may not exist yet (or Explorer restarted): add it again on the next tick.
            self._added = False
            log.debug("Shell_NotifyIcon failed: %s", exc)
            return
        if not self._added:
            log.info("tray icon shown (%s)", self._state)
        self._added = True

    # window ─
    def run(self, controller: TrayController) -> int:
        import ctypes

        import win32api

        gui, c = self.win32gui, self.win32con
        self.controller = controller
        hinst = win32api.GetModuleHandle(None)
        wc = gui.WNDCLASS()
        wc.hInstance = hinst
        wc.lpszClassName = "LPVEAgentTrayWindow"
        wc.lpfnWndProc = {
            c.WM_TIMER: self._on_timer,
            c.WM_COMMAND: self._on_command,
            c.WM_DESTROY: self._on_destroy,
            c.WM_ENDSESSION: self._on_endsession,
            WM_TRAY: self._on_tray,
            self._taskbar_created: self._on_taskbar_created,
        }
        atom = gui.RegisterClass(wc)
        self.hwnd = gui.CreateWindow(atom, APP_TITLE, c.WS_OVERLAPPED | c.WS_SYSMENU, 0, 0, c.CW_USEDEFAULT,
                                     c.CW_USEDEFAULT, 0, 0, hinst, None)
        controller.start()
        ctypes.windll.user32.SetTimer(self.hwnd, TIMER_ID, 1000, None)
        gui.PumpMessages()
        self._remove()
        for handle in self._icons.values():
            try:
                gui.DestroyIcon(handle)
            except gui.error:
                pass
        return 0

    def _remove(self) -> None:
        if self._added and self.hwnd is not None:
            try:
                self.win32gui.Shell_NotifyIcon(self.win32gui.NIM_DELETE, (self.hwnd, 0))
            except self.win32gui.error:
                pass
            self._added = False

    def _quit(self, reason: str) -> None:
        assert self.controller is not None
        self.controller.finish(reason)
        self._remove()
        self.win32gui.DestroyWindow(self.hwnd)

    def _on_timer(self, hwnd, msg, wparam, lparam):
        assert self.controller is not None
        if not self._added:
            self._notify(modify=False)
        reason = self.controller.tick()
        if reason:
            self._quit(reason)
        return 0

    def _on_tray(self, hwnd, msg, wparam, lparam):
        c = self.win32con
        if lparam in (c.WM_RBUTTONUP, c.WM_LBUTTONUP, c.WM_CONTEXTMENU):
            self._show_menu()
        return 0

    def _show_menu(self) -> None:
        assert self.controller is not None
        gui, c = self.win32gui, self.win32con
        menu = gui.CreatePopupMenu()
        try:
            for cmd, label, enabled in self.controller.menu():
                if cmd == 0:
                    gui.AppendMenu(menu, c.MF_SEPARATOR, 0, "")
                else:
                    gui.AppendMenu(menu, c.MF_STRING | (0 if enabled else c.MF_GRAYED), max(cmd, 0), label)
            x, y = gui.GetCursorPos()
            gui.SetForegroundWindow(self.hwnd)  # or the menu doesn't close when you click elsewhere
            gui.TrackPopupMenu(menu, c.TPM_LEFTALIGN | c.TPM_RIGHTBUTTON | c.TPM_BOTTOMALIGN, x, y, 0, self.hwnd, None)
            gui.PostMessage(self.hwnd, c.WM_NULL, 0, 0)
        finally:
            gui.DestroyMenu(menu)

    def _on_command(self, hwnd, msg, wparam, lparam):
        assert self.controller is not None
        self.controller.command(wparam & 0xFFFF)
        return 0

    def _on_taskbar_created(self, hwnd, msg, wparam, lparam):
        self._added = False  # Explorer restarted: the icon is gone, add it again
        self._notify(modify=False)
        return 0

    def _on_endsession(self, hwnd, msg, wparam, lparam):
        if wparam:
            self._remove()
        return 0

    def _on_destroy(self, hwnd, msg, wparam, lparam):
        self.win32gui.PostQuitMessage(0)
        return 0


def run_tray(status_file: Path | None = None, shared: Path | None = None) -> int:
    """Entry point (``lpve-agent.exe tray``). Exits at once if a tray already runs in this session."""
    import ctypes

    import win32api
    import win32event

    from .config import data_dir, shared_dir
    from .win_session import current_session_id

    mutex = win32event.CreateMutex(None, False, MUTEX_NAME)
    if win32api.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
        log.info("a tray already runs in this session")
        return 0
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # per-monitor: crisp icon and dialogs
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass
    shared_path = shared or shared_dir()
    try:
        shared_path.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    ui = Win32TrayUI()
    controller = TrayController(
        ui,
        status_file=status_file or T.status_path(data_dir()),
        shared=shared_path,
        session_id=current_session_id(),
    )
    try:
        return ui.run(controller)
    finally:
        win32api.CloseHandle(mutex)
