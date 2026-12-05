from __future__ import annotations

import pytest

from lpve_agent import params as P
from lpve_agent.protocol import ActionError


def bad(fn, value):
    with pytest.raises(ActionError) as info:
        fn(value)
    assert info.value.code == "bad_params"


def test_kill():
    assert P.processes_kill({"pid": 1234}) == {"pid": 1234}
    assert P.processes_kill({"name": " notepad.exe "}) == {"name": "notepad.exe"}
    for value in [{}, {"pid": 1, "name": "x"}, {"pid": "12"}, {"pid": True}, {"pid": -1}, {"name": ""},
                  {"name": r"C:\x.exe"}, {"name": "a/b"}]:
        bad(P.processes_kill, value)


def test_reboot():
    assert P.power_reboot({}) == {"delay_s": 5}
    assert P.power_reboot({"delay_s": 0}) == {"delay_s": 0}
    assert P.power_reboot({"delay_s": 30.0}) == {"delay_s": 30}
    for value in [{"delay_s": -1}, {"delay_s": 3601}, {"delay_s": "5"}, {"delay_s": 1.5}]:
        bad(P.power_reboot, value)


def test_shell_run():
    win = P.make_shell_run(True)
    lin = P.make_shell_run(False)
    assert win({"command": "whoami"}) == {"shell": "powershell", "command": "whoami", "timeout_s": 300}
    assert lin({"command": "id", "shell": "sh", "timeout_s": 10}) == {"shell": "sh", "command": "id", "timeout_s": 10}
    for value in [{"command": "x", "shell": "bash"}, {"command": ""}, {"command": "x", "timeout_s": 0},
                  {"command": "x", "timeout_s": 3601}, {"command": "a\x00b"}, {"command": "x" * 9000}]:
        bad(win, value)
    bad(lin, {"command": "x", "shell": "powershell"})


def test_screenshot():
    assert P.screenshot({}) == {"format": "png", "monitor": 1}
    assert P.screenshot({"monitor": 0})["monitor"] == 0
    bad(P.screenshot, {"monitor": -1})
    bad(P.screenshot, {"format": "jpeg"})


def test_agent_update():
    sha = "A" * 64
    assert P.agent_update({"url": "/agents/package", "sha256": sha, "version": "2.0.1"})["sha256"] == "a" * 64
    for value in [{"url": "/p", "sha256": "abc", "version": "2.0.1"}, {"url": "/p", "sha256": sha, "version": "v2"},
                  {"sha256": sha, "version": "2.0.1"}]:
        bad(P.agent_update, value)
    assert P.parse_version("2") == (2, 0, 0, 0)
    assert P.parse_version("2.0.10") > P.parse_version("2.0.9")


def test_winupdate_run():
    assert P.winupdate_run({}) == {"kb_ids": []}
    guid = "12345678-90AB-CDEF-1234-567890ABCDEF"
    out = P.winupdate_run({"kb_ids": ["kb5030219", "5030219", guid]})
    assert out == {"kb_ids": ["KB5030219", guid.lower()]}
    for value in [{"kb_ids": "KB1"}, {"kb_ids": [1]}, {"kb_ids": ["KB12; rm"]}, {"kb_ids": ["x"] * 201}]:
        bad(P.winupdate_run, value)


def test_misc():
    assert P.rdp_enable({}) == {"include_current_user": True, "firewall": True}  # firewall: agent 2.6.0
    bad(P.rdp_enable, {"include_current_user": "yes"})
    assert P.startup_set({"id": "HKLM_Run||X", "enabled": False}) == {"id": "HKLM_Run||X", "enabled": False}
    bad(P.startup_set, {"id": "HKLM_Run||X"})
    assert P.anydesk_launch({}) == {"install": False}
    assert P.no_params({"anything": 1}) == {}
