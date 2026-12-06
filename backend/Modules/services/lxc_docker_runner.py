"""
Create LXC → "Deploy a Dockerfile": the deploys themselves (in memory, single process, like the tools-host runs).

One deploy per new container:
  1. wait for Proxmox's create task, then for the container to run (create was sent with start=1);
  2. find its IPv4 (static from its config, else what /interfaces reports);
  3. sign in as root over SSH with the one-time key (asyncssh; host key not pinned, the fingerprint is logged);
  4. run lxc_docker_pure.deploy_script on `bash -s` (stdin), streaming the output into the log. The script's
     first step deletes the one-time key from root's authorized_keys.

The private key lives only in this object and is dropped when the deploy ends; a backend restart loses running
deploys (a key left in authorized_keys then has no private half anywhere). Proxmox calls use the creating
user's ticket (it lives 2 h; a deploy is capped well below that).
"""
from __future__ import annotations

import asyncio
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Dict, List, Optional

import httpx

from Modules.services import lxc_docker_pure as D
from Modules.services import lxc_pure as LP

try:
    import asyncssh
except ImportError:  # requirements.txt not installed yet: deploys are refused, the rest still works
    asyncssh = None

MAX_LINES = 5000
MAX_RUNNING = 8
KEEP_ENDED_S = 6 * 3600
KEEP_ENDED = 50
TASK_TIMEOUT_S = 15 * 60      # template unpack on slow storage
RUNNING_TIMEOUT_S = 3 * 60
IP_TIMEOUT_S = 3 * 60
SSH_TIMEOUT_S = 2 * 60
SCRIPT_TIMEOUT_S = 45 * 60
POLL_S = 3.0


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _log():
    try:
        from main import logger
        return logger
    except Exception:  # offline checks
        import logging
        return logging.getLogger("lxc_docker")


def available() -> bool:
    return asyncssh is not None


def new_key():
    """(private key object, OpenSSH public key line, comment). Never written to disk."""
    comment = f"lpve-deploy-{uuid.uuid4().hex[:16]}"
    key = asyncssh.generate_private_key("ssh-ed25519", comment=comment)
    return key, key.export_public_key("openssh").decode().strip(), comment


class ProxmoxProbe:
    """The few reads a deploy needs, with the creating user's ticket (httpx; a test transport can be injected)."""

    def __init__(self, base: str, node: str, ticket: str, csrf: str, transport=None):
        self.base, self.node = base, node
        self._kw = dict(verify=False, timeout=15.0, transport=transport,
                        headers={"CSRFPreventionToken": csrf}, cookies={"PVEAuthCookie": ticket})

    async def _get(self, path: str) -> Any:
        async with httpx.AsyncClient(**self._kw) as c:
            r = await c.get(f"{self.base}{path}")
            if r.status_code != 200:
                raise RuntimeError(f"Proxmox answered {r.status_code} for {path.rsplit('/', 1)[-1]}")
            return r.json().get("data")

    async def task(self, upid: str) -> Dict[str, Any]:
        from urllib.parse import quote
        return await self._get(f"/nodes/{self.node}/tasks/{quote(upid, safe='')}/status") or {}

    async def status(self, vmid: int) -> str:
        return (await self._get(f"/nodes/{self.node}/lxc/{vmid}/status/current") or {}).get("status", "")

    async def config(self, vmid: int) -> Dict[str, Any]:
        return await self._get(f"/nodes/{self.node}/lxc/{vmid}/config") or {}

    async def interfaces(self, vmid: int) -> Any:
        return await self._get(f"/nodes/{self.node}/lxc/{vmid}/interfaces")


