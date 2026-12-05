"""
Remote Desktop sessions and certificate pins (docs/REMOTE_DESKTOP_DESIGN.md §16.5.5, §16.5.7).

- `DesktopSessions` (`sessions`, in memory, single process like the agent hub): the session records, the live
  index by target key and by creator, single-use token checks, and one idempotent `close(session, reason)` that
  wakes the relay and writes `desktop_close`. A background sweep (every 15 s) expires unused connect tokens (30 s),
  closes idle (30 min), too-long (8 h) and heartbeat-lost (180 s) sessions, and drops closed records after 15 min.
- Certificates the gateway saw but didn't accept (pin mismatch) are kept 10 min so an admin can trust exactly
  that fingerprint (`observe` / `observed`).
- `get_pin_store()`: the `rdp_cert_pins` table (SQL) or an in-memory store (set by the offline check).

Audit rows go through the agent store's `audit()` (the store the route used when it created the session).
Nothing here ever keeps a token in clear: only SHA-256 hashes.
"""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from Modules.services import desktop_pure as D

SWEEP_EVERY_S = 15.0


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _log():
    try:
        from main import logger
        return logger
    except Exception:  # pragma: no cover - the offline check has no main logger
        import logging
        return logging.getLogger("desktop")


class SessionClosed(Exception):
    """The session closed while something waited on it (e.g. the tunnel pairing)."""


@dataclass(eq=False)
class DesktopSession:
    id: str
    route: str                      # agent | direct
    target: Dict[str, Any]          # the public target object (preflight `target`)
    target_key: str
    created_by: Optional[str]
    caller_session: str             # proxmox | local | offline
    agent_id: Optional[str] = None
    agent_name: Optional[str] = None
    host: Optional[str] = None
    port: Optional[int] = None
    node: Optional[str] = None
    vmid: Optional[int] = None
    takeover: bool = False
    state: str = "created"
    reason: Optional[str] = None
    message: Optional[str] = None
    created_at: datetime = field(default_factory=_now)
    connected_at: Optional[datetime] = None
    ended_at: Optional[datetime] = None
    created_mono: float = field(default_factory=time.monotonic)
    ended_mono: Optional[float] = None
    last_input: float = field(default_factory=time.monotonic)
    last_heartbeat: float = field(default_factory=time.monotonic)
    bytes_to_target: int = 0
    bytes_from_target: int = 0
    rdp_user: Optional[str] = None
    connect_token_hash: Optional[str] = None
    tunnel_token_hash: Optional[str] = None
    tunnel_token_at: Optional[float] = None
    tunnel_token_used: bool = False
    tunnel_future: Optional[asyncio.Future] = None
    tunnel_done: Optional[asyncio.Event] = None
    job_id: Optional[str] = None
    cert_pinned: Optional[str] = None
    cert_presented: Optional[str] = None
    sessions: Optional[List[Dict[str, Any]]] = None   # the blocking sessions, for `session_active`
    reached_connecting: bool = False
    close_event: asyncio.Event = field(default_factory=asyncio.Event)
    audit_store: Any = None

    @property
    def open(self) -> bool:
        return self.state in D.OPEN_STATES

    def to_dict(self) -> Dict[str, Any]:
        """GET /desktop/sessions/{id} (§16.5.2)."""
        cert = None
        if self.cert_pinned or self.cert_presented:
            cert = {"pinned_sha256": self.cert_pinned, "presented_sha256": self.cert_presented}
        return {
            "session_id": self.id, "state": self.state, "reason": self.reason, "message": self.message,
            "route": self.route, "target": self.target, "created_by": self.created_by,
            "created_at": self.created_at, "connected_at": self.connected_at, "ended_at": self.ended_at,
            "bytes_to_target": self.bytes_to_target, "bytes_from_target": self.bytes_from_target,
            "rdp_user": self.rdp_user, "cert": cert,
            "sessions": self.sessions if self.reason == "session_active" else None,
        }

    def in_use_view(self) -> Dict[str, Any]:
        return {"session_id": self.id, "by": self.created_by, "since": self.created_at, "state": self.state}


