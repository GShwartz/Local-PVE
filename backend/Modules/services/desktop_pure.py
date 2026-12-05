"""
Pure helpers for Remote Desktop in the browser (docs/REMOTE_DESKTOP_DESIGN.md §16). No I/O, no DB, no Proxmox:
target parsing and keys, session ids and single-use tokens, session states, the "who is at the machine" rule (D3),
X.224 parsing (confirm, `mstshash` cookie), the close reason -> RDCleanPath error table (§16.5.4), the plain-HTTP
address rule, the certificate subject CN, and the verdict a preflight dict gives (§16.5.2).

Offline check: .claude/scripts/check_desktop.py.
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import re
import secrets
import uuid
from typing import Any, Dict, Iterable, List, Optional, Tuple

from Modules.services import rdcleanpath as rcp

# ── constants (§16.1) ────────────────────────────────────────────────────────

CLIENT_NAME = "LPVE-WEB"
OURS_ADDRS = ("127.0.0.1", "::1")
DIRECT_PORT = 3389
SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{16,64}$")
TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{32,128}$")
SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
NODE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.-]{0,63}$")
TARGET_KEY_RE = re.compile(
    r"^(agent:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
    r"|vm:[A-Za-z0-9][A-Za-z0-9.-]{0,63}/[1-9][0-9]{0,8})$")

CONNECT_TOKEN_TTL_S = 30.0
TUNNEL_TOKEN_TTL_S = 30.0
FIRST_PDU_TIMEOUT_S = 5.0
FIRST_PDU_MAX = 8 * 1024
TUNNEL_JOB_DEADLINE_S = 30.0
PAIR_WAIT_S = 20.0
X224_TIMEOUT_S = 5.0
X224_MAX = 512
TLS_TIMEOUT_S = 10.0
AGENT_WAIT_S = 20.0
PROBE_TIMEOUT_S = 1.0
PROBE_MAX_IPS = 4
IDLE_S = 30 * 60.0
MAX_DURATION_S = 8 * 3600.0
HEARTBEAT_LOST_S = 180.0
RETENTION_S = 15 * 60.0
FRAME_MAX = 1024 * 1024
READ_CHUNK = 64 * 1024
MAX_PER_TARGET = 1
MAX_PER_CALLER = 3
OBSERVED_TTL_S = 10 * 60.0
SESSIONS_KEEP = 20  # an agent error's `sessions` list (agent_hub keeps at most this many)

# ── states and reasons (§16.2) ───────────────────────────────────────────────

STATES = ("created", "connecting", "live", "closed")
OPEN_STATES = ("created", "connecting", "live")
_NEXT = {"created": {"connecting", "closed"}, "connecting": {"live", "closed"}, "live": {"closed"}, "closed": set()}

REASONS = (
    "viewer_closed", "target_closed", "taken_over", "idle", "max_duration", "agent_offline", "revoked", "expired",
    "token_rejected", "cert_mismatch", "session_active", "unreachable", "tunnel_failed", "tls_failed",
    "negotiation_failed", "failed",
)
DELETE_REASONS = ("viewer_closed", "idle")


def can_transition(old: str, new: str) -> bool:
    return new in _NEXT.get(old, set())


# ── errors (§16.2) ───────────────────────────────────────────────────────────

class DesktopError(Exception):
    """A REST refusal: HTTP status + `{"detail": {"code", "message", ...extra}}`."""

    def __init__(self, status: int, code: str, message: str, **extra: Any):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.extra = extra

    def detail(self) -> Dict[str, Any]:
        return {"code": self.code, "message": self.message, **self.extra}


# HTTP status of each verdict code (what POST /desktop/sessions answers).
VERDICT_STATUS = {
    "not_supported": 400, "home_edition": 400, "agent_offline": 409, "rdp_disabled": 409,
    "rdp_not_listening": 409, "session_active": 409, "in_use": 409, "users_signed_in": 409, "no_route": 409,
}
VERDICT_MESSAGES = {
    "not_supported": "Remote Desktop needs agent 2.6.0 or later on Windows.",
    "home_edition": "Windows Home can't host Remote Desktop.",
    "agent_offline": "The agent is offline.",
    "rdp_disabled": "Remote Desktop is off on this machine.",
    "rdp_not_listening": "Remote Desktop is on but not listening.",
    "session_active": "Someone is using the machine.",
    "in_use": "Another admin is viewing this machine.",
    # Direct LAN path (no agent): the user's decision (2026-12-05) overrides §16's "Connect anyway": refuse while the
    # QEMU guest agent lists anyone signed in, or when the list can't be read.
    "users_signed_in": ("Someone is signed in to this VM (or the QEMU guest agent can't tell), so the direct path is "
                        "refused. Install the Local-PVE agent on the VM for the precise Active/Disconnected check."),
    "no_route": "There is no Remote Desktop path to this VM.",
}


# ── targets ──────────────────────────────────────────────────────────────────

def _bad(message: str) -> DesktopError:
    return DesktopError(400, "bad_target", message)


def parse_target(obj: Any) -> Dict[str, Any]:
    """`{"kind": "agent", "agent_id"}` or `{"kind": "vm", "node", "vmid", "host"?}` -> a clean dict.
    Raises DesktopError 400 bad_target."""
    if not isinstance(obj, dict):
        raise _bad("target must be an object")
    kind = obj.get("kind")
    if kind == "agent":
        aid = obj.get("agent_id")
        try:
            return {"kind": "agent", "agent_id": str(uuid.UUID(str(aid)))}
        except (ValueError, TypeError, AttributeError):
            raise _bad("agent_id must be a UUID")
    if kind == "vm":
        node = obj.get("node")
        if not isinstance(node, str) or not NODE_RE.match(node):
            raise _bad("node is invalid")
        vmid = obj.get("vmid")
        if isinstance(vmid, str) and vmid.isdigit():
            vmid = int(vmid)
        if isinstance(vmid, bool) or not isinstance(vmid, int) or not 1 <= vmid <= 999_999_999:
            raise _bad("vmid is invalid")
        out: Dict[str, Any] = {"kind": "vm", "node": node, "vmid": vmid}
        host = obj.get("host")
        if host not in (None, ""):
            try:
                out["host"] = str(ipaddress.IPv4Address(str(host).strip()))
            except (ValueError, TypeError):
                raise _bad("host must be an IPv4 address")
        return out
    raise _bad("kind must be agent or vm")


def target_key(target: Dict[str, Any]) -> str:
    if target["kind"] == "agent":
        return f"agent:{target['agent_id']}"
    return f"vm:{target['node']}/{int(target['vmid'])}"


def valid_target_key(key: Any) -> bool:
    return isinstance(key, str) and bool(TARGET_KEY_RE.match(key))


def valid_sha256(value: Any) -> bool:
    return isinstance(value, str) and bool(SHA256_RE.match(value))


# ── ids and tokens ───────────────────────────────────────────────────────────

def new_session_id() -> str:
    return secrets.token_urlsafe(16)


def new_token() -> str:
    return secrets.token_urlsafe(32)


def valid_session_id(value: Any) -> bool:
    return isinstance(value, str) and bool(SESSION_ID_RE.match(value))


def valid_token(value: Any) -> bool:
    return isinstance(value, str) and bool(TOKEN_RE.match(value))


def token_hash(token: str) -> str:
    return hashlib.sha256((token or "").encode("utf-8")).hexdigest()


def token_matches(token: Any, expected_hash: Optional[str]) -> bool:
    """Constant-time; False for a malformed token or no stored hash."""
    if not expected_hash or not valid_token(token):
        return False
    return hmac.compare_digest(token_hash(token), expected_hash)


# ── who is at the machine (§6.3, D3) ─────────────────────────────────────────

def is_ours(client_name: Any, client_addr: Any) -> bool:
    """Our viewer: client name LPVE-WEB (case-insensitive) from the agent tunnel's loopback address."""
    name = (client_name or "").strip() if isinstance(client_name, str) else ""
    addr = (client_addr or "").strip() if isinstance(client_addr, str) else ""
    return name.upper() == CLIENT_NAME and addr in OURS_ADDRS