async def ssh_execute(deploy: "Deploy", host: str, script: str, on_line: Callable[[str], None]) -> int:
    """Sign in with the deploy's key (retrying while sshd starts) and run the script on `bash -s`."""
    deadline = time.monotonic() + SSH_TIMEOUT_S
    last = None
    conn = None
    while time.monotonic() < deadline and not deploy.cancelled:
        try:
            conn = await asyncio.wait_for(asyncssh.connect(
                host, port=22, username="root", client_keys=[deploy._key], password=None, agent_path=None,
                known_hosts=None, config=[], keepalive_interval=30, connect_timeout=10, login_timeout=15,
            ), timeout=30)
            break
        except (OSError, asyncio.TimeoutError, asyncssh.Error) as e:  # sshd not up yet, or refused
            last = e
            await asyncio.sleep(POLL_S)
    if conn is None:
        why = f"{type(last).__name__}: {last}" if last else "timed out"
        raise RuntimeError(f"Couldn't sign in to {host} over SSH ({why}). The template needs an SSH server that "
                           f"accepts root's key.")
    async with conn:
        try:
            hk = conn.get_server_host_key()
            on_line(f"[lpve] Signed in to {host}; host key {hk.get_fingerprint('sha256')} (not pinned)")
        except Exception:
            on_line(f"[lpve] Signed in to {host}")
        proc = await conn.create_process("bash -s", stderr=asyncssh.STDOUT, encoding="utf-8", errors="replace")
        proc.stdin.write(script)
        proc.stdin.write_eof()
        async for line in proc.stdout:
            on_line(line.rstrip("\n"))
        result = await proc.wait()
        return result.exit_status if result.exit_status is not None else 255


class Deploy:
    def __init__(self, node: str, vmid: int, hostname: str, spec: Dict[str, Any], family: str, key,
                 comment: str, upid: str, requested_by: Optional[str]):
        self.id = str(uuid.uuid4())
        self.node, self.vmid, self.hostname = node, int(vmid), hostname
        self.spec = spec                       # Dockerfile + env values: only for the script, dropped at the end
        self.summary = D.summary(spec)
        self.family, self.comment, self.upid = family, comment, upid
        self._key = key
        self.requested_by = requested_by
        self.status = "running"                # running | ok | failed | cancelled
        self.step = "waiting"
        self.error: Optional[str] = None
        self.ip: Optional[str] = None
        self.lines: List[Dict[str, Any]] = []
        self._seq = 0
        self.started_at = _now()
        self.ended_at: Optional[datetime] = None
        self._ended_mono: Optional[float] = None
        self.cancelled = False
        self.task: Optional[asyncio.Task] = None

    def add(self, text: str) -> None:
        step = D.parse_step(text)
        if step:
            self.step = step
            text = f"[lpve] {D.STEP_LABELS[step]}…" if step != "done" else "[lpve] The app is running."
        self._seq += 1
        self.lines.append({"seq": self._seq, "text": text[:2000]})
        if len(self.lines) > MAX_LINES:
            del self.lines[: len(self.lines) - MAX_LINES]

    def end(self, status: str, error: Optional[str] = None) -> None:
        self.status, self.error = status, error
        if error:
            self.add(f"[lpve] {error}")
        self.ended_at = _now()
        self._ended_mono = time.monotonic()
        self.spec = {}
        self._key = None

    def public(self, since: int = 0) -> Dict[str, Any]:
        return {"id": self.id, "node": self.node, "vmid": self.vmid, "hostname": self.hostname,
                "status": self.status, "step": self.step, "step_label": D.STEP_LABELS.get(self.step, self.step),
                "error": self.error, "ip": self.ip, **{k: self.summary[k] for k in ("runtime", "image", "name", "ports", "restart")},
                "runtime_label": D.RUNTIME_LABELS.get(self.summary["runtime"], self.summary["runtime"]),
                "started_at": self.started_at.isoformat(), "ended_at": self.ended_at.isoformat() if self.ended_at else None,
                "requested_by": self.requested_by,
                "lines": [l for l in self.lines if l["seq"] > since], "last_seq": self._seq}


Executor = Callable[[Deploy, str, str, Callable[[str], None]], Awaitable[int]]
OnEnd = Callable[[Deploy], Awaitable[None]]

_deploys: Dict[str, Deploy] = {}
_latest: Dict[tuple, str] = {}       # (node, vmid) → deploy id


def _prune() -> None:
    now = time.monotonic()
    ended = sorted((d for d in _deploys.values() if d._ended_mono is not None), key=lambda d: d._ended_mono)
    for i, d in enumerate(ended):
        if now - d._ended_mono > KEEP_ENDED_S or len(ended) - i > KEEP_ENDED:
            _deploys.pop(d.id, None)
            if _latest.get((d.node, d.vmid)) == d.id:
                _latest.pop((d.node, d.vmid), None)


