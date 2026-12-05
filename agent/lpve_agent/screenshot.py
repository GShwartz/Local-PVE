"""Screen capture with mss, scaled so the frame stays under the backend's 1 MB limit (contract §3.5)."""

from __future__ import annotations

import base64
import struct
from operator import itemgetter

from .protocol import ActionError

MAX_WIDTH = 1920
# data_b64 (x4/3) plus the JSON envelope must stay under 1 MB.
MAX_PNG_BYTES = 720_000
WIDTH_STEPS = (1920, 1600, 1366, 1280, 1024, 800, 640)


def scale_rgb(rgb: bytes, width: int, height: int, target_width: int) -> tuple[bytes, int, int]:
    """Nearest-neighbour downscale of packed RGB; no-op if already narrow enough."""
    if target_width >= width:
        return rgb, width, height
    new_w = max(1, target_width)
    new_h = max(1, round(height * new_w / width))
    xs = [min(width - 1, (x * width) // new_w) for x in range(new_w)]
    idx = [i for x in xs for i in (3 * x, 3 * x + 1, 3 * x + 2)]
    getter = itemgetter(*idx)
    stride = width * 3
    rows = []
    for y in range(new_h):
        sy = min(height - 1, (y * height) // new_h)
        rows.append(bytes(getter(rgb[sy * stride : (sy + 1) * stride])))
    return b"".join(rows), new_w, new_h


def png_size(png: bytes) -> tuple[int, int]:
    if len(png) < 24 or png[:8] != b"\x89PNG\r\n\x1a\n" or png[12:16] != b"IHDR":
        raise ValueError("not a PNG")
    width, height = struct.unpack(">II", png[16:24])
    return width, height


def encode_fitting(rgb: bytes, width: int, height: int, max_bytes: int = MAX_PNG_BYTES) -> bytes:
    """PNG of the image, scaled down step by step until it fits ``max_bytes``."""
    import mss.tools

    steps = [w for w in WIDTH_STEPS if w < width]
    targets = [min(width, MAX_WIDTH)] + [w for w in steps if w < min(width, MAX_WIDTH)]
    for target in targets:
        data, w, h = scale_rgb(rgb, width, height, target)
        png = mss.tools.to_png(data, (w, h), level=6)
        assert png is not None
        if len(png) <= max_bytes:
            return png
    raise ActionError("failed", "screenshot is too large even when scaled down")


_input_desktop = None  # kept open: the thread uses it until the helper exits


def attach_input_desktop() -> None:
    """Windows: make this thread capture from the desktop that has the input. At the sign-in screen that is
    ``Winlogon``, which only SYSTEM can open. Call it before mss is created: ``SetThreadDesktop`` fails once the
    thread owns a window or hook."""
    global _input_desktop
    import win32con
    import win32service

    try:
        desk = win32service.OpenInputDesktop(0, False, win32con.MAXIMUM_ALLOWED)
        desk.SetThreadDesktop()
    except Exception as exc:
        raise ActionError("failed", f"cannot open the input desktop: {exc}") from None
    _input_desktop = desk


def input_desktop_name() -> str | None:
    """Windows: name of the desktop that has the input, or None when this process can't open it. A user token
    can't open the secure ``Winlogon`` desktop that the sign-in screen or a UAC prompt runs on, so None means "not
    capturable from here". (A plain lock on Windows 11 stays on ``Default``: VM test 2026-12-05.)"""
    import win32con
    import win32service

    try:
        desk = win32service.OpenInputDesktop(0, False, win32con.DESKTOP_READOBJECTS)
    except Exception:
        return None
    try:
        return str(win32service.GetUserObjectInformation(desk, win32con.UOI_NAME))
    except Exception:
        return None
    finally:
        desk.CloseDesktop()


def capture_png(monitor: int = 1) -> bytes:
    """Monitor ``monitor`` (1 = primary, 0 = all monitors as one image). Blocking: run it in a thread
    or the session helper."""
    import mss

    try:
        with mss.mss() as sct:
            if not 0 <= monitor < len(sct.monitors):
                raise ActionError("bad_params", f"no monitor {monitor} (this machine has {len(sct.monitors) - 1})")
            shot = sct.grab(sct.monitors[monitor])
            rgb, width, height = shot.rgb, shot.width, shot.height
    except ActionError:
        raise
    except Exception as exc:
        raise ActionError("failed", f"screen capture failed: {exc}") from None
    return encode_fitting(rgb, width, height)


def to_result(png: bytes) -> dict[str, object]:
    width, height = png_size(png)
    return {"mime": "image/png", "data_b64": base64.b64encode(png).decode("ascii"), "width": width, "height": height}