def _session(s: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(s, dict):
        return None

    def text(k: str, limit: int = 256) -> Optional[str]:
        v = s.get(k)
        return v[:limit] if isinstance(v, str) and v else None

    state = s.get("state") if s.get("state") in ("active", "disconnected", "other") else "other"
    proto = s.get("protocol") if s.get("protocol") in ("console", "rdp", "other") else "other"
    sid = s.get("id")
    locked = s.get("locked")
    out = {
        "id": sid if isinstance(sid, int) and not isinstance(sid, bool) else None,
        "user": text("user") or "",
        "state": state,
        "protocol": proto,
        "client_name": text("client_name", 64),
        "client_addr": text("client_addr", 64),
        "locked": locked if isinstance(locked, bool) else None,
    }
    out["ours"] = is_ours(out["client_name"], out["client_addr"])
    return out


def normalize_sessions(sessions: Any, limit: int = 64) -> List[Dict[str, Any]]:
    """The agent's session list (§16.4.3), cleaned; `ours` recomputed here (the backend's own rule)."""
    out: List[Dict[str, Any]] = []
    for s in sessions if isinstance(sessions, list) else []:
        n = _session(s)
        if n is not None:
            out.append(n)
        if len(out) >= limit:
            break
    return out


def blocking_sessions(sessions: Iterable[Dict[str, Any]], viewer_live: bool = True) -> List[Dict[str, Any]]:
    """Active and not ours (D3). Disconnected sessions and our own viewer's never block.

    `viewer_live=False`: the backend has no live viewer on this target, so a session that only *claims* to be ours
    (client name and address are reported by the RDP client itself and can be faked) blocks like any other."""
    out = []
    for s in normalize_sessions(list(sessions or [])):
        if not viewer_live:
            s["ours"] = False
        if s["state"] == "active" and not s["ours"]:
            out.append(s)
    return out


def normalize_rdp_status(result: Any) -> Dict[str, Any]:
    """An `rdp.status` result (§16.4.3) with defaults for fields older agents don't send."""
    r = dict(result) if isinstance(result, dict) else {}
    port = r.get("port")
    r["port"] = port if isinstance(port, int) and not isinstance(port, bool) and 1 <= port <= 65535 else DIRECT_PORT
    r["enabled"] = r.get("enabled") is True
    can = r.get("can_host")
    if not isinstance(can, bool):
        edition = r.get("edition")
        can = not (isinstance(edition, str) and edition.startswith("Core"))
    r["can_host"] = can
    r["listening"] = r.get("listening") is True
    r["sessions"] = normalize_sessions(r.get("sessions"))
    return r


# ── X.224 ────────────────────────────────────────────────────────────────────

RDP_NEG_RSP = 0x02
RDP_NEG_FAILURE = 0x03
TLS_PROTOCOLS = (1, 2, 8)  # PROTOCOL_SSL, PROTOCOL_HYBRID, PROTOCOL_HYBRID_EX


def tpkt_length(header: bytes) -> int:
    """TPKT total length from the first 4 bytes; ValueError if it isn't a TPKT header."""
    if len(header) < 4 or header[0] != 3:
        raise ValueError("not a TPKT header")
    return int.from_bytes(header[2:4], "big")


def valid_x224_request(pdu: Any) -> bool:
    """A TPKT-framed X.224 Connection Request (code 0xE0) of a sane size."""
    if not isinstance(pdu, (bytes, bytearray)) or not 11 <= len(pdu) <= X224_MAX:
        return False
    try:
        return tpkt_length(pdu) == len(pdu) and pdu[5] & 0xF0 == 0xE0
    except ValueError:
        return False


def parse_x224_confirm(cc: bytes) -> Tuple[int, Optional[int]]:
    """(neg_type, selected protocol or failure code) from a TPKT-framed X.224 Connection Confirm.
    (0, None) when there is no RDP_NEG_RSP/FAILURE (standard RDP security). ValueError if it isn't a confirm."""
    if len(cc) < 11 or cc[0] != 3 or tpkt_length(cc) != len(cc) or cc[5] & 0xF0 != 0xD0:
        raise ValueError("not an X.224 connection confirm")
    if len(cc) < 19:
        return 0, None
    return cc[11], int.from_bytes(cc[15:19], "little")


def confirm_ok(cc: bytes) -> bool:
    """The target accepted, with a protocol that runs over TLS (1, 2 or 8)."""
    neg, value = parse_x224_confirm(cc)
    return neg == RDP_NEG_RSP and value in TLS_PROTOCOLS


_COOKIE = b"Cookie: mstshash="


def mstshash_user(x224: Any) -> Optional[str]:
    """The user name the client put in the X.224 request cookie (≤ 64 printable ASCII chars), else None."""
    if not isinstance(x224, (bytes, bytearray)):
        return None
    i = bytes(x224).find(_COOKIE)
    if i < 0:
        return None
    start = i + len(_COOKIE)
    end = bytes(x224).find(b"\r\n", start)
    if end < 0:
        return None
    raw = bytes(x224[start:end])
    if not 1 <= len(raw) <= 64 or not all(0x20 < b < 0x7F for b in raw):
        return None
    return raw.decode("ascii")


# ── close reason -> RDCleanPath error PDU (§16.5.4) ──────────────────────────

_ERROR_TABLE = {
    "token_rejected": (rcp.GENERAL_ERROR, 403),
    "expired": (rcp.GENERAL_ERROR, 403),
    "unknown_session": (rcp.GENERAL_ERROR, 404),
    "bad_request": (rcp.GENERAL_ERROR, 400),
    "revoked": (rcp.GENERAL_ERROR, 401),
    "session_active": (rcp.GENERAL_ERROR, 423),
    "cert_mismatch": (rcp.GENERAL_ERROR, 495),
    "unreachable": (rcp.TARGET_UNREACHABLE, None),
    "agent_offline": (rcp.TARGET_UNREACHABLE, None),
    "tunnel_failed": (rcp.TARGET_UNREACHABLE, None),
    "tls_failed": (rcp.TLS_HANDSHAKE_FAILED, None),
    "negotiation_failed": (rcp.NEGOTIATION_ERROR, None),
    "failed": (rcp.GENERAL_ERROR, 500),
}


def error_spec(reason: str) -> Tuple[int, Optional[int]]:
    """(error_code, http_status_code) for a close reason; anything not in the table -> GENERAL + 500."""
    return _ERROR_TABLE.get(reason, (rcp.GENERAL_ERROR, 500))


def error_pdu(reason: str, *, wsa: Optional[int] = None, confirm: Optional[bytes] = None) -> bytes:
    code, http = error_spec(reason)
    if code == rcp.NEGOTIATION_ERROR:
        if confirm:
            return rcp.negotiation_error(confirm)
        return rcp.error(rcp.NEGOTIATION_ERROR)
    if code == rcp.TARGET_UNREACHABLE:
        return rcp.error(code, wsa=wsa if isinstance(wsa, int) and wsa > 0 else None)
    return rcp.error(code, http=http)


# ── plain HTTP from a public address (D8) ────────────────────────────────────

def private_or_loopback(host: Any) -> bool:
    """True for a private (RFC 1918, ULA, ...) or loopback address. Anything unparseable -> False."""
    if not isinstance(host, str) or not host:
        return False
    h = host.strip().strip("[]")
    try:
        ip = ipaddress.ip_address(h.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return bool(ip.is_loopback or ip.is_private) and not ip.is_unspecified


def plain_http_public(scheme: str, client_host: Any) -> bool:
    return (scheme or "").lower() == "http" and not private_or_loopback(client_host)


# ── certificates ─────────────────────────────────────────────────────────────

_CN_OID = b"\x55\x04\x03"


def cert_sha256(der: bytes) -> str:
    return hashlib.sha256(der).hexdigest()


def cert_subject_cn(der: Any) -> Optional[str]:
    """The leaf's subject CN (≤ 256 chars) from DER, without a crypto library. None if it can't be read."""
    try:
        _, cert, _ = rcp.read_tlv(bytes(der))
        _, tbs, _ = rcp.read_tlv(cert)
        pos, fields = 0, []
        while pos < len(tbs):
            tag, val, pos = rcp.read_tlv(tbs, pos)
            fields.append((tag, val))
        if fields and fields[0][0] == 0xA0:  # [0] version
            fields = fields[1:]
        subject = fields[4][1]  # serial, signature, issuer, validity, subject
        pos, cn = 0, None
        while pos < len(subject):
            _, rdn, pos = rcp.read_tlv(subject, pos)  # SET
            p2 = 0
            while p2 < len(rdn):
                _, atv, p2 = rcp.read_tlv(rdn, p2)  # SEQUENCE { OID, value }
                otag, oid, nxt = rcp.read_tlv(atv)
                if otag == 0x06 and oid == _CN_OID:
                    _, value, _ = rcp.read_tlv(atv, nxt)
                    cn = value.decode("utf-8", "replace")
        return cn[:256] if cn else None
    except (rcp.DerError, IndexError, ValueError):
        return None


# ── verdict (§16.5.2) ────────────────────────────────────────────────────────

def verdict_blockers(pre: Dict[str, Any]) -> List[str]:
    """Every verdict code that applies to a preflight dict, in the order a POST checks them."""
    route = pre.get("route")
    agent = pre.get("agent")
    rdp = pre.get("rdp")
    if route == "console":  # VM targets only: an agent target always has route "agent"
        return ["no_route"]
    out: List[str] = []
    if route == "agent":
        # `_agent_windows` is internal (the routes strip `_` keys before answering).
        if agent is None or pre.get("_agent_windows") is False:
            return ["not_supported"]
        if not agent.get("online"):
            return ["agent_offline"]
        if not agent.get("capable"):
            return ["not_supported"]
        if rdp is None:
            return ["agent_offline"]
        if rdp.get("can_host") is False:
            return ["home_edition"]
        if not rdp.get("enabled"):
            return ["rdp_disabled"]
        if not rdp.get("listening"):
            return ["rdp_not_listening"]
        if pre.get("blocking"):
            out.append("session_active")
    if pre.get("in_use"):
        out.append("in_use")
    if route == "direct":
        direct = pre.get("direct") or {}
        signed = direct.get("signed_in")
        if signed is None or len(signed) > 0:
            out.append("users_signed_in")  # no override (user's decision 2026-12-05)
    return out


def verdict(pre: Dict[str, Any], *, takeover: bool = False) -> str:
    """'ok' or the first code a POST would answer; only `in_use` passes (with takeover). `users_signed_in` (direct
    path) has no override: §16's `confirm_needed` / `ack_unknown_sessions` was replaced by the user's decision."""
    for code in verdict_blockers(pre):
        if code == "in_use" and takeover:
            continue
        return code
    return "ok"


def verdict_error(code: str, pre: Dict[str, Any]) -> DesktopError:
    """The REST error for a verdict code, with its extra fields."""
    extra: Dict[str, Any] = {}
    if code == "session_active":
        extra["sessions"] = pre.get("blocking") or []
    elif code == "in_use":
        extra["in_use"] = pre.get("in_use")
    elif code == "users_signed_in":
        extra["signed_in"] = (pre.get("direct") or {}).get("signed_in")
    elif code == "no_route":
        extra["reason"] = pre.get("console_reason") or "no_rdp"
    return DesktopError(VERDICT_STATUS.get(code, 409), code, VERDICT_MESSAGES.get(code, code), **extra)


def blocking_message(sessions: List[Dict[str, Any]]) -> str:
    parts = []
    for s in sessions[:3]:
        if s.get("protocol") == "console":
            parts.append(f"{s.get('user') or 'someone'} is active at the console")
        else:
            parts.append(f"{s.get('user') or 'someone'} is connected over RDP from "
                         f"{s.get('client_name') or '?'} ({s.get('client_addr') or '?'})")
    return "; ".join(parts) or "Someone is using the machine."
