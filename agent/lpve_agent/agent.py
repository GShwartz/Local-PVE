"""Wire config, actions and connection together; run until stopped."""

from __future__ import annotations

import asyncio
import logging
import signal
import sys
from typing import Any

from . import __version__, hostinfo
from .actions import build_actions
from .config import Config, check_transport, data_dir
from .connection import AgentConnection
from .dispatcher import ActionSpec, Dispatcher
from .events import EventQueue
from .logsetup import register_secret
from .runtime import PACKAGING, InstallLayout, Runtime, running_exe

log = logging.getLogger(__name__)

PENDING_EVENTS_NAME = "pending-events.json"


def tray_allows_update(config: dict[str, Any]) -> bool:
    """The pushed ``tray.allow_update`` (Settings -> Agents). Anything but an explicit ``true`` means no: a backend
    that doesn't know the setting never pushes it, so tray updates stay off."""
    tray = (config or {}).get("tray")
    return isinstance(tray, dict) and tray.get("allow_update") is True


def make_connection(
    cfg: Config,
    *,
    foreground: bool,
    actions: dict[str, ActionSpec] | None = None,
    url: str | None = None,
) -> AgentConnection:
    runtime = Runtime(config=cfg, foreground=foreground, layout=None if foreground else InstallLayout.detect())
    table = actions if actions is not None else build_actions(runtime)

    from .watcher_manager import WatcherManager

    manager = WatcherManager(runtime)

    def hello_info(capabilities: list[str]) -> dict[str, Any]:
        # `packaging` tells the backend which update to offer (the exe or the source package).
        return hostinfo.hello_info(capabilities, __version__) | {"packaging": PACKAGING}

    def apply_config(config: dict[str, Any]) -> None:
        conn.tray_allow_update = tray_allows_update(config)  # read by the tray manager (service side)
        manager.apply(config)

    # Events (a tray-started update) wait on disk until the backend acks them: they survive the restart an update
    # causes. A hand-started agent keeps them in memory only.
    events = EventQueue(None if foreground else data_dir() / PENDING_EVENTS_NAME)
    conn = AgentConnection(
        cfg,
        lambda send: Dispatcher(table, send),
        hello_info,
        hostinfo.dynamic_state,
        url=url,
        on_config=apply_config,
        events=events,
    )
    conn.tray_allow_update = False  # until the server says otherwise (every connect pushes the config)
    conn.watcher_manager = manager
    conn.runtime = runtime
    return conn


async def run_agent(cfg: Config, *, foreground: bool, stop: asyncio.Event | None = None) -> None:
    register_secret(cfg.agent_secret)
    check_transport(cfg.server_url, cfg.insecure)
    exe = running_exe()
    if exe is not None:
        from .update import cleanup_old_exe

        cleanup_old_exe(exe)  # the exe an update replaced (it was running during the swap)
    conn = make_connection(cfg, foreground=foreground)
    log.info(
        "lpve-agent %s starting (%s mode), %d actions",
        __version__,
        "foreground" if foreground else "service",
        len(conn.dispatcher.actions),
    )
    manager = getattr(conn, "watcher_manager", None)
    if manager is not None:
        manager.start()  # supervise the screenshot watcher (resumes from persisted state)
    tray = None
    if sys.platform == "win32" and not foreground:
        # The tray icon in every logged-on session (the service itself has no desktop).
        from .tray_manager import TrayManager

        tray = TrayManager(conn, conn.runtime)
        tray.start()
    loop = asyncio.get_running_loop()
    if sys.platform != "win32":
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, conn.stop)

    async def watch_stop() -> None:
        if stop is not None:
            await stop.wait()
            conn.stop()

    watcher = asyncio.create_task(watch_stop())
    try:
        await conn.run_forever()
    finally:
        watcher.cancel()
        if manager is not None:
            manager.stop()
        if tray is not None:
            tray.stop()
        await conn.dispatcher.cancel_all("cancelled")
        # Remote desktop tunnels outlive their jobs: close them too (WS 1001 "agent stopping").
        from .rdp_tunnel import close_all_tunnels

        await close_all_tunnels()
        log.info("lpve-agent stopped")
