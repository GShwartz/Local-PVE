"""Collect shell history and ship it to the backend (docs/AGENTS_DESIGN.md §16).

Driven by the pushed ``history_recorder`` config (``{enabled, interval_s}``). When enabled, a periodic task reads the
new lines from every history file (``history_reader``) and enqueues a ``history_batch`` frame; batches wait in a
bounded on-disk queue (admin-only data dir) until the backend acks them, so they survive a lost connection or a
restart and are re-sent after a reconnect. The backend dedups by ``batch_id``.

Unlike the screenshot watcher, this runs in the **agent process** (the service is SYSTEM/root and can read every
user's home), so there is no session helper. On the first enable the reader is *seeded* so existing history isn't
shipped wholesale — only commands written from then on.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import history_reader
from .config import data_dir
from .runtime import Runtime

log = logging.getLogger(__name__)

HISTORY_FEATURE = "history"
STATE_NAME = "history-recorder.json"      # {enabled, interval_s}
OFFSETS_NAME = "history-offsets.json"     # per-file read state (seeded on first enable)
QUEUE_NAME = "pending-history.json"       # batches awaiting ack
MAX_PENDING = 200
TICK_S = 5.0
DEFAULT_INTERVAL_S = 300
MIN_INTERVAL_S = 30


class HistoryQueue:
    """Batches waiting for ``history_ack``; persisted to ``path`` (None = memory only)."""

    def __init__(self, path: Optional[Path], limit: int = MAX_PENDING) -> None:
        self.path = path
        self.limit = limit
        self._items: List[Dict[str, Any]] = self._load()

    def _load(self) -> List[Dict[str, Any]]:
        if self.path is None:
            return []
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        if not isinstance(data, list):
            return []
        return [b for b in data if isinstance(b, dict) and isinstance(b.get("batch_id"), str)][-self.limit:]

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
            log.warning("could not save pending history: %s", exc)

    def add(self, batch: Dict[str, Any]) -> None:
        self._items.append(batch)
        if len(self._items) > self.limit:
            self._items = self._items[len(self._items) - self.limit:]
            log.warning("history queue full: dropped the oldest batch(es)")
        self._save()

    def ack(self, batch_id: Any) -> bool:
        before = len(self._items)
        self._items = [b for b in self._items if b.get("batch_id") != batch_id]
        if len(self._items) != before:
            self._save()
            return True
        return False

    def pending(self) -> List[Dict[str, Any]]:
        return list(self._items)

    def __len__(self) -> int:
        return len(self._items)


class HistoryManager:
    def __init__(self, runtime: Runtime) -> None:
        self.runtime = runtime
        base = None if runtime.foreground else data_dir()
        self.state_path = (base / STATE_NAME) if base else None
        self.offsets_path = (base / OFFSETS_NAME) if base else None
        self.queue = HistoryQueue((base / QUEUE_NAME) if base else None)
        self._offsets: Dict[str, Dict[str, Any]] = self._load_offsets()
        self._enabled = False
        self._interval_s = DEFAULT_INTERVAL_S
        self._last_run = 0.0
        self._task: Optional[asyncio.Task[None]] = None
        self._conn: Any = None
        self._sent_on_conn: set[str] = set()
        self._seeded = bool(self._offsets)

    # ── config ──
    def apply(self, config: Dict[str, Any]) -> None:
        rec = (config or {}).get("history_recorder")
        enabled, interval = False, DEFAULT_INTERVAL_S
        if isinstance(rec, dict):
            enabled = rec.get("enabled") is True
            iv = rec.get("interval_s")
            if isinstance(iv, int) and not isinstance(iv, bool) and iv >= MIN_INTERVAL_S:
                interval = iv
        just_enabled = enabled and not self._enabled
        self._enabled, self._interval_s = enabled, interval
        if just_enabled and not self._seeded:
            self._seed()
        elif not enabled and self._seeded:
            # Off: forget where each file was read up to, so the next enable seeds again instead of
            # uploading everything typed while recording was off. Batches already queued still go out.
            self._forget_offsets()
        log.info("history recorder: enabled=%s interval=%ss", enabled, interval)

    # ── connection hooks (called from connection.py) ──
    def start(self, conn: Any) -> None:
        self._conn = conn
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._loop())

    def on_connected(self) -> None:
        """New connection whose welcome lists the history feature: re-send what is still queued."""
        self._sent_on_conn.clear()
        self._schedule_flush()

    def ack(self, batch_id: Any) -> None:
        if self.queue.ack(batch_id):
            log.info("history batch %s acknowledged", batch_id)

    def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()

    # ── internals ──
    def _files(self):
        try:
            return history_reader.user_history_files()
        except Exception:
            log.debug("listing history files failed", exc_info=True)
            return []

    def _seed(self) -> None:
        try:
            self._offsets = history_reader.seed_state(self._files())
            self._save_offsets()
            self._seeded = True
            log.info("history recorder seeded (%d file(s)); only new commands are recorded", len(self._offsets))
        except Exception:
            log.debug("seeding history failed", exc_info=True)

    def _forget_offsets(self) -> None:
        self._offsets = {}
        self._seeded = False
        if self.offsets_path is not None:
            try:
                self.offsets_path.unlink(missing_ok=True)
            except OSError:
                log.debug("removing history offsets failed", exc_info=True)
        log.info("history recorder off; read offsets cleared (the next enable seeds again)")

    def _collect_once(self) -> None:
        records, new_state = history_reader.collect(self._files(), self._offsets)
        self._offsets = new_state
        self._save_offsets()
        if not records:
            return
        batch = {"type": "history_batch", "batch_id": uuid.uuid4().hex, "ts": time.time(),
                 "items": [r.as_item() for r in records]}
        self.queue.add(batch)
        log.info("history: queued %d command(s)", len(records))

    async def _loop(self) -> None:
        while True:
            try:
                now = time.monotonic()
                if self._enabled and now - self._last_run >= self._interval_s:
                    self._last_run = now
                    await asyncio.to_thread(self._collect_once)
                await self._flush()
                await asyncio.sleep(TICK_S)
            except asyncio.CancelledError:
                return
            except Exception:
                log.exception("history recorder tick failed")
                await asyncio.sleep(TICK_S)

    def _schedule_flush(self) -> None:
        try:
            asyncio.get_running_loop().create_task(self._flush())
        except RuntimeError:
            pass

    async def _flush(self) -> None:
        conn = self._conn
        if conn is None or not getattr(conn, "history_supported", False) or not len(self.queue):
            return
        for batch in self.queue.pending():
            bid = batch.get("batch_id")
            if bid in self._sent_on_conn:
                continue
            try:
                await conn.send(batch)
            except Exception as exc:
                log.debug("history not sent: %s", exc)
                return
            self._sent_on_conn.add(bid)

    def _load_offsets(self) -> Dict[str, Dict[str, Any]]:
        if self.offsets_path is None:
            return {}
        try:
            data = json.loads(self.offsets_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save_offsets(self) -> None:
        if self.offsets_path is None:
            return
        try:
            self.offsets_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.offsets_path.with_name(self.offsets_path.name + ".tmp")
            tmp.write_text(json.dumps(self._offsets), encoding="utf-8")
            tmp.replace(self.offsets_path)
        except OSError as exc:
            log.warning("could not save history offsets: %s", exc)
