"""Kill guards, process listing, streamed commands. The only process killed is a dummy we spawn."""

from __future__ import annotations

import asyncio
import base64
import os
import subprocess
import sys
import time
from types import SimpleNamespace

import psutil
import pytest
from conftest import make_ctx, run

from lpve_agent import procs
from lpve_agent.actions import common
from lpve_agent.protocol import ActionError

DUMMY = [sys.executable, "-c", "import time; time.sleep(120)"]


def code_of(exc_info) -> str:
    return exc_info.value.code


@pytest.mark.parametrize("pid", [0, 1, 4])
def test_protected_pids_refused(pid):
    with pytest.raises(ActionError) as info:
        procs.kill_targets({"pid": pid})
    assert code_of(info) == "bad_params"


def test_self_and_parent_refused():
    for pid in (os.getpid(), os.getppid()):
        with pytest.raises(ActionError) as info:
            procs.kill_targets({"pid": pid})
        assert code_of(info) == "bad_params"


def test_guard_set():
    assert procs.protected_pids(100, 50) == frozenset({0, 1, 4, 100, 50})


def test_critical_names(monkeypatch):
    monkeypatch.setattr(procs, "IS_WINDOWS", True)
    for name in ("csrss.exe", "LSASS.EXE", "winlogon", "System"):
        with pytest.raises(ActionError) as info:
            procs.kill_targets({"name": name})
        assert code_of(info) == "bad_params"
    with pytest.raises(ActionError):
        procs.check_kill_target(999, "smss.exe", {0})


def test_name_matching(monkeypatch):
    monkeypatch.setattr(procs, "IS_WINDOWS", True)
    assert procs.name_matches("Notepad.exe", "notepad")
    assert procs.name_matches("notepad.exe", "NOTEPAD.EXE")
    assert not procs.name_matches("notepad2.exe", "notepad")
    monkeypatch.setattr(procs, "IS_WINDOWS", False)
    assert procs.name_matches("bash", "bash") and not procs.name_matches("Bash", "bash")


def fake_iter(entries):
    def it(attrs=None):
        for pid, name in entries:
            yield SimpleNamespace(info={"pid": pid, "name": name}, pid=pid)

    return it


def test_kill_by_name_resolution_is_mocked(monkeypatch):
    """Name-based kill is only exercised with a fake process table (never kill real processes by name)."""
    monkeypatch.setattr(procs, "IS_WINDOWS", True)
    monkeypatch.setattr(procs.psutil, "process_iter", fake_iter([(10, "app.exe"), (11, "App.exe"), (12, "other.exe")]))
    found = procs.kill_targets({"name": "app"}, guarded=frozenset({0, 1, 4}))
    assert [p.pid for p in found] == [10, 11]

    monkeypatch.setattr(procs.psutil, "process_iter", fake_iter([(77, "python.exe")]))
    with pytest.raises(ActionError) as info:
        procs.kill_targets({"name": "python.exe"}, guarded=frozenset({77}))
    assert code_of(info) == "bad_params"
    with pytest.raises(ActionError) as info:
        procs.kill_targets({"name": "ghost.exe"}, guarded=frozenset())
    assert code_of(info) == "failed"


def test_kill_dummy_process_for_real():
    dummy = subprocess.Popen(DUMMY)
    try:
        time.sleep(0.2)

        async def main():
            ctx, _ = make_ctx()
            return await common.processes_kill(ctx, {"pid": dummy.pid})

        result = run(main())
        assert result == {"killed": [dummy.pid]}
        assert dummy.wait(5) is not None
    finally:
        if dummy.poll() is None:
            dummy.kill()


def test_kill_missing_pid():
    dummy = subprocess.Popen(DUMMY)
    dummy.kill()
    dummy.wait()
    with pytest.raises(ActionError) as info:
        procs.kill_targets({"pid": dummy.pid})
    assert code_of(info) in ("failed", "bad_params")


def test_list_processes_shape():
    rows = procs.list_processes(sample_s=0.05)
    me = [r for r in rows if r["pid"] == os.getpid()]
    assert me and set(me[0]) == {"pid", "name", "user", "cpu_percent", "memory_rss", "status", "cmdline"}
    assert all(len(r["cmdline"]) <= 300 for r in rows)


