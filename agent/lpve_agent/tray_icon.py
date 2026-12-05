"""The tray icon, drawn in code at the exact size Windows asks for (no image files, no Pillow).

A blue rounded square with a white monitor, and a status dot in the corner: green = connected, amber = not
connected, grey = the agent service is not running. ``icon_bits`` returns the BITMAPINFOHEADER + BGRA pixels + AND
mask that ``CreateIconFromResourceEx`` takes; ``ico_file`` wraps the same images in a ``.ico`` (for a look in an image
viewer, and for the tests).
"""

from __future__ import annotations

import struct

from .tray_shared import CONNECTED, DISCONNECTED, NOT_RUNNING

RGBA = tuple[int, int, int, int]

BACKGROUND: RGBA = (37, 99, 235, 255)  # blue-600
SCREEN: RGBA = (219, 234, 254, 255)  # blue-100
WHITE: RGBA = (255, 255, 255, 255)
DOT_COLORS: dict[str, RGBA] = {
    CONNECTED: (22, 163, 74, 255),  # green-600
    DISCONNECTED: (245, 158, 11, 255),  # amber-500
    NOT_RUNNING: (107, 114, 128, 255),  # gray-500
}
SUPERSAMPLE = 4


def _in_round_rect(x: float, y: float, x0: float, y0: float, x1: float, y1: float, r: float) -> bool:
    if not (x0 <= x <= x1 and y0 <= y <= y1):
        return False
    cx = min(max(x, x0 + r), x1 - r)
    cy = min(max(y, y0 + r), y1 - r)
    return (x - cx) ** 2 + (y - cy) ** 2 <= r * r


def _in_rect(x: float, y: float, x0: float, y0: float, x1: float, y1: float) -> bool:
    return x0 <= x <= x1 and y0 <= y <= y1


def _sample(x: float, y: float, dot: RGBA) -> RGBA:
    """Colour at (x, y) in the unit square, top-left origin; later shapes paint over earlier ones."""
    dx, dy = x - 0.75, y - 0.75
    d2 = dx * dx + dy * dy
    if d2 <= 0.19 ** 2:
        return dot
    if d2 <= 0.235 ** 2:
        return WHITE  # ring that separates the dot from the monitor
    if _in_rect(x, y, 0.17, 0.20, 0.83, 0.62):  # monitor
        if _in_rect(x, y, 0.25, 0.28, 0.75, 0.54):
            return SCREEN
        return WHITE
    if _in_rect(x, y, 0.43, 0.62, 0.57, 0.72) or _in_rect(x, y, 0.30, 0.72, 0.70, 0.79):  # stand and base
        return WHITE
    if _in_round_rect(x, y, 0.02, 0.02, 0.98, 0.98, 0.22):
        return BACKGROUND
    return (0, 0, 0, 0)


def render_rgba(size: int, state: str) -> list[RGBA]:
    """``size*size`` pixels, row by row from the top, straight (not premultiplied) alpha."""
    if not 8 <= size <= 256:
        raise ValueError("icon size must be 8..256")
    dot = DOT_COLORS.get(state, DOT_COLORS[NOT_RUNNING])
    n = SUPERSAMPLE
    out: list[RGBA] = []
    for py in range(size):
        for px in range(size):
            r = g = b = a = 0
            for sy in range(n):
                for sx in range(n):
                    c = _sample((px + (sx + 0.5) / n) / size, (py + (sy + 0.5) / n) / size, dot)
                    r += c[0] * c[3]
                    g += c[1] * c[3]
                    b += c[2] * c[3]
                    a += c[3]
            if a == 0:
                out.append((0, 0, 0, 0))
            else:
                out.append((round(r / a), round(g / a), round(b / a), round(a / (n * n))))
    return out


def icon_bits(size: int, state: str) -> bytes:
    """One icon image in the resource format: BITMAPINFOHEADER (height doubled), 32-bit BGRA rows bottom-up, then a
    1-bit AND mask (all zero: the alpha channel decides)."""
    pixels = render_rgba(size, state)
    header = struct.pack("<IiiHHIIiiII", 40, size, size * 2, 1, 32, 0, 0, 0, 0, 0, 0)
    rows = []
    for y in range(size - 1, -1, -1):
        row = pixels[y * size:(y + 1) * size]
        rows.append(b"".join(struct.pack("BBBB", b, g, r, a) for (r, g, b, a) in row))
    mask_stride = ((size + 31) // 32) * 4
    mask = b"\x00" * (mask_stride * size)
    return header + b"".join(rows) + mask


def ico_file(sizes: tuple[int, ...], state: str) -> bytes:
    images = [icon_bits(s, state) for s in sizes]
    head = struct.pack("<HHH", 0, 1, len(images))
    offset = 6 + 16 * len(images)
    entries = b""
    for s, img in zip(sizes, images):
        entries += struct.pack("<BBBBHHII", s % 256, s % 256, 0, 0, 1, 32, len(img), offset)
        offset += len(img)
    return head + entries + b"".join(images)
