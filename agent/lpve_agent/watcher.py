"""Screenshot idle-watcher (Windows): take screenshots on pointer/keyboard idle thresholds.

Per info.txt: on each idle threshold (30/60/120 s by default) take ``pointer-static-<T>sec-<datetime>.png``, and on
the first static moment after activity take ``pointer-active-<d>sec-<datetime>.png``. Shots are saved locally under
``C:\\lpve-agent\\screenshots`` (created with broad permissions). The watcher runs in the user's console session
(via the session helper in service mode, or in-process in ``run --foreground``) and reloads its config live from a
state file so changes from the server take effect without a restart.

``ShotPlanner`` is the pure decision core (tested offline); the rest is Windows I/O: idle time via
``GetLastInputInfo`` and capture via :mod:`lpve_agent.screenshot`.
"""

from __future__ import annotations

import datetime as dt
import logging
import math
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable

log = logging.getLogger(__name__)

IS_WINDOWS = sys.platform == "win32"
DEFAULT_DIR = r"C:\lpve-agent\screenshots"
DEFAULT_THRESHOLDS = [30, 60, 120]


class ShotPlanner:
    """Decides which screenshots to take from a stream of idle-time samples. Pure and deterministic."""

    def __init__(self, thresholds_s, active_delay_s: int = 1, min_interval_s: int = 5) -> None:
        self.thresholds = sorted({int(t) for t in thresholds_s}) if thresholds_s else []
        self.active_delay = int(active_delay_s)
        self.min_interval = int(min_interval_s)
        self._fired: set[int] = set()         # static thresholds already shot this idle streak
        self._active_pending = False          # activity happened; waiting for the first static moment
        self._last_idle = 0.0
        self._last_shot_mono = -math.inf
        self._seen = False

    def tick(self, idle_s: float, now_mono: float) -> list[str]:
        """Return the shot labels to take for this sample (usually none)."""
        labels: list[str] = []
        # Activity = the idle clock reset (user moved the mouse or typed).
        if self._seen and (idle_s + 0.5 < self._last_idle):
            self._fired.clear()
            self._active_pending = True
        # First static moment after activity.
        if self._active_pending and idle_s >= self.active_delay:
            labels.append(f"pointer-active-{self.active_delay}sec")
            self._active_pending = False
        # Static idle thresholds, each once per streak.
        for t in self.thresholds:
            if idle_s >= t and t not in self._fired:
                self._fired.add(t)
                labels.append(f"pointer-static-{t}sec")
        self._last_idle = idle_s
        self._seen = True
        if labels and (now_mono - self._last_shot_mono) >= self.min_interval:
            self._last_shot_mono = now_mono
            return labels
        return []


# ── Windows idle time ─────────────────────────────────────────────────────────

def idle_seconds() -> float:
    import ctypes

    class LASTINPUTINFO(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]

    lii = LASTINPUTINFO()
    lii.cbSize = ctypes.sizeof(LASTINPUTINFO)
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(lii)):
        return 0.0
    tick = ctypes.windll.kernel32.GetTickCount()
    return max(0.0, (int(tick) - int(lii.dwTime)) / 1000.0)


def ensure_dir(path: str) -> None:
    Path(path).mkdir(parents=True, exist_ok=True)
    if IS_WINDOWS:
        try:  # grant BUILTIN\Users modify so any logged-on user can read/clear the shots
            subprocess.run(["icacls", path, "/grant", "*S-1-5-32-545:(OI)(CI)M"],
                           capture_output=True, timeout=10, check=False)
        except (OSError, subprocess.SubprocessError):
            pass


def _timestamp() -> str:
    return dt.datetime.now().strftime("%Y-%m-%d_%H-%M-%S")


def _save_shot(directory: str, label: str) -> str | None:
    from .screenshot import capture_png

    try:
        png = capture_png(1)
    except Exception as exc:
        log.debug("watcher capture failed: %s", exc)
        return None
    name = f"{label}-{_timestamp()}.png"
    dest = Path(directory) / name
    try:
        dest.write_bytes(png)
    except OSError as exc:
        log.warning("watcher could not write %s: %s", dest, exc)
        return None
    return str(dest)


def _planner_from(cfg: dict[str, Any]) -> ShotPlanner:
    return ShotPlanner(cfg.get("thresholds_s") or DEFAULT_THRESHOLDS,
                       int(cfg.get("active_delay_s", 1)), int(cfg.get("min_interval_s", 5)))


def run_watch_loop(
    read_state: Callable[[], dict[str, Any]],
    *,
    poll_s: float = 0.5,
    heartbeat: Callable[[], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
    idle_fn: Callable[[], float] = idle_seconds,
    save_fn: Callable[[str, str], str | None] = _save_shot,
) -> None:
    """Loop until the state says disabled or ``should_stop`` fires. Reloads config from ``read_state`` live."""
    state = read_state()
    if not state.get("enabled", False):
        # Don't fire default-threshold shots when we can't read the real state (e.g. a permissions problem).
        log.info("screenshot watcher not starting: state is disabled or unreadable")
        return
    planner = _planner_from(state)
    directory = state.get("dir") or DEFAULT_DIR
    ensure_dir(directory)
    signature = (tuple(planner.thresholds), planner.active_delay, planner.min_interval, directory)
    last_reload = last_beat = time.monotonic()
    log.info("screenshot watcher started: thresholds=%s dir=%s", planner.thresholds, directory)
    while True:
        now = time.monotonic()
        if should_stop is not None and should_stop():
            return
        if now - last_reload >= 2.0:
            last_reload = now
            state = read_state()
            if not state.get("enabled", False):
                log.info("screenshot watcher stopping (disabled)")
                return
            new_sig = (tuple(sorted({int(t) for t in (state.get("thresholds_s") or DEFAULT_THRESHOLDS)})),
                       int(state.get("active_delay_s", 1)), int(state.get("min_interval_s", 5)),
                       state.get("dir") or DEFAULT_DIR)
            if new_sig != signature:
                signature = new_sig
                planner = _planner_from(state)
                directory = state.get("dir") or DEFAULT_DIR
                ensure_dir(directory)
                log.info("screenshot watcher reconfigured: thresholds=%s dir=%s", planner.thresholds, directory)
        if heartbeat is not None and now - last_beat >= 3.0:
            last_beat = now
            heartbeat()
        try:
            idle = idle_fn()
        except Exception as exc:
            log.debug("idle check failed: %s", exc)
            idle = 0.0
        for label in planner.tick(idle, now):
            path = save_fn(directory, label)
            if path:
                log.info("watcher shot: %s", os.path.basename(path))
        time.sleep(poll_s)
