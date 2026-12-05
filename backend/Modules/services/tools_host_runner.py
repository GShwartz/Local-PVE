"""
Runs bootstrap.sh for Integrations → Portainer tools host, and keeps the live log (in memory, single process,
like the agent hub). Two ways to reach the host (the user's choice: both):

  SSH    asyncssh with the login typed for this run (never stored). As root the script goes to `bash -s` on
         stdin, so nothing with a secret touches the host's disk. As another user it is staged in a 0600 temp
         file (`mktemp`), run with `sudo -S` (password on stdin) or `sudo -n`, and deletes itself on start.
         Host keys are not pinned (as for Remote SSH); the fingerprint goes into the log.
  agent  the Linux agent's script.run (runs as root): the script is staged as an agent transfer scoped to that
         agent and deleted as soon as the job ends.

Cancel closes the SSH channel / cancels the agent job. bootstrap.sh can always be run again on the same host
(it resumes), or the host removed. A backend restart loses a running run (the SSH session ends with it).
"""
from __future__ import annotations

import asyncio
import shlex
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

from Modules.services import tools_host_pure as P

MAX_LINES = 20000
MAX_RUNNING = 4
KEEP_ENDED_S = 6 * 3600
KEEP_ENDED = 30
AGENT_SCRIPT_TIMEOUT_S = 3600


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _log():
    try:
        from main import logger
        return logger
    except Exception:  # offline checks
        import logging
        return logging.getLogger("tools_host")


class Run:
    def __init__(self, mode: str, access: Dict[str, Any], public_access: Dict[str, Any], settings: Dict[str, Any],
                 secrets: List[str], requested_by: Optional[str], deployment_id: Optional[str], purge: bool = False):
        self.id = str(uuid.uuid4())
        self.mode = mode
        self.access = access            # with secrets: only for the executor, dropped at the end
        self.public_access = public_access
        self.settings = settings
        self.purge = purge
        self.requested_by = requested_by
        self.deployment_id = deployment_id
        self.target = (f"agent:{access['agent_id']}" if access["kind"] == "agent"
                       else f"ssh:{access['host'].lower()}")
        self._secrets = secrets
        self.status = "running"         # running | ok | failed | cancelled
        self.exit_code: Optional[int] = None
        self.error: Optional[str] = None
        self.result: Optional[Dict[str, Any]] = None
        self.ssh_pubkey: Optional[str] = None
        self.lines: List[tuple] = []    # (seq, text)
        self.seq = 0
        self.truncated = False
        self._partial = ""
        self.started_at = _now()
        self.ended_at: Optional[datetime] = None
        self.ended_mono: Optional[float] = None
        self.cancel_requested = False
        self.on_cancel: Optional[Callable[[], Any]] = None
        self.task: Optional[asyncio.Task] = None
        self.done = asyncio.Event()

    @property
    def running(self) -> bool:
        return self.status == "running"

    # ── log ──────────────────────────────────────────────────────────────────
    def note(self, text: str) -> None:
        """A line from the app itself (not the host)."""
        self._add(f"[local-pve] {text}")

    def feed(self, data: str) -> None:
        data = (self._partial + data.replace("\r\n", "\n")).replace("\r", "\n")
        parts = data.split("\n")
        self._partial = parts.pop()
        if len(self._partial) > 8192:  # a very long line without a newline: flush it
            parts.append(self._partial)
            self._partial = ""
        for line in parts:
            self._line(line)

    def flush(self) -> None:
        if self._partial:
            self._line(self._partial)
            self._partial = ""

    def _line(self, line: str) -> None:
        line = P.redact(line, self._secrets)
        if line.startswith(P.RESULT_PREFIX):
            parsed = P.parse_result(line)
            if parsed:
                self.result = parsed
                return  # machine-readable; the page shows it as the result, not as log text
        self._add(line)

    def _add(self, text: str) -> None:
        self.seq += 1
        self.lines.append((self.seq, text[:4000]))
        if len(self.lines) > MAX_LINES:
            del self.lines[: len(self.lines) - MAX_LINES]
            self.truncated = True

    def text_lines(self) -> List[str]:
        return [t for _, t in self.lines]

    # ── end ──────────────────────────────────────────────────────────────────
    def finish(self, status: str, exit_code: Optional[int] = None, error: Optional[str] = None) -> None:
        if not self.running:
            return
        self.flush()
        self.status = status
        self.exit_code = exit_code
        self.error = error
        if self.mode == "deploy":
            self.ssh_pubkey = P.find_ssh_pubkey(self.text_lines())
        self.ended_at = _now()
        self.ended_mono = time.monotonic()
        self.access = {k: v for k, v in self.access.items() if k in ("kind", "host", "port", "username", "agent_id")}
        self._secrets = []
        self.done.set()

    def summary(self) -> Dict[str, Any]:
        return {"id": self.id, "mode": self.mode, "status": self.status, "target": self.public_access,
                "deployment_id": self.deployment_id, "components": self.settings.get("components"),
                "host_ip": (self.result or {}).get("host_ip") or self.settings.get("host_ip") or None,
                "purge": self.purge, "requested_by": self.requested_by, "started_at": self.started_at,
                "ended_at": self.ended_at, "exit_code": self.exit_code, "error": self.error}

    def to_dict(self, since: int = 0) -> Dict[str, Any]:
        out = self.summary()
        out.update({"lines": [{"seq": s, "text": t} for s, t in self.lines if s > since],
                    "seq": self.seq, "truncated": self.truncated, "result": self.public_result(),
                    "ssh_pubkey": self.ssh_pubkey})
        return out

    def public_result(self) -> Optional[Dict[str, Any]]:
        if not self.result:
            return None
        r = dict(self.result)
        r["links"] = P.links(r)
        r["has_ca_root"] = bool(r.pop("ca_root_pem", ""))
        return r


