"""Windows popup with acknowledgement (``message.show``), shown in the active user session.

Uses ``MessageBoxTimeoutW`` (present on modern Windows) so a timeout can auto-dismiss the box; falls back to
``MessageBoxW`` without a timeout. The return code says which button the user pressed, which the agent maps to a
response the server can record as the acknowledgement.
"""

from __future__ import annotations

import ctypes

MB_OK = 0x0
MB_YESNO = 0x4
MB_ICONINFORMATION = 0x40
MB_SYSTEMMODAL = 0x1000
MB_SETFOREGROUND = 0x10000
MB_TOPMOST = 0x40000

IDOK, IDCANCEL, IDYES, IDNO, IDTIMEOUT = 1, 2, 6, 7, 32000
_RESPONSE = {IDOK: "ok", IDCANCEL: "cancelled", IDYES: "yes", IDNO: "no", IDTIMEOUT: "timeout"}


def show_message(title: str, body: str, buttons: list[str], timeout_s: int) -> int:
    """Show the box and return the Win32 result code. Blocks until a button, close, or the timeout."""
    style = (MB_YESNO if buttons == ["yes", "no"] else MB_OK)
    style |= MB_ICONINFORMATION | MB_SYSTEMMODAL | MB_SETFOREGROUND | MB_TOPMOST
    timeout_ms = int(timeout_s * 1000) if timeout_s and timeout_s > 0 else 0xFFFFFFFF
    user32 = ctypes.windll.user32
    fn = getattr(user32, "MessageBoxTimeoutW", None)
    if fn is not None:  # (hWnd, lpText, lpCaption, uType, wLanguageId, dwMilliseconds)
        return int(fn(0, ctypes.c_wchar_p(body), ctypes.c_wchar_p(title), style, 0, ctypes.c_uint(timeout_ms)))
    return int(user32.MessageBoxW(0, body, title, style))


def response_for(code: int) -> str:
    return _RESPONSE.get(code, "closed")
