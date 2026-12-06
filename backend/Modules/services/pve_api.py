"""
Shared async Proxmox client for the Datacenter / PVE Management pages (2026-12-06).

Every call acts with the **caller's own** ticket (PVEAuthCookie + CSRFPreventionToken, the same query
params every route takes), so Proxmox decides what the user may read or change. Unlike the older
services (sync `requests` inside async routes), this one is `httpx.AsyncClient`, so it never blocks the
event loop.

Errors become HTTPExceptions with a readable detail:
- 401 → 401 (the ticket expired: the frontend signs out), 403 → 403 "Proxmox refused: ... (needs <priv>)".
- "already exists" → 409, "does not exist" / "no such" → 404, "checksum/digest mismatch" → 409.
- Proxmox reports most refusals as 500: other 5xx → 502 with Proxmox's own message.
- Parameter errors (Proxmox 400 with an `errors` dict) → 400 "field: message; ...".

Routes: `api = PveApi(ticket, csrf_token)`, then `await api.get(path)`, `await api.post(path, data)` …
Tests swap the transport with `PveApi.transport_factory` (httpx.MockTransport) or the auth with
`PveApi.auth_override` (a dict of headers, e.g. a root API token for a live check). Never set those in the app.
"""
from __future__ import annotations

import os
from typing import Any, Callable, Dict, Mapping, Optional
from urllib.parse import quote

import httpx
from fastapi import HTTPException

from Modules.logger import init_logger

PROXMOX_BASE_URL = (
    f"https://{os.getenv('PROXMOX_HOST', 'pve.home.lab')}:{os.getenv('PROXMOX_PORT', '8006')}/api2/json"
)

_logger = None


def _log():
    global _logger
    if _logger is None:
        try:
            from main import log_file  # the app's log file
        except Exception:  # offline checks import this module without main
            log_file = os.path.join(os.path.dirname(__file__), "..", "..", "local-pve.log")
        _logger = init_logger(log_file, __name__)
    return _logger


def seg(value: Any) -> str:
    """One URL path segment (node, storage, userid 'gil@pve', token id, volid 'local:iso/x.iso'), escaped."""
    return quote(str(value), safe="")


