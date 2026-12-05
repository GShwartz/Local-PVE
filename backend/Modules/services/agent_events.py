"""
Events an agent reports on its own (docs/AGENTS_DESIGN.md §3.7): pure parsing + a small per-agent guard. No I/O.

Agent -> backend: {"type": "event", "event_id": "<32 hex>", "kind": "tray_update", "ts": <epoch s>, ...}.
The backend stores it (an audit entry) and answers {"type": "event_ack", "event_id": ...}; the agent keeps the
event (also on disk) until then and re-sends it after a reconnect, so the backend drops duplicates by event_id.
The welcome frame lists "events" in `features` so agents know this backend takes them; an older backend never
says so, and an older agent never sends any.

Kinds:
- `tray_update` (agent 2.5.1+, Windows): a logged-on user asked the tray icon to update the agent. `outcome` is
  `updated` (installed; the service restarts), `failed`, or `refused` (tray updates are off for this agent:
  Settings -> Agents, tray.allow_update). Audit action `agent_tray_update`.
"""
from __future__ import annotations

import re
import time
from collections import OrderedDict, deque
from datetime import datetime, timezone
from typing import Any, Deque, Dict, Optional

EVENTS_FEATURE = "events"
TRAY_UPDATE = "tray_update"
TRAY_OUTCOMES = ("updated", "failed", "refused")
AUDIT_ACTION = "agent_tray_update"

_EVENT_ID = re.compile(r"^[0-9a-f]{32}$")
_VERSION = re.compile(r"^[0-9A-Za-z.+-]{1,32}$")
MAX_USER = 256
MAX_MESSAGE = 500
RATE_WINDOW_S = 60.0
RATE_MAX = 20  # events per agent per minute; beyond that they are not acked (the agent retries later)
SEEN_MAX = 2000


def _text(value: Any, limit: int) -> Optional[str]:
    if not isinstance(value, str):
        return None
    value = "".join(ch for ch in value if ch.isprintable()).strip()
    return value[:limit] or None


def _version(value: Any) -> Optional[str]:
    return value if isinstance(value, str) and _VERSION.match(value) else None


def _iso(ts: Any) -> Optional[str]:
    if isinstance(ts, bool) or not isinstance(ts, (int, float)):
        return None
    try:
        return datetime.fromtimestamp(float(ts), tz=timezone.utc).isoformat()
    except (OverflowError, OSError, ValueError):
        return None


def event_id(frame: Any) -> Optional[str]:
    """The frame's event id when it is well formed, else None (such a frame is neither stored nor acked)."""
    eid = frame.get("event_id") if isinstance(frame, dict) else None
    return eid if isinstance(eid, str) and _EVENT_ID.match(eid) else None


def parse_tray_update(frame: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The cleaned fields of a `tray_update` event, or None if it isn't one. Everything comes from the agent, so
    every field is checked and trimmed; nothing here is trusted beyond "this agent said so"."""
    if not isinstance(frame, dict) or frame.get("kind") != TRAY_UPDATE or event_id(frame) is None:
        return None
    outcome = frame.get("outcome")
    if outcome not in TRAY_OUTCOMES:
        return None
    sid = frame.get("session_id")
    suppressed = frame.get("suppressed")
    return {
        "event_id": frame["event_id"],
        "outcome": outcome,
        "from_version": _version(frame.get("from_version")),
        "to_version": _version(frame.get("to_version")),
        "session_id": sid if isinstance(sid, int) and not isinstance(sid, bool) and 0 <= sid < 100000 else None,
        "session_user": _text(frame.get("session_user"), MAX_USER),
        "requested_by": _text(frame.get("requested_by"), MAX_USER),
        "message": _text(frame.get("message"), MAX_MESSAGE),
        "suppressed": suppressed if isinstance(suppressed, int) and not isinstance(suppressed, bool)
        and 0 <= suppressed < 10**6 else 0,
        "reported_at": _iso(frame.get("ts")),
    }


def tray_update_audit(agent: Dict[str, Any], ev: Dict[str, Any]) -> Dict[str, Any]:
    """Arguments for store.audit(...): who (the Windows user), what, and the outcome."""
    who = ev.get("session_user") or ev.get("requested_by")
    details = {
        "agent_id": agent.get("id"),
        "agent_name": agent.get("name"),
        "hostname": agent.get("hostname"),
        "windows_user": ev.get("session_user"),
        "requested_by": ev.get("requested_by"),
        "session_id": ev.get("session_id"),
        "outcome": ev["outcome"],
        "from_version": ev.get("from_version"),
        "to_version": ev.get("to_version"),
        "event_id": ev["event_id"],
        "reported_at": ev.get("reported_at"),
    }
    if ev.get("suppressed"):
        details["suppressed"] = ev["suppressed"]
    if ev.get("message"):
        details["message"] = ev["message"]
    return {
        "action": AUDIT_ACTION,
        "username": who,
        "details": details,
        "status": "success" if ev["outcome"] == "updated" else "failure",
        "error": ev.get("message") if ev["outcome"] != "updated" else None,
    }


class EventGuard:
    """Per-agent duplicate filter (recent event ids) and rate limit. In-process, like the hub."""

    def __init__(self, clock=time.monotonic) -> None:
        self._seen: "OrderedDict[str, None]" = OrderedDict()
        self._times: Dict[str, Deque[float]] = {}
        self._clock = clock

    def seen(self, agent_id: str, eid: str) -> bool:
        return f"{agent_id}:{eid}" in self._seen

    def remember(self, agent_id: str, eid: str) -> None:
        key = f"{agent_id}:{eid}"
        self._seen[key] = None
        self._seen.move_to_end(key)
        while len(self._seen) > SEEN_MAX:
            self._seen.popitem(last=False)

    def allow(self, agent_id: str) -> bool:
        now = self._clock()
        q = self._times.setdefault(agent_id, deque())
        while q and now - q[0] >= RATE_WINDOW_S:
            q.popleft()
        if len(q) >= RATE_MAX:
            return False
        q.append(now)
        return True


guard = EventGuard()
