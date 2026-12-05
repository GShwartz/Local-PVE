"""Lifecycle for the screenshot idle-watcher (Phase 1).

The server pushes per-agent config; ``apply()`` writes the watcher's slice to a state file. A supervisor then keeps
the watcher running in the user's console session:
  - **service mode** (LocalSystem): launches ``session_helper watch`` in the active session via WTS; the helper
    writes a heartbeat and self-exits when the state says disabled, so the supervisor relaunches it if it dies (for
    example when the console user changes).
  - **foreground mode** (``run --foreground``, already in a user session): runs the loop in a background thread.
The watcher is Windows-only; on other systems ``apply()`` only records the state.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any

from .config import shared_dir
from .runtime import Runtime

log = logging.getLogger(__name__)

IS_WINDOWS = sys.platform == "win32"
HEARTBEAT_STALE_S = 15.0
SUPERVISE_INTERVAL_S = 5.0


class WatcherManager:
    def __init__(self, runtime: Runtime) -> None:
        self.runtime = runtime
        # Shared with the non-elevated session helper (state in, heartbeat out).
        base = shared_dir()
        self.state_path = base / "watcher-state.json"
        self.alive_path = base / "watcher-alive.json"
        self._thread: threading.Thread | None = None
        self._thread_stop = threading.Event()
        self._supervisor: asyncio.Task[None] | None = None

    # ── public API ──
    def apply(self, config: dict[str, Any]) -> None:
        w = (config or {}).get("screenshot_watcher") or {"enabled": False}
        self._write_state(w)
        log.info("watcher config applied: enabled=%s", bool(w.get("enabled")))

    def start(self) -> None:
        """Begin supervising (call once, from the running event loop)."""
        if not IS_WINDOWS:
            return
        if self._supervisor is None or self._supervisor.done():
            self._supervisor = asyncio.create_task(self._supervise())

    def stop(self) -> None:
        self._thread_stop.set()
        if self._supervisor is not None:
            self._supervisor.cancel()

    # ── state file ──
    def _write_state(self, w: dict[str, Any]) -> None:
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.state_path.with_name(self.state_path.name + ".tmp")
            tmp.write_text(json.dumps(w), encoding="utf-8")
            tmp.replace(self.state_path)
        except OSError as exc:
            log.warning("could not write watcher state: %s", exc)

    def read_state(self) -> dict[str, Any]:
        try:
            return json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"enabled": False}

    def _enabled(self) -> bool:
        return bool(self.read_state().get("enabled"))

    def _heartbeat_fresh(self) -> bool:
        try:
            data = json.loads(self.alive_path.read_text(encoding="utf-8"))
            return (time.time() - float(data.get("ts", 0))) < HEARTBEAT_STALE_S
        except (OSError, ValueError):
            return False

    # ── supervisor ──
    async def _supervise(self) -> None:
        while True:
            try:
                if self._enabled():
                    if self.runtime.foreground:
                        self._ensure_thread()
                    else:
                        await self._ensure_session_helper()
                await asyncio.sleep(SUPERVISE_INTERVAL_S)
            except asyncio.CancelledError:
                return
            except Exception:
                log.exception("watcher supervisor tick failed")
                await asyncio.sleep(SUPERVISE_INTERVAL_S)

    def _ensure_thread(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        from .watcher import run_watch_loop

        self._thread_stop.clear()
        self._thread = threading.Thread(
            target=run_watch_loop,
            kwargs={"read_state": self.read_state, "should_stop": self._thread_stop.is_set},
            name="lpve-watcher", daemon=True,
        )
        self._thread.start()
        log.info("screenshot watcher thread started (foreground)")

    async def _ensure_session_helper(self) -> None:
        if self._heartbeat_fresh():
            return
        from . import win_session

        if win_session.active_session_id() is None:
            return  # nobody logged on; try again later
        argv = win_session.helper_command("watch", "--state", str(self.state_path), "--alive", str(self.alive_path))
        try:
            await asyncio.to_thread(win_session.run_in_session, argv, wait=False, cwd=win_session.helper_cwd())
            log.info("screenshot watcher launched in the user session")
        except Exception as exc:
            log.warning("could not launch the watcher in the session: %s", exc)


def watch_heartbeat(alive_path: str):
    """A heartbeat callback for the session-helper watch loop."""
    def beat() -> None:
        try:
            Path(alive_path).write_text(json.dumps({"pid": os.getpid(), "ts": time.time()}), encoding="utf-8")
        except OSError:
            pass

    return beat
