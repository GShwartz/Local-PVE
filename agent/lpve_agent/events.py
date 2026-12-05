"""Events the agent reports to the backend on its own (not replies to a request), e.g. a tray-started update.

Wire format (``docs/AGENTS_DESIGN.md`` §3.7), agent -> backend::

    {"type": "event", "event_id": "<32 hex>", "kind": "tray_update", "ts": <epoch s>, ...kind fields}

The backend answers ``{"type": "event_ack", "event_id": "…"}`` once it has stored it (an audit entry). The agent sends
events only on a connection whose ``welcome`` lists ``"events"`` in ``features``: an older backend never gets one
(it would ignore it anyway). Until acknowledged, an event stays in a small queue that is also kept on disk (the
admin-only data dir), so an event survives a lost connection **and** the service restart that follows an update; it is
sent again after every reconnect, and the backend drops duplicates by ``event_id``. The queue is bounded: the oldest
events are dropped first.
"""

from __future__ import annotations

import json
import logging
import re
import time
import uuid
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

MAX_PENDING = 50
EVENTS_FEATURE = "events"
KIND_TRAY_UPDATE = "tray_update"
TRAY_OUTCOMES = ("updated", "failed", "refused")
_EVENT_ID = re.compile(r"^[0-9a-f]{32}$")


def tray_update_event(
    outcome: str,
    *,
    from_version: str,
    to_version: str | None,
    session_id: int | None,
    session_user: str | None,
    requested_by: str | None,
    message: str | None = None,
    suppressed: int = 0,
    now: float | None = None,
    event_id: str | None = None,
) -> dict[str, Any]:
    """A ``tray_update`` event: what happened (``updated`` = new version installed, the service restarts; ``failed``;
    ``refused`` = tray updates are turned off for this agent), the versions, and who asked: the user of the session
    named by the request file, and the Windows account that owns that file (they differ only if someone wrote a
    request for another session). ``suppressed`` counts refusals not reported separately (rate limit)."""
    if outcome not in TRAY_OUTCOMES:
        raise ValueError(f"unknown tray update outcome {outcome!r}")
    return {
        "type": "event",
        "event_id": event_id or uuid.uuid4().hex,
        "kind": KIND_TRAY_UPDATE,
        "ts": time.time() if now is None else now,
        "outcome": outcome,
        "from_version": from_version,
        "to_version": to_version,
        "session_id": session_id,
        "session_user": session_user,
        "requested_by": requested_by,
        "message": (message or None) and str(message)[:500],
        "suppressed": int(suppressed),
    }


class EventQueue:
    """Events waiting for the backend's ack; persisted to ``path`` (None: memory only). Not thread-safe: used from
    the event loop only."""

    def __init__(self, path: Path | None, limit: int = MAX_PENDING) -> None:
        self.path = path
        self.limit = limit
        self._items: list[dict[str, Any]] = self._load()

    def _load(self) -> list[dict[str, Any]]:
        if self.path is None:
            return []
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        if not isinstance(data, list):
            return []
        items = [e for e in data if isinstance(e, dict) and e.get("type") == "event"
                 and isinstance(e.get("event_id"), str) and _EVENT_ID.match(e["event_id"])]
        return items[-self.limit:]

    def _save(self) -> None:
        if self.path is None:
            return
        try:
            if not self._items:
                self.path.unlink(missing_ok=True)
                return
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_name(self.path.name + ".tmp")
            tmp.write_text(json.dumps(self._items), encoding="utf-8")
            tmp.replace(self.path)
        except OSError as exc:
            log.warning("could not save pending events: %s", exc)

    def add(self, event: dict[str, Any]) -> None:
        self._items.append(event)
        if len(self._items) > self.limit:
            dropped = len(self._items) - self.limit
            self._items = self._items[dropped:]
            log.warning("event queue full: dropped the %d oldest event(s)", dropped)
        self._save()

    def ack(self, event_id: Any) -> bool:
        before = len(self._items)
        self._items = [e for e in self._items if e.get("event_id") != event_id]
        if len(self._items) != before:
            self._save()
            return True
        return False

    def pending(self) -> list[dict[str, Any]]:
        return list(self._items)

    def __contains__(self, event_id: object) -> bool:
        return any(e.get("event_id") == event_id for e in self._items)

    def __len__(self) -> int:
        return len(self._items)