def running_count() -> int:
    return sum(1 for d in _deploys.values() if d.status == "running")


def for_container(node: str, vmid: int) -> Optional[Deploy]:
    _prune()
    did = _latest.get((node, int(vmid)))
    return _deploys.get(did) if did else None


def reset() -> None:  # offline checks
    for d in list(_deploys.values()):
        if d.task and not d.task.done():
            d.task.cancel()
    _deploys.clear()
    _latest.clear()


async def _first_ipv4(probe, vmid: int, deploy: Deploy) -> str:
    static = LP.config_ips(await probe.config(vmid))["ipv4"]
    if static:
        return static[0]
    deadline = time.monotonic() + IP_TIMEOUT_S
    while time.monotonic() < deadline and not deploy.cancelled:
        try:
            v4 = LP.live_ips(await probe.interfaces(vmid))["ipv4"]
            if v4:
                return v4[0]
        except Exception:
            pass
        await asyncio.sleep(POLL_S)
    raise RuntimeError("The container got no IPv4 address (DHCP?); Local-PVE needs one to sign in over SSH.")


async def _run(deploy: Deploy, probe, execute: Executor, on_end: Optional[OnEnd]) -> None:
    log = _log()
    try:
        deploy.add(f"[lpve] Waiting for Proxmox to create CT {deploy.vmid}…")
        deadline = time.monotonic() + TASK_TIMEOUT_S
        while True:
            t = await probe.task(deploy.upid)
            if t.get("status") == "stopped":
                if t.get("exitstatus") != "OK":
                    raise RuntimeError(f"Proxmox couldn't create the container: {t.get('exitstatus') or 'failed'}")
                break
            if time.monotonic() > deadline:
                raise RuntimeError("Proxmox's create task took too long.")
            await asyncio.sleep(POLL_S)
        deadline = time.monotonic() + RUNNING_TIMEOUT_S
        while (await probe.status(deploy.vmid)) != "running":
            if time.monotonic() > deadline:
                raise RuntimeError("The container didn't start.")
            await asyncio.sleep(POLL_S)
        deploy.ip = await _first_ipv4(probe, deploy.vmid, deploy)
        deploy.step = "connecting"
        deploy.add(f"[lpve] Container is running at {deploy.ip}; signing in over SSH…")
        script = D.deploy_script(deploy.spec, deploy.family, deploy.comment)
        code = await asyncio.wait_for(execute(deploy, deploy.ip, script, deploy.add), timeout=SCRIPT_TIMEOUT_S)
        if code == 0 and deploy.step == "done":
            deploy.end("ok")
        else:
            label = D.STEP_LABELS.get(deploy.step, deploy.step).lower()
            deploy.end("failed", f"The deploy stopped while {label} (exit code {code}). See the lines above.")
    except asyncio.CancelledError:
        deploy.end("cancelled", "Cancelled.")
        raise
    except asyncio.TimeoutError:
        deploy.end("failed", "The deploy took longer than 45 minutes.")
    except Exception as e:
        deploy.end("failed", str(e) or type(e).__name__)
    finally:
        log.info(f"LXC Dockerfile deploy {deploy.id} CT {deploy.vmid} on {deploy.node}: {deploy.status}")
        if on_end:
            try:
                await on_end(deploy)
            except Exception as e:  # the audit never fails the deploy
                log.warning(f"Deploy end hook failed: {type(e).__name__}")


def start(node: str, vmid: int, hostname: str, spec: Dict[str, Any], family: str, key, comment: str, upid: str,
          requested_by: Optional[str], probe, execute: Optional[Executor] = None,
          on_end: Optional[OnEnd] = None) -> Deploy:
    _prune()
    deploy = Deploy(node, vmid, hostname, spec, family, key, comment, upid, requested_by)
    _deploys[deploy.id] = deploy
    _latest[(node, int(vmid))] = deploy.id
    deploy.task = asyncio.get_running_loop().create_task(_run(deploy, probe, execute or ssh_execute, on_end))
    return deploy
