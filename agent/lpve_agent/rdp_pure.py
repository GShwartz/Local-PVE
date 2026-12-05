"""Remote desktop (agent 2.6.0, design §16.4): pure helpers for the session detector, the tunnel and ``rdp.status``.

No Windows imports: everything here is testable on any OS. The Windows side (``win_session.rdp_sessions``,
``actions/windows.py``) collects raw values and turns them into the shapes below with these functions.
"""

from __future__ import annotations

import ipaddress
import re
from typing import Any, Iterable

from .config import ws_url

# Our viewer sets this RDP client name (IronRDP ``clientName('LPVE-WEB')``); compared case-insensitively.
OUR_CLIENT_NAME = "LPVE-WEB"
# Our tunnel reaches the RDP service over loopback, so Windows reports one of these as the client address.
OUR_CLIENT_ADDRS = frozenset({"127.0.0.1", "::1"})

DEFAULT_PORT = 3389
TUNNEL_PATH = "/ws/agent/tunnel/{session_id}"
SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{16,64}$")
TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{32,128}$")

# WTS_CONNECTSTATE_CLASS
WTS_ACTIVE = 0
WTS_DISCONNECTED = 4
# WTSClientProtocolType
PROTOCOL_CONSOLE = 0
PROTOCOL_RDP = 2
# WTSINFOEX_LEVEL1.SessionFlags (Windows 8+; Windows 7 had LOCK/UNLOCK reversed, not a target here)
WTS_SESSIONSTATE_LOCK = 0
WTS_SESSIONSTATE_UNLOCK = 1
# WTS_CLIENT_ADDRESS.AddressFamily
AF_INET = 2
AF_INET6 = 23


# --- editions and ports ---------------------------------------------------------------------------------------


def can_host(edition: str | None) -> bool:
    """Windows Home (``EditionID`` ``Core``, ``CoreN``, ``CoreSingleLanguage``, …) can't host RDP. Unknown → True."""
    if edition is None:
        return True
    return not str(edition).strip().lower().startswith("core")


def valid_port(value: Any) -> int:
    """The registry ``PortNumber`` if it is a usable TCP port (1–65535), else 3389."""
    if isinstance(value, bool) or not isinstance(value, int):
        return DEFAULT_PORT
    return value if 1 <= value <= 65535 else DEFAULT_PORT


def build_string(current_build: Any, ubr: Any) -> str | None:
    """``CurrentBuild.UBR`` (``26300.10075``); the build alone when UBR is missing; None without a build."""
    if current_build is None or str(current_build).strip() == "":
        return None
    build = str(current_build).strip()
    if isinstance(ubr, int) and not isinstance(ubr, bool):
        return f"{build}.{ubr}"
    return build


# --- the tunnel -----------------------------------------------------------------------------------------------


def valid_session_id(value: Any) -> bool:
    return isinstance(value, str) and SESSION_ID_RE.fullmatch(value) is not None


def valid_token(value: Any) -> bool:
    return isinstance(value, str) and TOKEN_RE.fullmatch(value) is not None


def tunnel_url(server_url: str, session_id: str) -> str:
    """``ws(s)://<the agent's own server>/<base path>/ws/agent/tunnel/<session_id>``. The host, port and scheme
    always come from the agent's config: there is no way to point a tunnel anywhere else."""
    if not valid_session_id(session_id):
        raise ValueError("bad session id")
    return ws_url(server_url, TUNNEL_PATH.format(session_id=session_id))


def short_id(session_id: str) -> str:
    """What the log shows of a session id: its first 8 chars."""
    return str(session_id)[:8]


# --- the session detector -------------------------------------------------------------------------------------


def state_name(code: Any) -> str:
    if code == WTS_ACTIVE:
        return "active"
    if code == WTS_DISCONNECTED:
        return "disconnected"
    return "other"


def protocol_name(code: Any) -> str:
    if code == PROTOCOL_CONSOLE:
        return "console"
    if code == PROTOCOL_RDP:
        return "rdp"
    return "other"


