"""Message shapes of the agent <-> backend protocol (contract §3)."""

from __future__ import annotations

import json
from typing import Any

# Frames over 1 MB are rejected by the backend (§3.5).
MAX_FRAME_BYTES = 1_000_000
# Output frames carry at most 64 KB of data each (§3.2).
MAX_OUTPUT_BYTES = 64 * 1024
OUTPUT_STREAMS = ("stdout", "stderr", "progress")

ERROR_CODES = frozenset(
    {
        "unknown_action",
        "bad_params",
        "not_supported",
        "no_user_session",
        "timeout",
        "failed",
        "cancelled",
        "not_installed",
    }
)


class ActionError(Exception):
    """An action failed with one of the protocol error codes."""

    def __init__(self, code: str, message: str) -> None:
        if code not in ERROR_CODES:
            code = "failed"
        super().__init__(message)
        self.code = code
        self.message = message


def hello(info: dict[str, Any]) -> dict[str, Any]:
    return {"type": "hello", **info}


def output(job_id: str, stream: str, data: str) -> dict[str, Any]:
    return {"type": "output", "id": job_id, "stream": stream, "data": data}


def result_ok(job_id: str, result: dict[str, Any]) -> dict[str, Any]:
    return {"type": "result", "id": job_id, "ok": True, "result": result}


def result_error(job_id: str, code: str, message: str) -> dict[str, Any]:
    if code not in ERROR_CODES:
        code = "failed"
    return {"type": "result", "id": job_id, "ok": False, "error": {"code": code, "message": message}}


def encode(msg: dict[str, Any]) -> str:
    return json.dumps(msg, separators=(",", ":"), ensure_ascii=False, default=str)


def decode(raw: str | bytes) -> dict[str, Any] | None:
    """Parse a frame; anything that is not a JSON object with a string ``type`` gives None."""
    try:
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8")
        msg = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(msg, dict) or not isinstance(msg.get("type"), str):
        return None
    return msg