def test_shell_invocations():
    argv, enc = procs.shell_invocation("powershell", "Write-Output 'a \"b\"'")
    assert argv[0] == "powershell.exe" and argv[-2] == "-EncodedCommand" and enc == "utf-8"
    script = base64.b64decode(argv[-1]).decode("utf-16-le")
    assert script.endswith("Write-Output 'a \"b\"'")
    line, _ = procs.shell_invocation("cmd", 'echo "x" & ver')
    assert line == 'cmd.exe /d /s /c "echo "x" & ver"'
    assert procs.shell_invocation("bash", "echo $HOME")[0] == ["bash", "-c", "echo $HOME"]
    assert procs.shell_invocation("sh", "id")[0] == ["/bin/sh", "-c", "id"]
    assert procs.shell_invocation("zsh", "print -r x")[0] == ["/bin/zsh", "-c", "print -r x"]  # macOS (2.7.0)
    with pytest.raises(ActionError):
        procs.shell_invocation("fish", "x")


def py_argv(code: str) -> list[str]:
    return [sys.executable, "-c", code]


def test_run_streaming_output_and_exit_code():
    async def main():
        ctx, rec = make_ctx()
        task = asyncio.create_task(ctx.batcher.run())
        res = await procs.run_streaming(
            ctx, py_argv("import sys; print('hello'); print('oops', file=sys.stderr); sys.exit(3)"), "utf-8", 30
        )
        await ctx.batcher.flush()
        task.cancel()
        return res, rec

    res, rec = run(main())
    assert res["exit_code"] == 3 and res["timed_out"] is False
    out = "".join(f["data"] for f in rec.frames if f["stream"] == "stdout")
    err = "".join(f["data"] for f in rec.frames if f["stream"] == "stderr")
    assert out.strip() == "hello" and err.strip() == "oops"


def test_run_streaming_timeout_kills_tree():
    async def main():
        ctx, _ = make_ctx()
        return await procs.run_streaming(ctx, py_argv("import time; print('x', flush=True); time.sleep(60)"), "utf-8", 1)

    t0 = time.monotonic()
    res = run(main())
    assert res["timed_out"] is True and time.monotonic() - t0 < 15


def test_run_streaming_cancel_kills_process():
    pids: list[int] = []

    async def main():
        ctx, _ = make_ctx()
        task = asyncio.create_task(
            procs.run_streaming(ctx, py_argv("import os, time; print(os.getpid(), flush=True); time.sleep(60)"), "utf-8", 60)
        )
        await asyncio.sleep(1.0)
        for p in psutil.Process().children(recursive=True):
            pids.append(p.pid)
        ctx.trigger_cancel()
        with pytest.raises((ActionError, asyncio.CancelledError)):
            await asyncio.wait_for(task, 15)

    run(main())
    assert pids
    time.sleep(0.3)
    assert not any(psutil.pid_exists(p) and psutil.Process(p).status() != psutil.STATUS_ZOMBIE for p in pids)


def test_missing_shell_is_not_supported():
    async def main():
        ctx, _ = make_ctx()
        await procs.run_streaming(ctx, ["definitely-not-a-shell-xyz"], "utf-8", 5)

    with pytest.raises(ActionError) as info:
        run(main())
    assert code_of(info) == "not_supported"


def test_reboot_is_only_scheduled_via_mock(monkeypatch):
    calls = []
    monkeypatch.setattr(common, "_start_reboot", lambda delay: calls.append(delay))

    async def main():
        ctx, _ = make_ctx()
        res = await common.power_reboot(ctx, {"delay_s": 0})
        await asyncio.sleep(0.8)
        return res

    assert run(main()) == {"scheduled": True, "delay_s": 0}
    assert calls == [0]
    monkeypatch.setattr(common, "IS_WINDOWS", True)
    assert common.reboot_argv(5)[:4] == ["shutdown.exe", "/r", "/t", "5"]
    monkeypatch.setattr(common, "IS_WINDOWS", False)
    assert common.reboot_argv(0) == ["systemctl", "reboot"]