def clean(data: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    """Form body for Proxmox: drop None, booleans as 1/0, lists joined with commas."""
    out: Dict[str, Any] = {}
    for k, v in (data or {}).items():
        if v is None:
            continue
        if isinstance(v, bool):
            v = 1 if v else 0
        elif isinstance(v, (list, tuple)):
            v = ",".join(str(x) for x in v)
        out[k] = v
    return out


def _detail(resp: httpx.Response) -> str:
    detail = resp.reason_phrase or "error"
    try:
        body = resp.json()
        errors = body.get("errors") if isinstance(body, dict) else None
        if isinstance(errors, dict) and errors:
            detail = "; ".join(f"{k}: {str(v).strip()}" for k, v in errors.items())
        elif isinstance(body, dict) and body.get("message"):
            detail = str(body["message"]).strip()
    except ValueError:
        if resp.text:
            detail = resp.text.strip()[:300]
    # Proxmox puts the message in the status line for many 500s ("500 storage 'x' already exists").
    if detail in ("", "error", "Internal Server Error") and resp.reason_phrase:
        detail = resp.reason_phrase
    return detail


def map_error(status: int, detail: str, what: str) -> HTTPException:
    """Proxmox status + message → the HTTPException a route raises (pure, used by the checks)."""
    low = detail.lower()
    if status == 401:
        return HTTPException(401, f"{what}: your Proxmox session expired. Sign in again.")
    if status == 403 or "permission check failed" in low:
        return HTTPException(403, f"{what}: Proxmox refused it for your account ({detail}).")
    if any(m in low for m in ("checksum mismatch", "digest mismatch", "detected modified configuration")):
        return HTTPException(409, f"{what}: it was changed elsewhere. Reload and try again.")
    if "already exists" in low or "already defined" in low:
        return HTTPException(409, f"{what}: {detail}")
    if status == 404 or "does not exist" in low or "no such" in low:
        return HTTPException(404, f"{what}: {detail}")
    if status == 400:
        return HTTPException(400, f"{what}: {detail}")
    if status >= 500:
        return HTTPException(502, f"{what}: {detail}")
    return HTTPException(status, f"{what}: {detail}")


class PveApi:
    """One caller's view of the Proxmox API. Cheap to create: make one per request."""

    # Test hooks (never set in the app).
    transport_factory: Optional[Callable[[], httpx.AsyncBaseTransport]] = None
    auth_override: Optional[Dict[str, str]] = None

    def __init__(self, ticket: str, csrf_token: str, timeout: float = 30.0):
        self.ticket = ticket or ""
        self.csrf = csrf_token or ""
        self.timeout = timeout

    # ── plumbing ─────────────────────────────────────────────────────────────
    def _client(self) -> httpx.AsyncClient:
        kw: Dict[str, Any] = {"verify": False, "timeout": httpx.Timeout(self.timeout, connect=5.0)}
        if PveApi.transport_factory is not None:
            kw["transport"] = PveApi.transport_factory()
        return httpx.AsyncClient(**kw)

    def _headers(self, write: bool) -> Dict[str, str]:
        if PveApi.auth_override is not None:
            return dict(PveApi.auth_override)
        h = {"Cookie": f"PVEAuthCookie={self.ticket}"}
        if write:
            h["CSRFPreventionToken"] = self.csrf
        return h

    async def request(self, method: str, path: str, *, params: Optional[Mapping[str, Any]] = None,
                      data: Optional[Mapping[str, Any]] = None, what: str = "Proxmox request",
                      timeout: Optional[float] = None, raw: bool = False) -> Any:
        """The answer's `data` (or, with raw=True, the whole JSON body: e.g. `changes` or `total` next to `data`)."""
        method = method.upper()
        write = method != "GET"
        url = f"{PROXMOX_BASE_URL}{path}"
        try:
            async with self._client() as c:
                resp = await c.request(
                    method, url, params=clean(params) or None,
                    data=clean(data) if (write and method != "DELETE") else None,
                    headers=self._headers(write),
                    timeout=timeout if timeout is not None else httpx.USE_CLIENT_DEFAULT,
                )
        except httpx.TimeoutException:
            raise HTTPException(504, f"{what}: Proxmox didn't answer in time.")
        except httpx.HTTPError as e:
            _log().warning(f"{what}: {method} {path} failed: {e}")
            raise HTTPException(502, f"{what}: Proxmox is unreachable ({e.__class__.__name__}).")
        if resp.status_code != 200:
            detail = _detail(resp)
            _log().info(f"{what}: {method} {path} -> {resp.status_code} {detail[:200]}")
            raise map_error(resp.status_code, detail, what)
        try:
            body = resp.json()
        except ValueError:
            return {} if raw else None
        if raw:
            return body if isinstance(body, dict) else {}
        return body.get("data") if isinstance(body, dict) else None

    async def get_raw(self, path: str, params: Optional[Mapping[str, Any]] = None, what: str = "Read from Proxmox") -> Dict[str, Any]:
        """GET returning the whole JSON body ({data, changes, total, ...}), same error mapping as get()."""
        return await self.request("GET", path, params=params, what=what, raw=True)

    async def get(self, path: str, params: Optional[Mapping[str, Any]] = None, what: str = "Read from Proxmox") -> Any:
        return await self.request("GET", path, params=params, what=what)

    async def try_get(self, path: str, params: Optional[Mapping[str, Any]] = None) -> Any:
        """GET that returns None instead of raising (optional data the account may not be allowed to read)."""
        try:
            return await self.get(path, params)
        except HTTPException as e:
            if e.status_code == 401:
                raise
            return None

    async def post(self, path: str, data: Optional[Mapping[str, Any]] = None, what: str = "Proxmox write") -> Any:
        return await self.request("POST", path, data=data, what=what)

    async def put(self, path: str, data: Optional[Mapping[str, Any]] = None, what: str = "Proxmox write") -> Any:
        return await self.request("PUT", path, data=data, what=what)

    async def delete(self, path: str, params: Optional[Mapping[str, Any]] = None, what: str = "Proxmox delete") -> Any:
        return await self.request("DELETE", path, params=params, what=what)


async def audit(db, action: str, details: Dict[str, Any], ticket: Optional[str] = None,
                node: Optional[str] = None, vmid: Optional[int] = None) -> None:
    """Audit a PVE Management write as the caller (resolved from `ticket`, cached); never fails the request.
    Never put secrets (passwords, token values) in `details`."""
    try:
        from Modules.services.db_service import log_action
        username = None
        if ticket:
            try:
                from Modules.services import pve_lookup
                username = (await pve_lookup.resolve_caller(ticket)).get("username")
            except Exception:
                username = None
        await log_action(db, action=action, node=node, vmid=vmid, username=username, details=details)
    except Exception as e:
        _log().warning(f"Audit log failed for {action}: {e}")