class DesktopSessions:
    def __init__(self) -> None:
        self.sessions: Dict[str, DesktopSession] = {}
        self._sweeper: Optional[asyncio.Task] = None
        self._sweeper_loop: Any = None
        self.observed: Dict[str, Dict[str, Dict[str, Any]]] = {}

    # ── records ──────────────────────────────────────────────────────────────

    def create(self, **fields: Any) -> DesktopSession:
        sid = fields.pop("id", None) or D.new_session_id()
        while sid in self.sessions:
            sid = D.new_session_id()
        s = DesktopSession(id=sid, **fields)
        self.sessions[sid] = s
        self.ensure_sweeper()
        return s

    def get(self, session_id: str) -> Optional[DesktopSession]:
        self.purge()
        return self.sessions.get(session_id) if isinstance(session_id, str) else None

    def live_for_target(self, key: str) -> Optional[DesktopSession]:
        for s in self.sessions.values():
            if s.open and s.target_key == key:
                return s
        return None

    def live_for_creator(self, username: Optional[str]) -> List[DesktopSession]:
        return [s for s in self.sessions.values() if s.open and s.created_by == username]

    def purge(self, now: Optional[float] = None) -> None:
        now = time.monotonic() if now is None else now
        for sid in [sid for sid, s in self.sessions.items()
                    if not s.open and s.ended_mono is not None and now - s.ended_mono > D.RETENTION_S]:
            del self.sessions[sid]

    # ── tokens ───────────────────────────────────────────────────────────────

    @staticmethod
    def new_connect_token(s: DesktopSession) -> str:
        token = D.new_token()
        s.connect_token_hash = D.token_hash(token)
        return token

    @staticmethod
    def new_tunnel_token(s: DesktopSession) -> str:
        token = D.new_token()
        s.tunnel_token_hash = D.token_hash(token)
        s.tunnel_token_at = time.monotonic()
        s.tunnel_token_used = False
        return token

    # ── closing ──────────────────────────────────────────────────────────────

    def mark_closed(self, s: DesktopSession, reason: str, message: Optional[str] = None) -> bool:
        """The synchronous half of `close`: state, reason, wake-ups. False if it was already closed."""
        if not s.open:
            return False
        s.state = "closed"
        s.reason = reason if reason in D.REASONS else "failed"
        s.message = (message or None) and str(message)[:500]
        s.ended_at = _now()
        s.ended_mono = time.monotonic()
        s.connect_token_hash = None
        s.close_event.set()
        fut = s.tunnel_future
        if fut is not None and not fut.done():
            fut.set_exception(SessionClosed(s.reason))
            fut.exception()  # mark retrieved: nobody may be waiting any more
        if s.tunnel_done is not None:
            s.tunnel_done.set()
        return True

    async def close(self, s: DesktopSession, reason: str, message: Optional[str] = None) -> bool:
        """Idempotent. Writes `desktop_close` for sessions that reached `connecting`."""
        if not self.mark_closed(s, reason, message):
            return False
        await self.audit_close(s)
        return True

    async def audit_close(self, s: DesktopSession) -> None:
        if not s.reached_connecting:
            return
        started = s.created_mono
        duration = int((s.ended_mono or time.monotonic()) - started)
        await audit(s.audit_store, "desktop_close", s.created_by, {
            "session_id": s.id, "target_key": s.target_key, "reason": s.reason, "duration_s": duration,
            "bytes_to_target": s.bytes_to_target, "bytes_from_target": s.bytes_from_target,
        }, node=s.node, vmid=s.vmid)

    # ── timers ───────────────────────────────────────────────────────────────

    def due(self, now: Optional[float] = None) -> List[tuple]:
        """(session, reason) for every open session a timer ends now."""
        now = time.monotonic() if now is None else now
        out = []
        for s in list(self.sessions.values()):
            if not s.open:
                continue
            if s.state == "created" and now - s.created_mono >= D.CONNECT_TOKEN_TTL_S:
                out.append((s, "expired"))
            elif now - s.created_mono >= D.MAX_DURATION_S:
                out.append((s, "max_duration"))
            elif now - s.last_heartbeat >= D.HEARTBEAT_LOST_S:
                out.append((s, "revoked"))
            elif s.state == "live" and now - s.last_input >= D.IDLE_S:
                out.append((s, "idle"))
        return out

    async def sweep(self, now: Optional[float] = None) -> int:
        n = 0
        for s, reason in self.due(now):
            message = "no heartbeat for 180 s" if reason == "revoked" else None
            if await self.close(s, reason, message):
                n += 1
        self.purge(now)
        self.prune_observed()
        return n

    async def _sweep_loop(self) -> None:
        while True:
            await asyncio.sleep(SWEEP_EVERY_S)
            try:
                await self.sweep()
            except Exception as e:  # never let the sweeper die
                try:
                    _log().warning(f"Desktop sweep failed: {e}")
                except Exception:
                    pass

    def ensure_sweeper(self) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        if self._sweeper is None or self._sweeper.done() or self._sweeper_loop is not loop:
            self._sweeper = loop.create_task(self._sweep_loop())
            self._sweeper_loop = loop

    # ── certificates seen but not accepted ───────────────────────────────────

    def observe(self, key: str, sha256: str, subject: Optional[str]) -> None:
        self.observed.setdefault(key, {})[sha256.lower()] = {"subject": subject, "at": time.monotonic(),
                                                              "seen_at": _now()}

    def observed_cert(self, key: str, sha256: str) -> Optional[Dict[str, Any]]:
        hit = self.observed.get(key, {}).get((sha256 or "").lower())
        if hit and time.monotonic() - hit["at"] <= D.OBSERVED_TTL_S:
            return hit
        return None

    def forget_observed(self, key: str, sha256: Optional[str] = None) -> None:
        if sha256 is None:
            self.observed.pop(key, None)
        else:
            self.observed.get(key, {}).pop(sha256.lower(), None)

    def prune_observed(self) -> None:
        now = time.monotonic()
        for key in list(self.observed):
            self.observed[key] = {k: v for k, v in self.observed[key].items() if now - v["at"] <= D.OBSERVED_TTL_S}
            if not self.observed[key]:
                del self.observed[key]


