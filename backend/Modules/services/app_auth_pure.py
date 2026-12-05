"""
Pure helpers for sign-in without Proxmox (no I/O; offline check: .claude/scripts/check_offline_login.py).

Two ways in when Proxmox can't be used, both giving an **agents-only** app session:
- a *remembered* Proxmox login: after each successful Proxmox sign-in the backend keeps a salted,
  slow hash of that password and the user's role. Only used while Proxmox is **unreachable**
  (connection error / timeout / gateway error), never after a Proxmox 401, and only for
  REMEMBERED_MAX_AGE_DAYS after the last successful Proxmox sign-in.
- a *local* agent-only account (table `local_accounts`), created by an admin; with or without Proxmox.

Passwords: scrypt (N=2^16, r=8, p=2, 16-byte salt, 32-byte key; an OWASP-listed setting), stored as
`scrypt$16$8$2$<salt b64>$<key b64>`. Never the plaintext, never logged.

App session tokens: `LPVE:` + 32 random bytes (url-safe base64). The client keeps it where a Proxmox
ticket goes (the `ticket` query param), so the frontend's ticket handling is unchanged; the prefix
tells them apart (Proxmox tickets start with `PVE:`). Stored as sha256 hex. Idle timeout 30 min,
absolute lifetime 12 h.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re
import secrets
import time
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple
from urllib.parse import parse_qs

APP_TOKEN_PREFIX = "LPVE:"
APP_CSRF_PLACEHOLDER = "lpve-app-session"   # the frontend sends a csrf_token with every request
SESSION_IDLE = timedelta(minutes=30)
SESSION_MAX_AGE = timedelta(hours=12)
SESSION_TOUCH_EVERY = timedelta(seconds=60)  # last_used_at is written at most this often

ROLES = ("admin", "operator", "viewer")
MODES = ("pve", "agent", "admin")
SESSION_KINDS = ("local", "offline")

# scrypt cost: N = 2**_LOG_N. 64 MiB of memory per hash (128 * N * r).
_LOG_N, _R, _P, _DKLEN = 16, 8, 2, 32
_MAXMEM = 256 * 1024 * 1024

LOCAL_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
LOCAL_RESERVED = {"root", "app"}  # plus the PROXMOX_USER service account's name
MIN_PASSWORD = 8
MAX_PASSWORD = 1024


class AuthPayloadError(ValueError):
    """A request value is not acceptable (→ HTTP 400)."""


# ── settings ─────────────────────────────────────────────────────────────────

def remembered_max_age_days() -> int:
    """OFFLINE_LOGIN_DAYS (default 30). 0 turns remembered logins off (nothing is stored or used)."""
    try:
        days = int(os.getenv("OFFLINE_LOGIN_DAYS", "30"))
    except ValueError:
        days = 30
    return max(0, min(days, 365))


# ── password hashing ─────────────────────────────────────────────────────────

def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def hash_password(password: str, *, log_n: int = _LOG_N, r: int = _R, p: int = _P) -> str:
    """Salted scrypt hash in a self-describing string. Slow on purpose (~0.2 s)."""
    if not isinstance(password, str) or not password:
        raise AuthPayloadError("Empty password")
    salt = os.urandom(16)
    key = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2 ** log_n, r=r, p=p, dklen=_DKLEN, maxmem=_MAXMEM)
    return f"scrypt${log_n}${r}${p}${_b64(salt)}${_b64(key)}"


def verify_password(password: str, stored: Optional[str]) -> bool:
    """Constant-time check against hash_password's output. False for anything malformed."""
    if not isinstance(password, str) or not password or not stored:
        return False
    try:
        algo, log_n, r, p, salt, key = stored.split("$")
        if algo != "scrypt":
            return False
        log_n, r, p = int(log_n), int(r), int(p)
        if not (10 <= log_n <= 20 and 1 <= r <= 16 and 1 <= p <= 16):
            return False
        expected = _unb64(key)
        got = hashlib.scrypt(password.encode("utf-8"), salt=_unb64(salt), n=2 ** log_n, r=r, p=p,
                             dklen=len(expected), maxmem=_MAXMEM)
    except (ValueError, TypeError, MemoryError):
        return False
    return hmac.compare_digest(got, expected)


# ── app session tokens ───────────────────────────────────────────────────────

def is_app_token(ticket: Optional[str]) -> bool:
    return isinstance(ticket, str) and ticket.startswith(APP_TOKEN_PREFIX)


def new_app_token() -> Tuple[str, str]:
    """(token for the client, sha256 hex for the DB)."""
    token = APP_TOKEN_PREFIX + secrets.token_urlsafe(32)
    return token, token_hash(token)


def token_hash(token: str) -> str:
    return hashlib.sha256((token or "").encode()).hexdigest()


