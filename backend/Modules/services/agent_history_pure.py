"""
Terminal history recording (docs/AGENTS_DESIGN.md §16): pure parsing + a per-agent rate guard. No I/O.

The agent reads shell history files (PSReadLine, ~/.bash_history, ~/.zsh_history) and ships new lines in a
`history_batch` frame (agent -> backend), acked like an `event` (§3.7). Everything in a frame comes from the agent,
so every field is checked and trimmed here before it is stored; nothing is trusted beyond "this agent said so".

The config section pushed to the agent is `history_recorder` (per-agent in `agents.config`, with a global default
in `agent_settings`): `{enabled: bool, interval_s: int 30..3600}`. Validation lives here and is reused by
`agents_pure.validate_agent_config` and `agent_settings_pure`.
"""
from __future__ import annotations

import re
import time
from collections import deque
from datetime import datetime, timezone
from typing import Any, Deque, Dict, List, Optional

HISTORY_FEATURE = "history"
RECORDER_KEY = "history_recorder"

SHELLS = ("powershell", "bash", "zsh")  # history-file sources only (cmd keeps no history)
COMMAND_MAX = 8000
MAX_ITEMS = 500           # rows per batch (the frame is also capped at 1 MB by the WS loop)
MAX_USER = 256
MAX_SOURCE = 1024
SEQ_MAX = 10_000_000

INTERVAL_MIN = 30
INTERVAL_MAX = 3600
INTERVAL_DEFAULT = 300

RATE_WINDOW_S = 60.0
RATE_MAX = 30             # batches per agent per minute; beyond that they are not acked (the agent retries later)

_BATCH_ID = re.compile(r"^[0-9a-f]{32}$")


class HistoryConfigError(ValueError):
    """A bad history_recorder config (message is safe to show)."""


# ── config (history_recorder) ────────────────────────────────────────────────
def validate_recorder(raw: Any) -> Optional[Dict[str, Any]]:
    """Validate a history_recorder config object, or None when absent. Raises HistoryConfigError."""
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise HistoryConfigError("history_recorder must be an object")
    interval = raw.get("interval_s", INTERVAL_DEFAULT)
    if isinstance(interval, bool) or not isinstance(interval, int):
        raise HistoryConfigError("interval_s must be a whole number")
    if not INTERVAL_MIN <= interval <= INTERVAL_MAX:
        raise HistoryConfigError(f"interval_s must be between {INTERVAL_MIN} and {INTERVAL_MAX}")
    return {"enabled": bool(raw.get("enabled", False)), "interval_s": int(interval)}


def normalize_recorder(stored: Any) -> Optional[Dict[str, Any]]:
    """A stored history_recorder, tolerant: invalid -> None (falls back to default/off)."""
    try:
        return validate_recorder(stored)
    except HistoryConfigError:
        return None


# ── incoming batch frame ─────────────────────────────────────────────────────
def batch_id(frame: Any) -> Optional[str]:
    """The frame's batch id when it is well formed, else None (such a frame is neither stored nor acked)."""
    bid = frame.get("batch_id") if isinstance(frame, dict) else None
    return bid if isinstance(bid, str) and _BATCH_ID.match(bid) else None


def _clean_text(value: Any, limit: int) -> Optional[str]:
    if not isinstance(value, str):
        return None
    value = "".join(ch for ch in value if ch == "\t" or ch.isprintable()).strip()
    return value[:limit] or None


def _iso(ts: Any) -> Optional[str]:
    if isinstance(ts, bool) or not isinstance(ts, (int, float)):
        return None
    try:
        return datetime.fromtimestamp(float(ts), tz=timezone.utc).isoformat()
    except (OverflowError, OSError, ValueError):
        return None


def _seq(value: Any) -> Optional[int]:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if 0 <= value <= SEQ_MAX else None


def clean_item(raw: Any) -> Optional[Dict[str, Any]]:
    """One cleaned history row, or None when it has no usable command or an unknown shell."""
    if not isinstance(raw, dict):
        return None
    shell = raw.get("shell")
    if shell not in SHELLS:
        return None
    command = _clean_text(raw.get("command"), COMMAND_MAX)
    if not command:
        return None
    return {
        "os_user": _clean_text(raw.get("user"), MAX_USER),
        "shell": shell,
        "source": _clean_text(raw.get("source"), MAX_SOURCE),
        "command": command,
        "seq": _seq(raw.get("seq")),
        "executed_at": _iso(raw.get("executed_at")),
    }


def clean_batch(frame: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The cleaned batch (its id, reported time, and up to MAX_ITEMS rows), or None if the frame is malformed.
    A batch whose rows are all unusable still returns (empty items) so it is acked and not re-sent forever."""
    bid = batch_id(frame)
    if bid is None:
        return None
    raw_items = frame.get("items")
    if not isinstance(raw_items, list):
        return None
    items: List[Dict[str, Any]] = []
    for raw in raw_items[:MAX_ITEMS]:
        item = clean_item(raw)
        if item is not None:
            items.append(item)
    return {"batch_id": bid, "reported_at": _iso(frame.get("ts")), "items": items}


class HistoryGuard:
    """Per-agent rate limit for history batches. In-process, like the hub and EventGuard."""

    def __init__(self, clock=time.monotonic) -> None:
        self._times: Dict[str, Deque[float]] = {}
        self._clock = clock

    def allow(self, agent_id: str) -> bool:
        now = self._clock()
        q = self._times.setdefault(agent_id, deque())
        while q and now - q[0] >= RATE_WINDOW_S:
            q.popleft()
        if len(q) >= RATE_MAX:
            return False
        q.append(now)
        return True


guard = HistoryGuard()
