"""The Windows tray icon: what the service and the per-user tray process share (pure, testable on any OS).

Files (see ``docs/AGENTS_DESIGN.md`` §13):
  - **status** ``C:\\ProgramData\\LocalPVE-Agent\\tray-status.json``: written by the service (SYSTEM) every few
    seconds; the folder is admin-only, the file itself gets a read ACE for Authenticated Users, so a user process can
    read it by its full path but nobody can tamper with it. It never holds the agent secret.
  - **heartbeat** ``C:\\Users\\Public\\LocalPVE-Agent\\tray-alive-<session>.json``: written by the tray (the user),
    read by the service to know the tray in that session is alive.
  - **request** ``C:\\Users\\Public\\LocalPVE-Agent\\tray-request-<session>.json``: written by the tray ("check" or
    "update"), read and deleted by the service. The answer comes back in the status file's ``replies`` by request id.
    The file can carry nothing but an action name: the service decides the URL, hash and version itself.

Whether "update" is allowed at all is the server's call (Settings -> Agents, ``tray.allow_update``, off by default),
pushed to the service with the agent config; the service enforces it and reports every tray-started update (done,
failed or refused) to the backend's audit log (``events.py``). The status file only mirrors it (``update_allowed``) so
the tray can word its answers.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

STATUS_NAME = "tray-status.json"
ALIVE_PREFIX = "tray-alive-"
REQUEST_PREFIX = "tray-request-"

STATUS_INTERVAL_S = 5.0  # the service rewrites the status this often
STATUS_STALE_S = 20.0  # older than this: the service is not running (crashed, or stopped without saying so)
HEARTBEAT_INTERVAL_S = 5.0  # the tray rewrites its heartbeat this often
HEARTBEAT_STALE_S = 20.0  # older than this: the tray in that session is gone or hung
REQUEST_MAX_BYTES = 4096
REPLY_TIMEOUT_S = 45.0  # the tray gives up waiting for an answer after this long
MAX_REPLIES = 8
CHECK_CACHE_S = 10.0  # a second "check" within this window reuses the last answer
UPDATE_MIN_INTERVAL_S = 600.0  # at most one tray-started update per 10 minutes
REFUSED_EVENT_MIN_INTERVAL_S = 60.0  # at most one "refused" audit event a minute (the rest are counted)

ACTIONS = ("check", "update")
_REQ_ID = re.compile(r"^[A-Za-z0-9-]{1,64}$")
_REQ_NAME = re.compile(r"^" + re.escape(REQUEST_PREFIX) + r"(\d{1,5})\.json$")

# Icon / connection states.
CONNECTED = "connected"
DISCONNECTED = "disconnected"
NOT_RUNNING = "not_running"


# ── paths ──
def status_path(data_dir: Path) -> Path:
    return data_dir / STATUS_NAME


def alive_path(shared: Path, session_id: int) -> Path:
    return shared / f"{ALIVE_PREFIX}{int(session_id)}.json"


def request_path(shared: Path, session_id: int) -> Path:
    return shared / f"{REQUEST_PREFIX}{int(session_id)}.json"


def request_session(path: Path) -> int | None:
    """The session a request file names (``tray-request-<session>.json``), or None."""
    m = _REQ_NAME.match(path.name)
    return int(m.group(1)) if m else None


# ── JSON files ──
def read_json(path: Path, max_bytes: int = 256 * 1024) -> dict[str, Any] | None:
    """A JSON object from ``path``, or None (missing, too big, half-written, not an object)."""
    try:
        with open(path, "rb") as fh:
            raw = fh.read(max_bytes + 1)
    except OSError:
        return None
    if len(raw) > max_bytes:
        return None
    try:
        data = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def write_json_atomic(path: Path, data: dict[str, Any]) -> None:
    """For files a user process owns (heartbeat, request): tmp + replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    tmp.replace(path)


# ── status (service -> tray) ──
def build_status(
    *,
    version: str,
    agent_id: str,
    agent_name: str | None,
    server_url: str,
    connected: bool,
    connected_since: float | None,
    last_error: str | None,
    packaging: str,
    can_update: bool,
    log_path: str,
    replies: dict[str, dict[str, Any]],
    state: str = "running",
    update_allowed: bool = False,
    now: float | None = None,
) -> dict[str, Any]:
    """What the tray may know. Deliberately no secret, no bearer, no config path contents."""
    return {
        "state": state,
        "ts": time.time() if now is None else now,
        "agent_version": version,
        "agent_id": agent_id,
        "agent_name": agent_name,
        "server_url": server_url,
        "connected": bool(connected),
        "connected_since": connected_since,
        "last_error": last_error,
        "packaging": packaging,
        "can_update": bool(can_update),
        "update_allowed": bool(update_allowed),
        "log_path": log_path,
        "replies": replies,
    }