class RunManager:
    def __init__(self) -> None:
        self.runs: Dict[str, Run] = {}

    def _purge(self) -> None:
        now = time.monotonic()
        ended = sorted((r for r in self.runs.values() if not r.running), key=lambda r: r.ended_mono or 0)
        for r in ended:
            if now - (r.ended_mono or now) > KEEP_ENDED_S:
                self.runs.pop(r.id, None)
        ended = [r for r in ended if r.id in self.runs]
        for r in ended[: max(0, len(ended) - KEEP_ENDED)]:
            self.runs.pop(r.id, None)

    def busy(self, target: str) -> Optional[Run]:
        for r in self.runs.values():
            if r.running and r.target == target:
                return r
        return None

    def running_count(self) -> int:
        return sum(1 for r in self.runs.values() if r.running)

    def add(self, run: Run) -> None:
        self._purge()
        self.runs[run.id] = run

    def get(self, run_id: str) -> Optional[Run]:
        return self.runs.get(run_id)

    def list(self) -> List[Run]:
        self._purge()
        return sorted(self.runs.values(), key=lambda r: r.started_at, reverse=True)

    async def cancel(self, run: Run) -> bool:
        if not run.running or run.cancel_requested:
            return False
        run.cancel_requested = True
        run.note("Cancelling…")
        if run.on_cancel:
            try:
                res = run.on_cancel()
                if asyncio.iscoroutine(res):
                    await res
            except Exception:
                pass
        return True


manager = RunManager()


# ── executors ────────────────────────────────────────────────────────────────