sessions = DesktopSessions()


async def audit(store: Any, action: str, username: Optional[str], details: Dict[str, Any],
                status: str = "success", error: Optional[str] = None,
                node: Optional[str] = None, vmid: Optional[int] = None) -> None:
    """Audit through the agent store; failures never fail a request or a session."""
    if store is None:
        try:
            from Modules.services.agent_store import get_agent_store
            store = get_agent_store()
        except Exception:
            return
    try:
        await store.audit(action, username, details, node=node, vmid=vmid, status=status, error_message=error)
    except Exception as e:
        try:
            _log().warning(f"Audit log failed for {action}: {e}")
        except Exception:
            pass


# ═════════════════════════════════════════════════════════════════════════════
# Certificate pins (`rdp_cert_pins`)
# ═════════════════════════════════════════════════════════════════════════════

PIN_FIELDS = ("target_key", "sha256", "subject", "first_seen", "last_seen", "trusted_by", "trusted_at")


class MemPinStore:
    """In memory (the offline check)."""

    def __init__(self) -> None:
        self.pins: Dict[str, Dict[str, Any]] = {}

    async def get(self, key: str) -> Optional[Dict[str, Any]]:
        p = self.pins.get(key)
        return dict(p) if p else None

    async def put(self, key: str, sha256: str, subject: Optional[str], trusted_by: Optional[str]) -> Dict[str, Any]:
        now = _now()
        p = {"target_key": key, "sha256": sha256.lower(), "subject": subject, "first_seen": now, "last_seen": now,
             "trusted_by": trusted_by, "trusted_at": now if trusted_by else None}
        self.pins[key] = p
        return dict(p)

    async def touch(self, key: str) -> None:
        if key in self.pins:
            self.pins[key]["last_seen"] = _now()

    async def delete(self, key: str) -> bool:
        return self.pins.pop(key, None) is not None


class SqlPinStore:
    """The `rdp_cert_pins` table; one short session per call (like agent_store)."""

    def __init__(self, session_factory=None):
        if session_factory is None:
            from Modules.database.connection import AsyncSessionLocal
            session_factory = AsyncSessionLocal
        self._sf = session_factory

    @staticmethod
    def _row(r: Any) -> Dict[str, Any]:
        return {f: getattr(r, f) for f in PIN_FIELDS}

    async def get(self, key: str) -> Optional[Dict[str, Any]]:
        from Modules.database.db_models import RdpCertPin
        async with self._sf() as s:
            r = await s.get(RdpCertPin, key)
            return self._row(r) if r else None

    async def put(self, key: str, sha256: str, subject: Optional[str], trusted_by: Optional[str]) -> Dict[str, Any]:
        from Modules.database.db_models import RdpCertPin
        now = _now()
        async with self._sf() as s:
            r = await s.get(RdpCertPin, key)
            if r is None:
                r = RdpCertPin(target_key=key)
                s.add(r)
            r.sha256 = sha256.lower()
            r.subject = (subject or None) and subject[:256]
            r.first_seen = now
            r.last_seen = now
            r.trusted_by = (trusted_by or None) and trusted_by[:128]
            r.trusted_at = now if trusted_by else None
            await s.commit()
            return self._row(r)

    async def touch(self, key: str) -> None:
        from sqlalchemy import update
        from Modules.database.db_models import RdpCertPin
        async with self._sf() as s:
            await s.execute(update(RdpCertPin).where(RdpCertPin.target_key == key).values(last_seen=_now()))
            await s.commit()

    async def delete(self, key: str) -> bool:
        from sqlalchemy import delete
        from Modules.database.db_models import RdpCertPin
        async with self._sf() as s:
            res = await s.execute(delete(RdpCertPin).where(RdpCertPin.target_key == key))
            await s.commit()
            return (res.rowcount or 0) > 0


_pin_store: Any = None


def get_pin_store():
    global _pin_store
    if _pin_store is None:
        _pin_store = SqlPinStore()
    return _pin_store


def set_pin_store(store: Any) -> None:
    """For the offline check."""
    global _pin_store
    _pin_store = store


def pin_out(p: Optional[Dict[str, Any]], with_key: bool = False) -> Optional[Dict[str, Any]]:
    if not p:
        return None
    out = {"sha256": p.get("sha256"), "subject": p.get("subject"), "first_seen": p.get("first_seen"),
           "trusted_by": p.get("trusted_by")}
    return ({"target_key": p.get("target_key")} | out) if with_key else out
