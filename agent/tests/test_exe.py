"""The exe build (lpve-agent.exe): helper argv, self-update by exe swap, runtime flags and entry-point routing.
Nothing here installs a service or touches the real Program Files."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from lpve_agent import __main__ as cli
from lpve_agent import runtime, update, win_session
from lpve_agent.config import Config
from lpve_agent.protocol import ActionError

CFG = Config(server_url="http://10.0.0.5:8000", agent_id="a1", agent_secret="s" * 43)


def test_helper_command_source_and_frozen(monkeypatch, tmp_path):
    argv = win_session.helper_command("screenshot", "out.png", "--monitor", "1")
    assert argv[1:] == ["-m", "lpve_agent.session_helper", "screenshot", "out.png", "--monitor", "1"]

    exe = tmp_path / "lpve-agent.exe"
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(exe))
    assert win_session.helper_command("screenshot", "o.png") == [str(exe), "session-helper", "screenshot", "o.png"]
    assert win_session.helper_cwd() == str(tmp_path.resolve())


def make_exe(tmp_path: Path) -> Path:
    exe = tmp_path / "lpve-agent.exe"
    exe.write_bytes(b"old exe")
    return exe


def test_apply_exe_update_swaps(tmp_path):
    exe = make_exe(tmp_path)
    data = b"new exe 9.1.0"
    seen = []
    old = update.apply_exe_update(
        CFG, exe,
        {"url": "/agents/download/lpve-agent.exe", "sha256": update.sha256_hex(data), "version": "9.1.0"},
        fetch=lambda url, cfg: seen.append(url) or data,
        version_of=lambda p: "9.1.0",
    )
    assert seen == ["http://10.0.0.5:8000/agents/download/lpve-agent.exe"]
    assert exe.read_bytes() == data
    assert old == update.old_exe_path(exe) and old.read_bytes() == b"old exe"
    assert not update.new_exe_path(exe).exists()
    update.cleanup_old_exe(exe)
    assert not old.exists()


@pytest.mark.parametrize(
    "params, version_seen, code",
    [
        ({"version": "1.0.0"}, "1.0.0", "bad_params"),  # not newer
        ({"sha256": "0" * 64}, "9.1.0", "failed"),  # hash mismatch
        ({}, "9.0.0", "failed"),  # the exe reports another version
        ({"url": "http://evil.example/x.exe"}, "9.1.0", "bad_params"),  # other origin
    ],
)
def test_apply_exe_update_rejects(tmp_path, params, version_seen, code):
    exe = make_exe(tmp_path)
    data = b"new exe"
    good = {"url": "/agents/download/lpve-agent.exe", "sha256": update.sha256_hex(data), "version": "9.1.0"}
    with pytest.raises(ActionError) as info:
        update.apply_exe_update(CFG, exe, {**good, **params}, fetch=lambda u, c: data, version_of=lambda p: version_seen)
    assert info.value.code == code
    assert exe.read_bytes() == b"old exe"  # untouched
    assert not update.new_exe_path(exe).exists()
    assert not update.old_exe_path(exe).exists()


def test_swap_exe_rolls_back(tmp_path, monkeypatch):
    exe = make_exe(tmp_path)
    new = update.new_exe_path(exe)
    new.write_bytes(b"new")
    real_rename = Path.rename

    def flaky_rename(self, target):
        if self == new:
            raise OSError("locked")
        return real_rename(self, target)

    monkeypatch.setattr(Path, "rename", flaky_rename)
    with pytest.raises(OSError):
        update.swap_exe(exe, new)
    assert exe.read_bytes() == b"old exe"


def test_can_self_update_frozen(monkeypatch, tmp_path):
    install_dir = tmp_path / "LocalPVE-Agent"
    install_dir.mkdir()
    monkeypatch.setattr(runtime, "FROZEN", True)
    monkeypatch.setattr(runtime, "exe_install_dir", lambda: install_dir)
    monkeypatch.setattr(sys, "executable", str(install_dir / "lpve-agent.exe"))
    assert runtime.Runtime(CFG, foreground=False).can_self_update
    assert not runtime.Runtime(CFG, foreground=True).can_self_update
    monkeypatch.setattr(sys, "executable", str(tmp_path / "Downloads" / "lpve-agent.exe"))
    assert not runtime.Runtime(CFG, foreground=False).can_self_update  # not the installed copy


def test_self_command():
    assert runtime.self_command("status")[1:] == ["-m", "lpve_agent", "status"]


def test_main_routes_internal_entry_points(monkeypatch):
    calls = []
    import lpve_agent.session_helper as helper

    monkeypatch.setattr(helper, "main", lambda argv: calls.append(argv) or 7)
    assert cli.main(["session-helper", "screenshot", "x.png"]) == 7
    assert calls == [["screenshot", "x.png"]]


def test_exe_commands_refuse_outside_the_exe(monkeypatch, capsys):
    monkeypatch.setenv("LPVE_AGENT_SHOW_EXE_COMMANDS", "1")
    assert cli.main(["install", "--server", "http://x:8000", "--token", "t"]) == 2
    assert "lpve-agent.exe" in capsys.readouterr().err


def test_hello_reports_packaging():
    from lpve_agent.agent import make_connection

    conn = make_connection(CFG, foreground=True, actions={})
    assert conn._hello_info([])["packaging"] == "source"