def status_fresh(status: dict[str, Any] | None, now: float) -> bool:
    if not status or status.get("state") != "running":
        return False
    try:
        return now - float(status.get("ts", 0)) < STATUS_STALE_S
    except (TypeError, ValueError):
        return False


def icon_state(status: dict[str, Any] | None, now: float) -> str:
    if not status_fresh(status, now):
        return NOT_RUNNING
    return CONNECTED if status.get("connected") else DISCONNECTED  # type: ignore[union-attr]


def should_exit(status: dict[str, Any] | None, own_version: str, now: float) -> str | None:
    """Why the tray should quit, or None. It quits when the service says it stopped (stop/uninstall), and when a
    running service has another version (after an update; the service then starts the new exe's tray)."""
    if not status:
        return None
    if status.get("state") == "stopped":
        return "the agent service stopped"
    if status_fresh(status, now) and status.get("agent_version") and status.get("agent_version") != own_version:
        return f"the agent service is now version {status.get('agent_version')}"
    return None


def _server_label(url: str | None) -> str:
    if not url:
        return "the server"
    return re.sub(r"^https?://", "", url).rstrip("/")


def tooltip_text(status: dict[str, Any] | None, own_version: str, now: float) -> str:
    """At most 127 characters (the NOTIFYICONDATA limit)."""
    state = icon_state(status, now)
    head = f"Local-PVE Agent {own_version}"
    if state == NOT_RUNNING:
        text = f"{head}\nThe agent service is not running"
    elif state == CONNECTED:
        text = f"{head}\nConnected to {_server_label(status.get('server_url'))}"  # type: ignore[union-attr]
    else:
        text = f"{head}\nNot connected to {_server_label(status.get('server_url'))}"  # type: ignore[union-attr]
    return text[:127]


def _clock(ts: Any) -> str:
    try:
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(float(ts)))
    except (TypeError, ValueError, OverflowError, OSError):
        return "?"


def about_text(status: dict[str, Any] | None, own_version: str, now: float) -> str:
    lines = [f"Local-PVE Agent {own_version}", ""]
    state = icon_state(status, now)
    if not status:
        lines.append("The agent service has not reported its status (is it installed and running?).")
        return "\n".join(lines)
    name = status.get("agent_name")
    agent_id = status.get("agent_id") or "?"
    lines.append(f"Agent:    {name} ({agent_id})" if name else f"Agent:    {agent_id}")
    lines.append(f"Server:   {status.get('server_url') or '?'}")
    if state == NOT_RUNNING:
        lines.append(f"Status:   the agent service is not running (last report {_clock(status.get('ts'))})")
    elif state == CONNECTED:
        since = status.get("connected_since")
        lines.append(f"Status:   connected since {_clock(since)}" if since else "Status:   connected")
    else:
        err = status.get("last_error")
        lines.append(f"Status:   not connected ({err})" if err else "Status:   not connected (retrying)")
    service_version = status.get("agent_version")
    if service_version and service_version != own_version:
        lines.append(f"Service:  version {service_version}")
    if status.get("log_path"):
        lines.append(f"Log:      {status['log_path']}")
    return "\n".join(lines)


def help_url(status: dict[str, Any] | None) -> str | None:
    """The backend's landing page (``GET /``): what the agent is, how to install and check it."""
    url = (status or {}).get("server_url")
    if not isinstance(url, str) or not re.match(r"^https?://[^\s\"'<>]+$", url):
        return None
    return url.rstrip("/") + "/"


HELP_TEXT = (
    "The Local-PVE agent connects this computer to the Local-PVE management server, so its administrators can see "
    "its status and run maintenance tasks on it (updates, scripts, files, screenshots).\n\n"
    "It runs as the Windows service \"Local-PVE Agent\" (LPVEAgent). This icon only shows its status; closing it "
    "does not stop the agent.\n\n"
    "About: version, agent name, server and connection status.\n"
    "Check for updates: asks the server for a newer agent version. Whether you may install it from here is up "
    "to the administrators; otherwise ask them to update the agent.\n"
)


# ── requests (tray -> service) ──
def make_request(action: str, request_id: str, session_id: int, now: float | None = None) -> dict[str, Any]:
    if action not in ACTIONS:
        raise ValueError(f"unknown tray action {action!r}")
    return {"id": request_id, "action": action, "session": int(session_id),
            "ts": time.time() if now is None else now}


def parse_request(data: dict[str, Any] | None) -> dict[str, Any] | None:
    """A validated request, or None. Only the action and the id are used; nothing else in the file matters."""
    if not isinstance(data, dict):
        return None
    action, rid = data.get("action"), data.get("id")
    if action not in ACTIONS or not isinstance(rid, str) or not _REQ_ID.match(rid):
        return None
    return {"id": rid, "action": action}