def session_expiry(created_at: datetime, last_used_at: datetime) -> datetime:
    """When a session stops working: 30 min after its last use, at most 12 h after it began."""
    return min(last_used_at + SESSION_IDLE, created_at + SESSION_MAX_AGE)


def session_usable(row: Optional[Dict], now: datetime) -> bool:
    if not row or row.get("revoked"):
        return False
    return now < session_expiry(_aware(row["created_at"]), _aware(row["last_used_at"]))


def needs_touch(row: Dict, now: datetime) -> bool:
    return now - _aware(row["last_used_at"]) >= SESSION_TOUCH_EVERY


def _aware(dt: datetime) -> datetime:
    """SQLite hands back naive datetimes; everything here is UTC."""
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


# ── remembered logins ────────────────────────────────────────────────────────

def remembered_usable(row: Optional[Dict], now: datetime, max_age_days: Optional[int] = None) -> bool:
    days = remembered_max_age_days() if max_age_days is None else max_age_days
    if not row or days <= 0 or not row.get("last_success_at"):
        return False
    return now - _aware(row["last_success_at"]) <= timedelta(days=days)


# ── local accounts ───────────────────────────────────────────────────────────

def check_local_name(name: str) -> str:
    name = (name or "").strip()
    if not LOCAL_NAME_RE.match(name):
        raise AuthPayloadError("User name: up to 64 letters, digits, '.', '_' or '-', starting with a letter or digit (no spaces or '@').")
    service = os.getenv("PROXMOX_USER", "app@pve").partition("@")[0].lower()
    if name.lower() in LOCAL_RESERVED or name.lower() == service:
        raise AuthPayloadError(f"'{name}' is reserved.")
    return name


def check_new_password(password: str) -> str:
    if not isinstance(password, str) or len(password) < MIN_PASSWORD:
        raise AuthPayloadError(f"Password: at least {MIN_PASSWORD} characters.")
    if len(password) > MAX_PASSWORD:
        raise AuthPayloadError("Password: too long.")
    return password


def check_role(role: str) -> str:
    if role not in ROLES:
        raise AuthPayloadError("Role: admin, operator or viewer.")
    return role


def check_mode(mode: str) -> str:
    if mode not in MODES:
        raise AuthPayloadError("Mode: pve, agent or admin.")
    return mode


# ── failed-attempt throttle (offline and local sign-in only) ─────────────────

class FailureThrottle:
    """At most `limit` failed offline/local checks per name in `window_s`; then refuse until the window passes.
    In memory (single backend process). Proxmox sign-ins are not throttled here."""

    def __init__(self, limit: int = 10, window_s: float = 600.0):
        self.limit, self.window_s = limit, window_s
        self._fails: Dict[str, List[float]] = {}

    def _recent(self, key: str, now: float) -> List[float]:
        fails = [t for t in self._fails.get(key, []) if now - t < self.window_s]
        if fails:
            self._fails[key] = fails
        else:
            self._fails.pop(key, None)
        return fails

    def blocked(self, name: str, now: Optional[float] = None) -> bool:
        now = time.monotonic() if now is None else now
        return len(self._recent((name or "").lower(), now)) >= self.limit

    def fail(self, name: str, now: Optional[float] = None) -> None:
        now = time.monotonic() if now is None else now
        key = (name or "").lower()
        self._fails[key] = self._recent(key, now) + [now]
        if len(self._fails) > 5000:  # bound memory
            self._fails.pop(next(iter(self._fails)))

    def reset(self, name: str) -> None:
        self._fails.pop((name or "").lower(), None)


# ── which routes an app session may reach ────────────────────────────────────

# App sessions carry no Proxmox ticket, so they may only reach routes that don't proxy Proxmox.
# Everything else (VMs, firewall, console, SSH relay, Proxmox users...) answers 403 for them.
APP_SESSION_PREFIXES = (
    "/agents", "/agent-settings", "/user/preferences", "/audit-log", "/local-accounts",
    "/remembered-logins", "/auth/renew", "/auth/logout", "/auth/mode-switch", "/auth/status", "/auth/me",
    "/desktop",  # Remote Desktop: agent targets only for app sessions (VM targets answer 403 needs_proxmox)
    "/db-settings",  # Settings → Database (no Proxmox calls)
)
APP_SESSION_EXACT = {"/users"}  # the legacy app-account list (DB only)


def app_session_allowed(path: str) -> bool:
    if path in APP_SESSION_EXACT:
        return True
    return any(path == p or path.startswith(p + "/") for p in APP_SESSION_PREFIXES)


def ticket_from_query(query_string: bytes) -> Optional[str]:
    try:
        values = parse_qs(query_string.decode("latin-1"), keep_blank_values=True).get("ticket")
    except Exception:
        return None
    return values[0] if values else None


def utcnow() -> datetime:
    return datetime.now(timezone.utc)
