"""Rotating file log (5 x 1 MB) with secret redaction (contract §2.2)."""

from __future__ import annotations

import logging
import logging.handlers
import sys
import threading
from pathlib import Path

from .config import default_log_path, user_log_path

LOG_FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"
MAX_LOGGED_CHARS = 200

_secrets: set[str] = set()
_lock = threading.Lock()


def register_secret(value: str | None) -> None:
    """Never write this string to the log."""
    if value and len(value) >= 4:
        with _lock:
            _secrets.add(value)


def redact(text: str) -> str:
    with _lock:
        secrets = list(_secrets)
    for secret in secrets:
        if secret in text:
            text = text.replace(secret, "***")
    return text


def clip(text: str, limit: int = MAX_LOGGED_CHARS) -> str:
    """At most ``limit`` chars of user data (command text, output) in the log."""
    text = text.replace("\r", " ").replace("\n", " ")
    return text if len(text) <= limit else text[:limit] + f"... [{len(text) - limit} more chars]"


class RedactFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:
            return True
        cleaned = redact(message)
        if cleaned != message:
            record.msg = cleaned
            record.args = ()
        return True


def _file_handler(path: Path) -> logging.Handler:
    path.parent.mkdir(parents=True, exist_ok=True)
    return logging.handlers.RotatingFileHandler(
        path, maxBytes=1_000_000, backupCount=5, encoding="utf-8", delay=False
    )


def setup_logging(log_path: Path | None = None, *, debug: bool = False, console: bool = False) -> Path | None:
    """Configure the root logger; falls back to a per-user path if the machine-wide one isn't writable."""
    root = logging.getLogger()
    for handler in list(root.handlers):
        root.removeHandler(handler)
        handler.close()
    root.setLevel(logging.DEBUG if debug else logging.INFO)
    formatter = logging.Formatter(LOG_FORMAT)
    redactor = RedactFilter()

    used: Path | None = None
    candidates = [log_path] if log_path else [default_log_path(), user_log_path()]
    for candidate in candidates:
        try:
            handler = _file_handler(candidate)
        except OSError:
            continue
        handler.setFormatter(formatter)
        handler.addFilter(redactor)
        root.addHandler(handler)
        used = candidate
        break

    if console or used is None:
        stream = logging.StreamHandler(sys.stderr)
        stream.setFormatter(formatter)
        stream.addFilter(redactor)
        root.addHandler(stream)

    # websockets logs handshake headers (our Bearer token) at DEBUG: keep it quiet.
    logging.getLogger("websockets").setLevel(logging.WARNING)
    return used
