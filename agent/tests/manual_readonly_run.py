"""Manual check: run the real agent (foreground, in-process) against a fake backend on localhost and send it
READ-ONLY requests only. Not collected by pytest.

    .venv\\Scripts\\python tests\\manual_readonly_run.py [--with-winupdate]

Nothing on the machine is changed: the only process killed is a dummy this script starts itself.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from websockets.asyncio.server import serve  # noqa: E402

from lpve_agent.agent import run_agent  # noqa: E402
from lpve_agent.config import Config  # noqa: E402
from lpve_agent.logsetup import setup_logging  # noqa: E402

READ_ONLY = {"ping", "sysinfo", "processes.list", "startup.list", "rdp.status", "winupdate.status", "screenshot",
             "shell.run", "processes.kill"}
HARMLESS_COMMANDS = {"whoami", "echo lpve-agent test", "Start-Sleep -Seconds 30"}


def summarize(action: str, msg: dict) -> str:
    if not msg.get("ok"):
        return f"ERROR {msg['error']}"
    r = msg["result"]
    if action == "sysinfo":
        return (f"{r['hostname']} | {r['os_name']} {r['os_version']} | cpu {r['cpu']['model']} "
                f"{r['cpu']['cores']}c/{r['cpu']['threads']}t {r['cpu']['percent']}% | mem {r['memory']['percent']}% | "
                f"{len(r['disks'])} disks | uptime {r['uptime_s']}s | ips {r['ips']} | raw {len(r.get('raw') or '')} chars")
    if action == "processes.list":
        return f"{len(r['processes'])} processes; first: {r['processes'][0]}"
    if action == "startup.list":
        return f"{len(r['items'])} items: " + ", ".join(f"{i['name']}[{i['location']},{'on' if i['enabled'] else 'off'}]" for i in r["items"])
    if action == "winupdate.status":
        return (f"{len(r['pending'])} pending, reboot_pending={r['reboot_pending']}, last_install={r['last_install']}; "
                + "; ".join(f"{u['kb']} {u['title'][:50]}" for u in r["pending"][:5]))
    if action == "screenshot":
        size = len(base64.b64decode(r["data_b64"]))
        return f"{r['mime']} {r['width']}x{r['height']}, {size} bytes PNG (not written to disk)"
    return json.dumps(r)[:300]


async def main(with_winupdate: bool) -> None:
    workdir = Path(tempfile.mkdtemp(prefix="lpve-agent-manual-"))
    setup_logging(workdir / "agent.log", console=False)
    done = asyncio.Event()
    results: list[tuple[str, str, float]] = []
    dummy = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(300)"])

    async def backend(ws):
        hello = json.loads(await ws.recv())
        print("HELLO:", json.dumps({k: v for k, v in hello.items() if k != "capabilities"}))
        print("CAPABILITIES:", hello["capabilities"])
        await ws.send(json.dumps({"type": "welcome", "agent_id": "manual", "name": "manual"}))

        async def call(action: str, params: dict | None = None, cancel_after: float | None = None):
            assert action in READ_ONLY
            if action == "shell.run":
                assert params and params["command"] in HARMLESS_COMMANDS
            job = uuid.uuid4().hex[:8]
            t0 = time.monotonic()
            await ws.send(json.dumps({"type": "request", "id": job, "action": action, "params": params or {}}))
            if cancel_after is not None:
                await asyncio.sleep(cancel_after)
                await ws.send(json.dumps({"type": "cancel", "id": job}))
            out = []
            while True:
                msg = json.loads(await asyncio.wait_for(ws.recv(), 600))
                if msg.get("id") != job:
                    continue
                if msg["type"] == "output":
                    out.append(f"{msg['stream']}:{msg['data']!r}")
                elif msg["type"] == "result":
                    line = summarize(action, msg)
                    if out:
                        line += " | output " + " ".join(out)[:300]
                    label = action + (f" ({params.get('shell')}: {params.get('command')})" if action == "shell.run" else "")
                    results.append((label, line, time.monotonic() - t0))
                    return msg

        await call("ping")
        await call("sysinfo")
        await call("processes.list")
        if sys.platform == "win32":
            await call("startup.list")
            await call("rdp.status")
            if with_winupdate:
                await call("winupdate.status")
        await call("screenshot")
        shells = [("powershell", "whoami"), ("cmd", "echo lpve-agent test")] if sys.platform == "win32" else [("bash", "whoami")]
        for shell, cmd in shells:
            await call("shell.run", {"shell": shell, "command": cmd, "timeout_s": 60})
        if sys.platform == "win32":
            await call("shell.run", {"shell": "powershell", "command": "Start-Sleep -Seconds 30"}, cancel_after=2)
        await call("processes.kill", {"pid": dummy.pid})
        await ws.close(1000)
        done.set()

    stop = asyncio.Event()
    try:
        async with serve(backend, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            cfg = Config(f"http://127.0.0.1:{port}", "manual-agent", "manual-secret")
            agent = asyncio.create_task(run_agent(cfg, foreground=True, stop=stop))
            await asyncio.wait_for(done.wait(), 900)
            stop.set()
            await asyncio.wait_for(agent, 30)
    finally:
        if dummy.poll() is None:
            dummy.kill()
        print(f"dummy process {dummy.pid} exit code: {dummy.wait(5)}")
    for label, line, secs in results:
        print(f"- {label} [{secs:.1f}s]: {line}")
    print(f"log: {workdir / 'agent.log'}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--with-winupdate", action="store_true", help="also run winupdate.status (search only, slow)")
    asyncio.run(main(parser.parse_args().with_winupdate))
