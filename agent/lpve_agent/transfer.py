"""File transfer between the agent and the backend, over HTTP with the agent's Bearer creds.

Reuses the authenticated-download pattern from ``update.py`` (origin-checked URL, sha256 verify). Downloads
(backend -> agent, for ``fs.write`` and ``script.run``) and uploads (agent -> backend, for ``fs.read``) both go
through the backend; nothing peer-to-peer and nothing through the job's output buffer.
"""

from __future__ import annotations

import json
import logging
import ssl
import urllib.request
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote

from . import __version__
from .config import Config
from .protocol import ActionError
from .update import download, resolve_package_url, sha256_hex

log = logging.getLogger(__name__)

MAX_TRANSFER_BYTES = 200 * 1024 * 1024  # 200 MB cap per file (in-memory)
UPLOAD_PATH = "/agents/files"  # agent -> backend (POST, Bearer); returns {transfer_id, name, size, sha256}


def _ssl_context(cfg: Config, url: str) -> ssl.SSLContext | None:
    if url.startswith("https://") and not cfg.verify_tls:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return ctx
    return None


def download_to_file(
    cfg: Config,
    url: str,
    sha256: str,
    dest: Path,
    *,
    fetch: Callable[[str, Config], bytes] | None = None,
) -> int:
    """Download ``url`` (resolved against the agent's server, same-origin only), verify ``sha256``, write ``dest``.
    Returns the byte count."""
    full = resolve_package_url(cfg.server_url, url)
    data = (fetch or (lambda u, c: download(u, c, MAX_TRANSFER_BYTES)))(full, cfg)
    if sha256_hex(data) != sha256.lower():
        raise ActionError("failed", "sha256 mismatch: download rejected")
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    tmp.write_bytes(data)
    tmp.replace(dest)
    return len(data)


def upload_file(
    cfg: Config,
    path: Path,
    *,
    send: Callable[[str, bytes, dict[str, str], Config], bytes] | None = None,
) -> dict[str, Any]:
    """Read ``path`` and POST it to the backend. Returns the backend's ``{transfer_id, name, size, sha256}``."""
    try:
        size = path.stat().st_size
    except OSError as exc:
        raise ActionError("failed", f"cannot read {path}: {exc.strerror or exc}") from None
    if size > MAX_TRANSFER_BYTES:
        raise ActionError("bad_params", f"file is larger than {MAX_TRANSFER_BYTES // (1024 * 1024)} MB")
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise ActionError("failed", f"cannot read {path}: {exc.strerror or exc}") from None
    url = resolve_package_url(cfg.server_url, UPLOAD_PATH)
    headers = {
        "Authorization": cfg.bearer(),
        "User-Agent": f"lpve-agent/{__version__}",
        "Content-Type": "application/octet-stream",
        "X-File-Name": quote(path.name),
        "X-File-Sha256": sha256_hex(data),
    }
    body = (send or _post)(url, data, headers, cfg)
    try:
        reply = json.loads(body)
    except ValueError:
        raise ActionError("failed", "the backend's upload reply was not JSON") from None
    if not isinstance(reply, dict) or not reply.get("transfer_id"):
        raise ActionError("failed", "the backend did not return a transfer id")
    return reply


def _post(url: str, data: bytes, headers: dict[str, str], cfg: Config) -> bytes:
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=120, context=_ssl_context(cfg, url)) as resp:
            return resp.read(1024 * 1024)
    except OSError as exc:
        raise ActionError("failed", f"upload failed: {exc}") from None
