"""Short-lived file store for agent transfers (Phase 1), backing the fs.*/script.run actions.

Files move through the backend, never peer-to-peer:
  - UI -> agent: the UI uploads here; the agent downloads it with its Bearer creds (fs.write / script.run).
  - agent -> UI: the agent uploads here (fs.read); the UI downloads it with its ticket.
Each entry is scoped to one agent id, hashed, size-capped, and swept after a TTL. In-memory registry (single
process, like the hub); the bytes live in a temp dir.
"""

from __future__ import annotations

import hashlib
import os
import secrets
import tempfile
import threading
import time
from typing import Any, Dict, Optional, Tuple

MAX_TRANSFER_BYTES = 200 * 1024 * 1024
TTL_SECONDS = 3600  # an unused transfer is deleted after an hour


class TransferTooLarge(Exception):
    pass


class TransferStore:
    def __init__(self, root: Optional[str] = None) -> None:
        self._root = root or os.path.join(tempfile.gettempdir(), "lpve-agent-transfers")
        os.makedirs(self._root, exist_ok=True)
        self._meta: Dict[str, Dict[str, Any]] = {}
        self._lock = threading.Lock()

    def _path(self, transfer_id: str) -> str:
        return os.path.join(self._root, transfer_id + ".bin")

    def put_bytes(self, data: bytes, name: str, *, agent_id: str, direction: str) -> Dict[str, Any]:
        if len(data) > MAX_TRANSFER_BYTES:
            raise TransferTooLarge()
        transfer_id = secrets.token_hex(16)
        path = self._path(transfer_id)
        with open(path, "wb") as fh:
            fh.write(data)
        meta = {"transfer_id": transfer_id, "name": _safe_name(name), "size": len(data),
                "sha256": hashlib.sha256(data).hexdigest(), "agent_id": agent_id, "direction": direction,
                "created": time.time()}
        with self._lock:
            self._meta[transfer_id] = meta
        self.sweep()
        return {k: meta[k] for k in ("transfer_id", "name", "size", "sha256")}

    def save_stream(self, chunks, name: str, *, agent_id: str, direction: str) -> Dict[str, Any]:
        """Stream an iterable of byte chunks to disk with the size cap, then register it."""
        transfer_id = secrets.token_hex(16)
        path = self._path(transfer_id)
        hasher = hashlib.sha256()
        total = 0
        try:
            with open(path, "wb") as fh:
                for chunk in chunks:
                    if not chunk:
                        continue
                    total += len(chunk)
                    if total > MAX_TRANSFER_BYTES:
                        raise TransferTooLarge()
                    hasher.update(chunk)
                    fh.write(chunk)
        except BaseException:
            _unlink(path)
            raise
        meta = {"transfer_id": transfer_id, "name": _safe_name(name), "size": total,
                "sha256": hasher.hexdigest(), "agent_id": agent_id, "direction": direction, "created": time.time()}
        with self._lock:
            self._meta[transfer_id] = meta
        self.sweep()
        return {k: meta[k] for k in ("transfer_id", "name", "size", "sha256")}

    def allocate(self) -> Tuple[str, str]:
        """(transfer_id, path) for the caller to stream bytes into, then pass to register()."""
        transfer_id = secrets.token_hex(16)
        return transfer_id, self._path(transfer_id)

    def register(self, transfer_id: str, name: str, size: int, sha256: str, *, agent_id: str,
                 direction: str) -> Dict[str, Any]:
        meta = {"transfer_id": transfer_id, "name": _safe_name(name), "size": size, "sha256": sha256,
                "agent_id": agent_id, "direction": direction, "created": time.time()}
        with self._lock:
            self._meta[transfer_id] = meta
        self.sweep()
        return {k: meta[k] for k in ("transfer_id", "name", "size", "sha256")}

    def discard(self, path: str) -> None:
        _unlink(path)

    def remove(self, transfer_id: str) -> None:
        """Forget a transfer and delete its file now (e.g. a script with secrets, once its job ended)."""
        with self._lock:
            self._meta.pop(transfer_id, None)
        _unlink(self._path(transfer_id))

    def get(self, transfer_id: str, *, agent_id: Optional[str] = None) -> Optional[Tuple[str, Dict[str, Any]]]:
        with self._lock:
            meta = self._meta.get(transfer_id)
        if meta is None:
            return None
        if agent_id is not None and meta["agent_id"] != agent_id:
            return None  # scoped to its own agent
        path = self._path(transfer_id)
        if not os.path.isfile(path):
            return None
        return path, meta

    def sweep(self) -> None:
        cutoff = time.time() - TTL_SECONDS
        with self._lock:
            stale = [tid for tid, m in self._meta.items() if m["created"] < cutoff]
            for tid in stale:
                self._meta.pop(tid, None)
        for tid in stale:
            _unlink(self._path(tid))


def _safe_name(name: str) -> str:
    base = os.path.basename((name or "file").replace("\\", "/"))
    return base[:255] or "file"


def _unlink(path: str) -> None:
    try:
        os.unlink(path)
    except OSError:
        pass


_store: Optional[TransferStore] = None


def get_transfer_store() -> TransferStore:
    global _store
    if _store is None:
        _store = TransferStore()
    return _store