def trim_replies(replies: dict[str, dict[str, Any]], limit: int = MAX_REPLIES) -> dict[str, dict[str, Any]]:
    items = sorted(replies.items(), key=lambda kv: float(kv[1].get("ts", 0)))
    return dict(items[-limit:])


# ── the update check (service side, pure parts) ──
def pick_update(info: dict[str, Any] | None, packaging: str) -> dict[str, str] | None:
    """From ``/agents/package/info``: what this agent would update to (``{version, sha256, url}``), or None when the
    server has no build for this packaging. Mirrors what the backend fills in for ``agent.update``."""
    if not isinstance(info, dict):
        return None
    if packaging == "exe":
        exe = info.get("exe")
        if not isinstance(exe, dict) or not exe.get("version") or not exe.get("sha256"):
            return None
        return {"version": str(exe["version"]), "sha256": str(exe["sha256"]),
                "url": str(exe.get("url") or "/agents/download/lpve-agent.exe")}
    if not info.get("version") or not info.get("sha256"):
        return None
    return {"version": str(info["version"]), "sha256": str(info["sha256"]), "url": "/agents/package"}


def reply(action: str, state: str, *, current: str, latest: str | None = None, message: str = "",
          can_update: bool = False, allowed: bool | None = None, now: float | None = None) -> dict[str, Any]:
    """``can_update``: the tray may offer "Update now" (installable **and** allowed). ``allowed``: the server's
    ``tray.allow_update`` (None = not said)."""
    r = {"action": action, "state": state, "current": current, "latest": latest, "message": message,
         "can_update": bool(can_update), "ts": time.time() if now is None else now}
    if allowed is not None:
        r["allowed"] = bool(allowed)
    return r


NOT_ALLOWED_TEXT = ("Updating the agent from this icon is turned off for this computer. "
                    "Ask an administrator to update it.")


def describe_reply(r: dict[str, Any]) -> tuple[str, bool]:
    """(text for the dialog, offer an "Update now?" question)."""
    state, current, latest = r.get("state"), r.get("current"), r.get("latest")
    msg = r.get("message") or ""
    if state == "up_to_date":
        return f"The agent is up to date (version {current}).", False
    if state == "available":
        if r.get("can_update"):
            return (f"Version {latest} is available (this computer has {current}).\n\n"
                    "Update now? The agent restarts for a few seconds; nothing else on this computer is "
                    "affected."), True
        if r.get("allowed") is False:
            return (f"An update is available: version {latest} (this computer has {current}).\n\n"
                    + NOT_ALLOWED_TEXT), False
        return (f"Version {latest} is available (this computer has {current}).\n\n"
                "This installation can't update itself; ask your administrator."), False
    if state == "updating":
        return f"Updating the agent to version {latest}. It restarts in a few seconds.", False
    if state == "busy":
        return "An update is already running.", False
    if state == "refused":
        return msg or NOT_ALLOWED_TEXT, False
    if state == "unavailable":
        return msg or "The server has no agent build to compare with.", False
    return f"The update check failed: {msg or 'unknown error'}", False


# ── which sessions need a tray (service side) ──
@dataclass
class _Launch:
    last: float
    failures: int = 0


@dataclass
class TrayPlanner:
    """Decides in which sessions to (re)start the tray. A session whose tray has a fresh heartbeat needs nothing; a
    session without one gets a launch, then waits ``grace_s`` for the heartbeat, with a doubling back-off (capped)
    while launches keep failing, so a tray that crashes at start doesn't spawn a process every few seconds."""

    grace_s: float = HEARTBEAT_STALE_S
    max_backoff_s: float = 300.0
    _launches: dict[int, _Launch] = field(default_factory=dict)

    def backoff(self, failures: int) -> float:
        return min(self.max_backoff_s, self.grace_s * (2 ** failures))

    def plan(self, sessions: set[int], fresh: set[int], now: float) -> list[int]:
        for sid in list(self._launches):
            if sid not in sessions:
                del self._launches[sid]  # logged off: start over next time
        out: list[int] = []
        for sid in sorted(sessions):
            entry = self._launches.get(sid)
            if sid in fresh:
                if entry is not None:
                    entry.failures = 0
                continue
            if entry is None:
                self._launches[sid] = _Launch(last=now)
                out.append(sid)
                continue
            wait = self.backoff(entry.failures)
            if now - entry.last >= wait:
                entry.failures += 1
                entry.last = now
                out.append(sid)
        return out

    def forget(self, sid: int) -> None:
        """A tray that quit on purpose (new version): relaunch without waiting."""
        self._launches.pop(sid, None)


def heartbeat_fresh(data: dict[str, Any] | None, now: float) -> bool:
    if not data:
        return False
    try:
        return now - float(data.get("ts", 0)) < HEARTBEAT_STALE_S
    except (TypeError, ValueError):
        return False