async def execute_ssh(run: Run, script: str) -> None:
    """Run the script over SSH and stream its output into the run. Ends the run."""
    from Modules.routes import ssh as ssh_mod  # asyncssh + open_ssh (Remote SSH's connect, same error mapping)
    if ssh_mod.asyncssh is None:
        run.finish("failed", error="SSH is not available: the backend lacks asyncssh (pip install -r requirements.txt)")
        return
    asyncssh = ssh_mod.asyncssh
    a = run.access
    run.note(f"Connecting to {a['username']}@{a['host']}:{a['port']} over SSH…")
    req = {"username": a["username"], "password": a.get("password"), "private_key": a.get("private_key"),
           "passphrase": a.get("passphrase"), "port": a["port"]}
    try:
        conn = await ssh_mod.open_ssh(a["host"], req)
    except ssh_mod.ConnectError as e:
        run.finish("failed", error=e.message)
        return
    staged: Optional[str] = None
    proc = None
    try:
        try:
            fp = conn.get_server_host_key().get_fingerprint("sha256")
            run.note(f"Connected. Host key {fp} (not pinned).")
        except Exception:
            run.note("Connected.")

        def cancel() -> None:
            try:
                if proc is not None:
                    proc.close()
            finally:
                conn.close()
        run.on_cancel = cancel

        if a["username"] == "root":
            cmd, stdin = "bash -s", script
        else:
            res = await conn.run(P.SUDO_STAGE_CMD, input=script, check=False)
            staged = (res.stdout or "").strip() if isinstance(res.stdout, str) else ""
            if res.exit_status != 0 or "/lpve-tools-run." not in staged:
                run.finish("failed", error=f"could not stage the script on the host: {(res.stderr or '')[:300]}".strip())
                return
            pw = a.get("sudo_password")
            cmd, stdin = P.sudo_run_cmd(staged, bool(pw)), (pw + "\n" if pw else "")
            run.note(f"Running as root through sudo ({'with' if pw else 'without'} a password).")
        proc = await conn.create_process(cmd, stderr=asyncssh.STDOUT, encoding="utf-8", errors="replace")
        if stdin:
            proc.stdin.write(stdin)
        proc.stdin.write_eof()
        while True:
            chunk = await proc.stdout.read(65536)
            if not chunk:
                break
            run.feed(chunk)
        await proc.wait()
        code = proc.exit_status
        if run.cancel_requested:
            run.finish("cancelled", exit_code=code, error="cancelled by the user")
        elif code == 0:
            run.finish("ok", exit_code=0)
        else:
            msg = "sudo refused (wrong password, or the user may not use sudo)" if staged and code == 1 and \
                not any(l.startswith("==> ") for l in run.text_lines()) else f"bootstrap.sh ended with exit code {code}"
            run.finish("failed", exit_code=code, error=msg)
    except (asyncssh.Error, OSError) as e:
        if run.cancel_requested:
            run.finish("cancelled", error="cancelled by the user")
        else:
            run.finish("failed", error=f"SSH connection lost: {getattr(e, 'reason', None) or e}"[:300])
    finally:
        if staged:  # normally gone already (the script deletes itself on start)
            try:
                await asyncio.wait_for(conn.run(f"rm -f -- {shlex.quote(staged)}", check=False), timeout=10)
            except Exception:
                pass
        conn.close()


async def execute_agent(run: Run, script: str, agent: Dict[str, Any]) -> None:
    """Run the script through the agent's script.run (bash, as the agent's user: root for the service)."""
    from Modules.services.agent_hub import AgentOffline, hub
    from Modules.services.agent_transfers import get_transfer_store
    from Modules.services.agents_pure import validate_action

    aid = run.access["agent_id"]
    name = agent.get("name") or agent.get("hostname") or aid
    run.note(f"Sending the script to agent {name} ({aid[:8]})…")
    tstore = get_transfer_store()
    meta = tstore.put_bytes(script.encode("utf-8"), "lpve-tools-host.sh", agent_id=aid, direction="to_agent")
    try:
        params = validate_action("script.run", {"interpreter": "bash", "url": f"/agents/files/{meta['transfer_id']}",
                                                "sha256": meta["sha256"], "args": [],
                                                "timeout_s": AGENT_SCRIPT_TIMEOUT_S}, "linux")
        try:
            job = await hub.start_job(aid, "script.run", params, requested_by=run.requested_by)
        except AgentOffline:
            run.finish("failed", error="the agent is offline")
            return
        run.note("The agent is running it.")
        run.on_cancel = lambda: hub.cancel(job)
        seq = 0
        while True:
            await hub.wait(job, 1.0)
            for c in job.output.since(seq):
                seq = c["seq"]
                run.feed(c["data"])
            if not job.running:
                break
        result = job.result if isinstance(job.result, dict) else {}
        code = result.get("exit_code")
        if job.status == "cancelled" or run.cancel_requested:
            run.finish("cancelled", exit_code=code, error="cancelled by the user")
        elif job.status != "ok":
            run.finish("failed", error=((job.error or {}).get("message") or job.status)[:300])
        elif result.get("timed_out"):
            run.finish("failed", exit_code=code, error=f"stopped after {AGENT_SCRIPT_TIMEOUT_S // 60} minutes")
        elif code == 0:
            run.finish("ok", exit_code=0)
        else:
            run.finish("failed", exit_code=code, error=f"bootstrap.sh ended with exit code {code}")
    finally:
        tstore.remove(meta["transfer_id"])


