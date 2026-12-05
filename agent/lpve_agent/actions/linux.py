"""Linux variants: sysinfo extras, screenshot only when a display exists (contract §3.3)."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Any, Mapping

from .. import screenshot as shots
from ..dispatcher import JobContext
from ..hostinfo import parse_os_release
from ..protocol import ActionError


def display_kind(env: Mapping[str, str] | None = None) -> str | None:
    """``"x11"``, ``"wayland"`` or None. mss captures X11 only (XWayland counts: it sets DISPLAY)."""
    env = os.environ if env is None else env
    if env.get("DISPLAY"):
        return "x11"
    if env.get("WAYLAND_DISPLAY"):
        return "wayland"
    return None


def has_display(env: Mapping[str, str] | None = None) -> bool:
    return display_kind(env) == "x11"


async def screenshot(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
    kind = display_kind()
    if kind is None:
        raise ActionError("not_supported", "no display ($DISPLAY / Wayland) on this machine")
    if kind != "x11":
        raise ActionError("not_supported", "Wayland without XWayland can't be captured")
    png = await asyncio.to_thread(shots.capture_png, params.get("monitor", 1))
    return shots.to_result(png)


def sysinfo_extra(os_release: Path = Path("/etc/os-release")) -> dict[str, Any]:
    extra: dict[str, Any] = {}
    try:
        rel = parse_os_release(os_release.read_text(encoding="utf-8"))
        extra["distro"] = {"id": rel.get("ID"), "version_id": rel.get("VERSION_ID"), "name": rel.get("PRETTY_NAME")}
    except OSError:
        pass
    try:
        extra["virtualization"] = Path("/sys/class/dmi/id/product_name").read_text(encoding="utf-8").strip() or None
    except OSError:
        pass
    return extra