def lock_state(flags: Any) -> bool | None:
    """``SessionFlags`` → locked? None when unknown (``WTS_SESSIONSTATE_UNKNOWN`` or unreadable)."""
    if flags == WTS_SESSIONSTATE_LOCK:
        return True
    if flags == WTS_SESSIONSTATE_UNLOCK:
        return False
    return None


def client_address(value: Any) -> str | None:
    """``WTSClientAddress`` as text. pywin32 gives ``{"AddressFamily": n, "Address": (20 bytes)}``; the IP starts
    at byte 2 (IPv4: 4 bytes, IPv6: 16). An already-formatted string passes through. Empty/unknown → None."""
    if isinstance(value, str):
        text = value.strip()
        return text or None
    if not isinstance(value, dict):
        return None
    family = value.get("AddressFamily")
    raw = value.get("Address")
    try:
        data = bytes(int(b) & 0xFF for b in (raw or ()))
    except (TypeError, ValueError):
        return None
    try:
        if family == AF_INET and len(data) >= 6:
            addr = ipaddress.IPv4Address(data[2:6])
        elif family == AF_INET6 and len(data) >= 18:
            addr = ipaddress.IPv6Address(data[2:18])
        else:
            return None
    except ValueError:
        return None
    if addr.is_unspecified:
        return None
    return str(addr)


def _text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def is_ours(client_name: str | None, client_addr: str | None) -> bool:
    """Our viewer's session: client name ``LPVE-WEB`` (any case) **and** a loopback address (our agent tunnel)."""
    name = _text(client_name)
    addr = _text(client_addr)
    if name is None or addr is None:
        return False
    return name.upper() == OUR_CLIENT_NAME and addr.lower() in OUR_CLIENT_ADDRS


def session_from_raw(raw: dict[str, Any]) -> dict[str, Any] | None:
    """One WTS session as the §16.4.3 Session object, or None when it isn't listed (id 0, or no user: the
    console's sign-in screen and listeners). ``raw`` keys: id, state, user, domain, protocol, client_name,
    client_address, flags (each may be missing or None when it couldn't be read)."""
    try:
        sid = int(raw.get("id"))
    except (TypeError, ValueError):
        return None
    user = _text(raw.get("user"))
    if sid <= 0 or user is None:
        return None
    domain = _text(raw.get("domain"))
    client_name = _text(raw.get("client_name"))
    client_addr = client_address(raw.get("client_address"))
    return {
        "id": sid,
        "user": f"{domain}\\{user}" if domain else user,
        "state": state_name(raw.get("state")),
        "protocol": protocol_name(raw.get("protocol")),
        "client_name": client_name,
        "client_addr": client_addr,
        "locked": lock_state(raw.get("flags")),
        "ours": is_ours(client_name, client_addr),
    }


def blocking_sessions(sessions: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """D3: only an Active session that isn't ours blocks. Disconnected (or other) sessions never do."""
    return [s for s in sessions if s.get("state") == "active" and not s.get("ours")]


# --- messages -------------------------------------------------------------------------------------------------


def describe_session(session: dict[str, Any]) -> str:
    """``<user> is active at the console`` / ``<user> is active over RDP from <client_name> (<client_addr>)``."""
    user = session.get("user") or "someone"
    protocol = session.get("protocol")
    if protocol == "console":
        return f"{user} is active at the console"
    if protocol == "rdp":
        name = session.get("client_name")
        addr = session.get("client_addr")
        if name and addr:
            where = f"{name} ({addr})"
        else:
            where = name or addr or "an unknown client"
        return f"{user} is active over RDP from {where}"
    return f"{user} is active in session {session.get('id')}"


def session_active_message(blocking: list[dict[str, Any]]) -> str:
    return "; ".join(describe_session(s) for s in blocking) or "someone is using the machine"


def unreachable_message(port: int) -> str:
    return f"Remote Desktop isn't listening on 127.0.0.1:{port}"