# ── after a run: the record and the audit ────────────────────────────────────

async def record(run: Run, store) -> Optional[Dict[str, Any]]:
    """Save what the run changed (deploy / remove; a dry run changes nothing) and audit it."""
    rec: Optional[Dict[str, Any]] = None
    info = run.result if run.result and run.result.get("kind") == run.mode else None
    try:
        existing = await store.get(run.deployment_id) if run.deployment_id else None
        if run.mode == "deploy":
            host = ((info or {}).get("host_ip") or run.settings.get("host_ip")
                    or (existing or {}).get("host")
                    or (run.public_access.get("host") if run.public_access.get("kind") == "ssh"
                        else run.public_access.get("agent_name") or run.public_access.get("agent_id")))
            state_dir = (info or {}).get("state_dir") or run.settings.get("state_dir") or P.DEFAULTS["state_dir"]
            if existing is None:
                existing = await store.find(host, state_dir)
            new_info = dict((existing or {}).get("info") or {})
            if info:
                new_info.update(info)
            if run.ssh_pubkey:
                new_info["ansible_ssh_pubkey"] = run.ssh_pubkey
            ok = run.status == "ok" and info is not None
            status = "deployed" if ok else ((existing or {}).get("status") if (existing or {}).get("status") == "deployed"
                                            else "failed")
            settings = P.settings_from_result(run.settings, info) if info else run.settings
            rec = await store.save({"id": (existing or {}).get("id"), "host": host, "state_dir": state_dir,
                                    "status": status, "info": new_info, "access": run.public_access,
                                    "settings": settings, "last_run": _last_run(run), "updated_by": run.requested_by})
        elif run.mode == "remove" and existing is not None:
            new_info = dict(existing.get("info") or {})
            status = existing.get("status")
            if run.status == "ok":
                status = "removed"
                new_info["done"] = []
                if run.purge:
                    for k in ("ca_fingerprint", "ca_root_pem", "ansible_ssh_pubkey"):
                        new_info.pop(k, None)
                    new_info["purged"] = True
            rec = await store.save({"id": existing["id"], "status": status, "info": new_info,
                                    "access": run.public_access, "last_run": _last_run(run),
                                    "updated_by": run.requested_by})
    except Exception as e:
        _log().warning(f"tools host: could not save the record of run {run.id}: {e}")
        run.note(f"Could not save this host in the database: {e}")
    try:
        details = {"run_id": run.id, "target": run.public_access, "mode": run.mode,
                   "components": run.settings.get("components"), "host": (info or {}).get("host_ip") or None,
                   "users": (info or {}).get("users"), "exit_code": run.exit_code, "purge": run.purge or None}
        await store.audit(f"tools_host_{run.mode}", run.requested_by, {k: v for k, v in details.items() if v is not None},
                          status="success" if run.status == "ok" else "failure",
                          error_message=None if run.status == "ok" else (run.error or run.status))
    except Exception as e:
        _log().warning(f"tools host: audit failed for run {run.id}: {e}")
    return rec


def _last_run(run: Run) -> Dict[str, Any]:
    return {"run_id": run.id, "mode": run.mode, "status": run.status, "exit_code": run.exit_code,
            "error": run.error, "by": run.requested_by,
            "started_at": run.started_at.isoformat(), "ended_at": run.ended_at.isoformat() if run.ended_at else None}


async def drive(run: Run, script: str, store, agent: Optional[Dict[str, Any]] = None) -> None:
    """The run's task: execute, then record. Never raises."""
    try:
        if run.access["kind"] == "agent":
            await execute_agent(run, script, agent or {})
        else:
            await execute_ssh(run, script)
    except asyncio.CancelledError:
        run.finish("cancelled", error="the backend stopped")
        raise
    except Exception as e:  # a bug: still end the run
        _log().exception(f"tools host run {run.id} failed")
        run.finish("failed", error=f"internal error: {e}"[:300])
    finally:
        run.finish("failed", error="ended without a result")  # no-op when it already ended
        del script
    if run.status == "ok":
        run.note("Finished." if run.mode != "dry_run" else "Dry run finished: nothing was changed.")
    else:
        run.note(f"{'Cancelled' if run.status == 'cancelled' else 'Failed'}: {run.error or run.status}")
    if run.mode != "dry_run":
        await record(run, store)
