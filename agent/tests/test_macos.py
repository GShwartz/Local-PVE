"""macOS support (agent 2.7.0, design §15). No Mac needed: every tool call goes through a fake runner, and the
platform switches are monkeypatched. Nothing here runs launchctl, screencapture or softwareupdate."""

from __future__ import annotations

import asyncio
import datetime as dt
import plistlib
import types
from pathlib import Path

import mss.tools
import pytest

from conftest import make_ctx, run
from lpve_agent import config, hostinfo, macos_pure as M, netscan, procs, service_macos
from lpve_agent import params as P
from lpve_agent.actions import common
from lpve_agent.actions import macos as MA
from lpve_agent.config import Config
from lpve_agent.protocol import ActionError
from lpve_agent.runtime import Runtime

CFG = Config("http://x", "a", "s")


class FakeRunner:
    """Answers by the first argv items; records every call."""

    def __init__(self, answers: dict[tuple[str, ...], tuple[int, str, str]] | None = None, default=(0, "", "")):
        self.answers = answers or {}
        self.default = default
        self.calls: list[list[str]] = []

    def __call__(self, argv, timeout=30, input_text=None):
        self.calls.append(list(argv))
        for n in range(len(argv), 0, -1):
            key = tuple(argv[:n])
            if key in self.answers:
                ans = self.answers[key]
                return ans(argv) if callable(ans) else ans
        return self.default


def png(width: int, height: int) -> bytes:
    data = bytes((x * 7 + y * 13) % 256 for y in range(height) for x in range(width * 3))
    out = mss.tools.to_png(data, (width, height), level=0)
    assert out is not None
    return out


# ── pure helpers ──

def test_macos_name_and_sw_vers():
    assert M.macos_name("14.2.1") == "macOS Sonoma 14.2.1"
    assert M.macos_name("26.0") == "macOS Tahoe 26.0"
    assert M.macos_name("10.15.7") == "macOS 10.15.7"
    assert M.macos_name("") == "macOS"
    assert M.parse_sw_vers("ProductName:\t\tmacOS\nProductVersion:\t\t14.2.1\nBuildVersion:\t\t23C71\n") == {
        "ProductName": "macOS", "ProductVersion": "14.2.1", "BuildVersion": "23C71"}


def test_hardware_from_profiler():
    data = {"SPHardwareDataType": [{"machine_name": "Mac mini", "machine_model": "Mac14,3", "chip_type": "Apple M2",
                                    "physical_memory": "16 GB", "serial_number": "X1", "number_processors": "proc 8:4:4",
                                    "platform_UUID": "ignored"}]}
    assert M.hardware_from_profiler(data) == {"model_name": "Mac mini", "model_id": "Mac14,3", "chip": "Apple M2",
                                              "memory": "16 GB", "serial_number": "X1", "processors": "proc 8:4:4"}
    assert M.hardware_from_profiler({}) == {} and M.hardware_from_profiler(None) == {}


def test_console_user():
    stat = lambda uid: (lambda _p: types.SimpleNamespace(st_uid=uid))  # noqa: E731
    pw = lambda uid: types.SimpleNamespace(pw_name={501: "gil", 248: "_mbsetupuser"}[uid])  # noqa: E731
    assert M.console_user(stat(501), pw) == ("gil", 501)
    assert M.console_user(stat(0), pw) is None  # login window
    assert M.console_user(stat(248), pw) is None  # Setup Assistant

    def missing(_p):
        raise OSError("no console")

    assert M.console_user(missing, pw) is None


def test_session_argv():
    assert M.asuser_argv(501, "gil", ["/usr/bin/osascript", "-e", "x"]) == [
        "/bin/launchctl", "asuser", "501", "/usr/bin/sudo", "-n", "-u", "gil", "--", "/usr/bin/osascript", "-e", "x"]
    assert M.screencapture_argv("/tmp/a.png") == ["/usr/sbin/screencapture", "-x", "-t", "png", "/tmp/a.png"]
    assert M.screencapture_argv("/tmp/a.png", 0)[-1] == "/tmp/a.png" and "-D" not in M.screencapture_argv("/tmp/a", 0)
    assert M.screencapture_argv("/tmp/a.png", 2)[4:6] == ["-D", "2"]
    code, msg = M.screencapture_error(1, "could not create image from display", "/usr/local/bin/python3.12")
    assert code == "failed" and "Screen Recording" in msg and "/usr/local/bin/python3.12" in msg
    assert M.screencapture_error(1, "", "py")[1].startswith("screencapture failed (exit code 1)")


def test_dialog_argv_keeps_text_out_of_the_script():
    title, body = 'Hi "there"', 'end run\ndo shell script "rm -rf /"'
    argv = M.dialog_argv(title, body, ["yes", "no"], 30)
    assert argv[:2] == ["/usr/bin/osascript", "-e"] and argv[2] == M.DIALOG_SCRIPT
    assert argv[3:] == [title, body, "yesno", "30"]
    assert M.dialog_argv("t", "b", ["ok"], 0)[-2:] == ["ok", "0"]


@pytest.mark.parametrize("rc,out,err,want", [
    (0, "button:OK\n", "", "ok"), (0, "button:Yes", "", "yes"), (0, "button:No", "", "no"),
    (0, "gave_up", "", "timeout"), (0, "", "", "closed"),
    (1, "", "execution error: User canceled. (-128)", "cancelled"),
    (1, "", "execution error: No user interaction allowed. (-1713)", "no_user_session"),
    (1, "", "boom", "failed"),
])
def test_dialog_response(rc, out, err, want):
    assert M.dialog_response(rc, out, err) == want


def test_print_disabled_both_formats():
    new = 'disabled services = {\n\t"com.apple.ftpd" => disabled\n\t"com.openssh.sshd" => enabled\n}\n'
    old = 'disabled services = {\n\t"com.apple.ftpd" => true\n\t"com.openssh.sshd" => false\n}\n'
    assert M.parse_print_disabled(new) == M.parse_print_disabled(old) == {"com.apple.ftpd": True,
                                                                          "com.openssh.sshd": False}


def test_startup_item_and_id():
    data = {"Label": "com.vendor.helper", "ProgramArguments": ["/opt/v/helper", "--flag", "a b"], "RunAtLoad": True}
    item = M.startup_item(data, "/Library/LaunchDaemons/x.plist", "LaunchDaemons", None, {})
    assert item["id"] == "LaunchDaemons:com.vendor.helper" and item["enabled"] is True
    assert item["command"] == "/opt/v/helper --flag 'a b'" and item["run_at_load"] is True
    # The override database wins over the plist's own Disabled key.
    assert M.startup_item({**data, "Disabled": True}, "p", "LaunchDaemons", None, {})["enabled"] is False
    assert M.startup_item({**data, "Disabled": True}, "p", "LaunchDaemons", None,
                          {"com.vendor.helper": False})["enabled"] is True
    user_item = M.startup_item(data, "p", "LaunchAgents_User", "gil", {"com.vendor.helper": True})
    assert user_item["id"] == "LaunchAgents_User:gil:com.vendor.helper" and user_item["enabled"] is False
    assert M.startup_item({"Program": "/x"}, "p", "LaunchAgents", None, {}) is None  # no label
    assert M.parse_startup_id("LaunchAgents_User:gil:com.vendor.helper") == ("LaunchAgents_User", "gil",
                                                                              "com.vendor.helper")
    assert M.parse_startup_id("LaunchDaemons:com.x") == ("LaunchDaemons", None, "com.x")
    for bad in ("HKLM_Run:x", "LaunchDaemons:", "LaunchDaemons:a b", "LaunchAgents_User::x", "LaunchDaemons:x;rm"):
        with pytest.raises(ValueError):
            M.parse_startup_id(bad)


@pytest.mark.parametrize("text,want", [
    ("Firewall is enabled. (State = 1)", True), ("Firewall is disabled. (State = 0)", False),
    ("Firewall is blocking all non-essential incoming connections. (State = 2)", True),
    ("Block all ENABLED!", True), ("Block all DISABLED!", False),
    ("Firewall has block all state set to enabled.", True), ("Firewall has block all state set to disabled.", False),
    ("Firewall is set to block all non-essential incoming connections", True),
    ("Stealth mode enabled", True), ("Firewall stealth mode is off", False), ("", None), ("?", None),
])
def test_parse_onoff(text, want):
    assert M.parse_onoff(text) is want


def test_firewall_state_and_set_argvs():
    fw = M.SOCKETFILTERFW
    runner = FakeRunner({
        (fw, "--getglobalstate"): (0, "Firewall is enabled. (State = 1)\n", ""),
        (fw, "--getblockall"): (0, "Firewall has block all state set to enabled.\n", ""),
        (fw, "--getstealthmode"): (0, "Firewall stealth mode is on\n", ""),
        (fw, "--getallowsigned"): (0, "Automatically allow signed built-in software ENABLED\n"
                                      "Automatically allow downloaded signed software DISABLED\n", ""),
    })
    state = M.firewall_state(runner)
    assert state["profiles"] == [{"name": "Application", "enabled": True, "inbound_default": "Block",
                                  "outbound_default": "Allow"}]
    assert (state["stealth"], state["allow_signed"], state["allow_signed_downloaded"]) == (True, True, False)
    with pytest.raises(RuntimeError):
        M.firewall_state(FakeRunner(default=(-1, "", "socketfilterfw not found")))
    assert M.firewall_set_argvs({"profile": "Application", "enabled": False, "inbound": "Allow", "stealth": True}) == [
        [fw, "--setglobalstate", "off"], [fw, "--setblockall", "off"], [fw, "--setstealthmode", "on"]]


SU_LIST = """Software Update Tool

Finding available software
Software Update found the following new or updated software:
* Label: Command Line Tools for Xcode-15.1
\tTitle: Command Line Tools for Xcode, Version: 15.1, Size: 735764KiB, Recommended: YES,
* Label: macOS Sonoma 14.2.1-23C71
\tTitle: macOS Sonoma 14.2.1, Version: 14.2.1, Size: 1048576K, Recommended: YES, Action: restart,
"""


def test_softwareupdate_parsing_and_argv():
    ups = M.parse_softwareupdate_list(SU_LIST)
    assert [u["label"] for u in ups] == ["Command Line Tools for Xcode-15.1", "macOS Sonoma 14.2.1-23C71"]
    assert ups[0] == {"label": "Command Line Tools for Xcode-15.1", "title": "Command Line Tools for Xcode",
                      "version": "15.1", "size": 735764 * 1024, "recommended": True, "restart": False}
    assert ups[1]["restart"] is True and ups[1]["size"] == 1048576 * 1024
    assert M.parse_softwareupdate_list("Software Update Tool\n\nNo new software available.\n") == []
    su = M.SOFTWAREUPDATE
    assert M.softwareupdate_install_argv([]) == [su, "--install", "--recommended"]
    assert M.softwareupdate_install_argv([], all_updates=True, restart=True) == [su, "--install", "--all", "--restart"]
    assert M.softwareupdate_install_argv(["Safari-17.1"]) == [su, "--install", "Safari-17.1"]


def test_audit_parsers():
    assert M.parse_fdesetup("FileVault is On.\n") == {"enabled": True, "status": "FileVault is On."}
    assert M.parse_fdesetup("FileVault is Off.\n")["enabled"] is False
    assert M.parse_fdesetup("Encryption in progress: Percent completed = 12.3\n")["enabled"] is True
    assert M.parse_fdesetup("")["enabled"] is None
    assert M.parse_spctl("assessments enabled\n") is True and M.parse_spctl("assessments disabled") is False
    assert M.parse_spctl("") is None
    assert M.parse_csrutil("System Integrity Protection status: enabled.\n")["enabled"] is True
    assert M.parse_csrutil("System Integrity Protection status: disabled.\n")["enabled"] is False
    assert M.parse_csrutil("System Integrity Protection status: unknown (Custom Configuration).\n")["enabled"] is None
    assert M.parse_dscl_members("GroupMembership: root gil admin2\n") == ["root", "gil", "admin2"]
    assert M.parse_dscl_members("No such key: GroupMembership") == []


def test_last_updates_and_auto_updates():
    t = lambda d: dt.datetime(2026, 11, d, 10, 0, 0)  # noqa: E731
    history = [
        {"processName": "softwareupdated", "displayName": "macOS Sonoma 14.2", "displayVersion": "14.2", "date": t(1)},
        {"processName": "softwareupdated", "displayName": "XProtectPlistConfigData", "displayVersion": "5270",
         "date": t(20), "packageIdentifiers": ["com.apple.pkg.XProtectPlistConfigData_10_15.16U4321"]},
        {"processName": "softwareupdated", "displayName": "macOS Sonoma 14.2.1", "displayVersion": "14.2.1",
         "date": t(10)},
        {"processName": "Installer", "displayName": "Some App", "date": t(25)},  # not an Apple update
        "junk",
    ]
    out = M.last_updates(history)
    assert out["last_hotfix"] == "macOS Sonoma 14.2.1" and out["installed_on"] == "2026-11-10T10:00:00Z"
    assert out["security_data"] == {"name": "XProtectPlistConfigData", "installed_on": "2026-11-20T10:00:00Z"}
    assert M.last_updates([]) is None
    au = M.auto_updates({"AutomaticCheckEnabled": True, "AutomaticallyInstallMacOSUpdates": False}, {"AutoUpdate": 1})
    assert au == {"check": True, "download": None, "install_macos_updates": False, "install_security_responses": None,
                  "install_system_data_files": None, "install_app_store_updates": True}


def test_arp_interfaces_mounts():
    text = ("? (10.0.0.1) at 0:11:22:3:44:55 on en0 ifscope [ethernet]\n"
            "? (10.0.0.7) at (incomplete) on en0 ifscope [ethernet]\n"
            "? (10.0.0.255) at ff:ff:ff:ff:ff:ff on en0 ifscope [ethernet]\n"
            "router (10.0.0.9) at a4:b1:c2:d3:e4:f5 on en0 ifscope permanent [ethernet]\n")
    assert M.parse_arp_bsd(text) == {"10.0.0.1": "00:11:22:03:44:55", "10.0.0.9": "a4:b1:c2:d3:e4:f5"}
    assert [n for n in ("en0", "en1", "awdl0", "llw0", "utun3", "bridge0", "ap1", "lo0", "anpi0")
            if not M.skip_interface(n)] == ["en0", "en1"]
    assert not M.skip_mount("/", "apfs") and not M.skip_mount("/System/Volumes/Data", "apfs")
    assert not M.skip_mount("/Volumes/USB", "msdos")
    assert M.skip_mount("/System/Volumes/VM", "apfs") and M.skip_mount("/System/Volumes/Preboot", "apfs")
    assert M.skip_mount("/dev", "devfs") and M.skip_mount("/System/Volumes/Data/home", "autofs")


def test_collect_network_skips_virtual_interfaces():
    link = -1  # psutil.AF_LINK stand-in (the fake addresses carry it)
    import socket

    addr = lambda fam, a: types.SimpleNamespace(family=fam, address=a)  # noqa: E731
    if_addrs = {"en0": [addr(link, "a4:83:e7:00:00:01"), addr(socket.AF_INET, "10.0.0.50")],
                "awdl0": [addr(link, "6a:00:00:00:00:02")], "utun2": [addr(socket.AF_INET6, "fd00::1")]}
    macs, ips = hostinfo.collect_network(if_addrs, {}, skip=M.skip_interface)
    assert ips == ["10.0.0.50"]
    assert macs in ([], ["a4:83:e7:00:00:01"])  # AF_LINK is platform-specific; awdl0 never shows up
    assert "6a:00:00:00:00:02" not in macs


# ── params, procs, netscan, common, config ──

def test_params_for_macos():
    shell = P.make_shell_run(False, True)
    assert shell({"command": "ls"})["shell"] == "zsh"
    assert shell({"command": "ls", "shell": "bash"})["shell"] == "bash"
    with pytest.raises(ActionError):
        shell({"command": "ls", "shell": "powershell"})
    with pytest.raises(ActionError):
        P.make_shell_run(False)({"command": "ls", "shell": "zsh"})  # Linux keeps bash/sh
    assert "zsh" in P.INTERPRETERS
    fw = P.firewall_set_macos
    assert fw({"profile": "Application", "enabled": True}) == {"profile": "Application", "enabled": True}
    assert fw({"profile": "All", "inbound": "Block", "stealth": True}) == {"profile": "Application",
                                                                           "inbound": "Block", "stealth": True}
    for bad in ({"profile": "Public", "enabled": True}, {"profile": "Application"},
                {"profile": "Application", "outbound": "Block"}, {"profile": "Application", "inbound": "Deny"}):
        with pytest.raises(ActionError):
            fw(bad)
    su = P.softwareupdate_install
    assert su({}) == {"labels": [], "all": False, "restart": False}
    assert su({"labels": ["macOS Sonoma 14.2.1-23C71", "macOS Sonoma 14.2.1-23C71"], "restart": True}) == {
        "labels": ["macOS Sonoma 14.2.1-23C71"], "all": False, "restart": True}
    for bad in ({"labels": "x"}, {"labels": ["--all"]}, {"labels": ["a\nb"]}, {"labels": [""]}, {"labels": [1]},
                {"labels": ["x"] * 101}):
        with pytest.raises(ActionError):
            su(bad)


def test_procs_on_macos(monkeypatch):
    monkeypatch.setattr(procs, "IS_WINDOWS", False)
    monkeypatch.setattr(procs, "IS_MACOS", True)
    assert procs.is_critical_name("WindowServer") and procs.is_critical_name("launchd")
    assert procs.is_critical_name("kernel_task") and not procs.is_critical_name("systemd")
    argv, _ = procs.script_invocation("python", "/tmp/s.py", ["a"])
    import sys

    assert argv == [sys.executable, "/tmp/s.py", "a"]  # the agent's own Python, not the CLT stub
    assert procs.script_extension("zsh") == ".zsh"


def test_netscan_ping_argv():
    assert netscan.ping_argv("10.0.0.1", 500, windows=False, macos=True) == ["/sbin/ping", "-n", "-c", "1", "-W",
                                                                            "500", "10.0.0.1"]
    assert netscan.ping_argv("10.0.0.1", 500, windows=False, macos=False) == ["ping", "-c", "1", "-W", "1", "10.0.0.1"]
    assert netscan.ping_argv("10.0.0.1", 500, windows=True, macos=False)[:3] == ["ping", "-n", "1"]


def test_neighbor_table_on_macos(monkeypatch):
    monkeypatch.setattr(netscan, "IS_MACOS", True)
    seen = []

    def fake_run(cmd, **kw):
        seen.append(cmd)
        return types.SimpleNamespace(stdout="? (10.0.0.1) at 0:11:22:3:44:55 on en0 ifscope [ethernet]\n")

    monkeypatch.setattr(netscan.subprocess, "run", fake_run)
    assert netscan.neighbor_table() == {"10.0.0.1": "00:11:22:03:44:55"}
    assert seen == [[M.ARP, "-an"]]


def test_reboot_and_paths_on_macos(monkeypatch):
    monkeypatch.setattr(common, "IS_WINDOWS", False)
    monkeypatch.setattr(common, "IS_MACOS", True)
    assert common.reboot_argv(0) == ["/sbin/shutdown", "-r", "now"]
    monkeypatch.setattr(config, "IS_WINDOWS", False)
    monkeypatch.setattr(config, "IS_MACOS", True)
    assert config.data_dir().as_posix() == "/Library/Application Support/LocalPVE-Agent"
    assert config.default_log_path().as_posix() == "/Library/Logs/LocalPVE-Agent/agent.log"
    assert config.user_log_path().as_posix().endswith("Library/Logs/LocalPVE-Agent/agent.log")


# ── the action table ──

def test_action_tables():
    from lpve_agent.actions import build_actions

    rt = Runtime(CFG, foreground=True)
    mac = set(build_actions(rt, windows=False, macos=True))
    assert mac == {"ping", "sysinfo", "processes.list", "processes.kill", "power.reboot", "shell.run", "fs.list",
                   "fs.read", "fs.write", "script.run", "net.scan", "screenshot", "message.show", "startup.list",
                   "startup.set", "firewall.get", "firewall.set", "security.audit", "softwareupdate.list",
                   "softwareupdate.install"}
    linux = set(build_actions(rt, windows=False, macos=False))
    assert not linux & {"message.show", "startup.list", "firewall.get", "security.audit", "softwareupdate.list"}
    win = set(build_actions(rt, windows=True, macos=True))  # windows wins
    assert "softwareupdate.list" not in win and "registry.get" in win
    table = build_actions(rt, windows=False, macos=True)
    assert table["shell.run"].validate({"command": "ls"})["shell"] == "zsh"
    assert table["softwareupdate.install"].timeout_for({}) == MA.SOFTWAREUPDATE_INSTALL_TIMEOUT_S + 300


# ── actions with fakes ──

def test_sysinfo_extra():
    runner = FakeRunner({
        ("/usr/bin/sw_vers",): (0, "ProductName: macOS\nProductVersion: 15.1\nBuildVersion: 24B83\n", ""),
        (M.SYSTEM_PROFILER,): (0, '{"SPHardwareDataType": [{"machine_name": "MacBook Air", "chip_type": "Apple M3"}]}',
                               ""),
        (M.SYSCTL, "-n", "hw.model"): (0, "Mac15,12\n", ""),
        (M.SYSCTL, "-n", "kern.hv_vmm_present"): (0, "1\n", ""),
    })
    extra = MA.sysinfo_extra(runner)
    assert extra["macos"] == {"product": "macOS", "version": "15.1", "build": "24B83", "name": "macOS Sequoia 15.1"}
    assert extra["hardware"] == {"model_name": "MacBook Air", "chip": "Apple M3"}
    assert extra["model"] == "Mac15,12" and extra["virtual_machine"] is True
    assert MA.sysinfo_extra(FakeRunner(default=(-1, "", "missing"))) == {}


def _writes_png(data: bytes):
    def answer(argv):
        Path(argv[-1]).write_bytes(data)
        return 0, "", ""

    return answer


def test_screenshot_foreground_and_warning():
    shot = png(40, 20)
    runner = FakeRunner({(M.SCREENCAPTURE,): _writes_png(shot)})
    res = MA.screenshot_sync(Runtime(CFG, foreground=True), 1, runner, preflight=lambda: True)
    assert res["mime"] == "image/png" and (res["width"], res["height"]) == (40, 20) and "warning" not in res
    assert runner.calls[0][:4] == [M.SCREENCAPTURE, "-x", "-t", "png"]
    res = MA.screenshot_sync(Runtime(CFG, foreground=True), 1, runner, preflight=lambda: False)
    assert "Screen Recording" in res["warning"]


def test_screenshot_service_paths(monkeypatch):
    rt = Runtime(CFG, foreground=False)
    monkeypatch.setattr(M, "console_user", lambda *a, **k: None)
    with pytest.raises(ActionError) as err:
        MA.screenshot_sync(rt, 1, FakeRunner(), preflight=lambda: None)
    assert err.value.code == "no_user_session"

    monkeypatch.setattr(M, "console_user", lambda *a, **k: ("gil", 501))
    chowned = []
    monkeypatch.setattr(MA.os, "chown", lambda p, uid, gid: chowned.append(uid), raising=False)
    runner = FakeRunner({(M.LAUNCHCTL, "asuser"): _writes_png(png(8, 8))})
    res = MA.screenshot_sync(rt, 2, runner, preflight=lambda: None)
    assert res["width"] == 8 and chowned == [501]
    assert runner.calls[0][:8] == [M.LAUNCHCTL, "asuser", "501", M.SUDO, "-n", "-u", "gil", "--"]
    assert runner.calls[0][8:13] == [M.SCREENCAPTURE, "-x", "-t", "png", "-D"]

    denied = FakeRunner({(M.LAUNCHCTL, "asuser"): (1, "", "could not create image from display\n")})
    with pytest.raises(ActionError) as err:
        MA.screenshot_sync(rt, 1, denied, preflight=lambda: None)
    assert err.value.code == "failed" and "Screen Recording" in str(err.value)


def test_fit_png_scales_with_sips(tmp_path):
    big = tmp_path / "shot.png"
    big.write_bytes(png(2000, 4))
    small = png(10, 2)

    def sips(argv):
        assert argv[:3] == [M.SIPS, "--resampleWidth", "1920"]
        Path(argv[-1]).write_bytes(small)
        return 0, "", ""

    runner = FakeRunner({(M.SIPS,): sips})
    assert MA.fit_png(big, tmp_path, runner, max_bytes=len(small) + 10) == small
    with pytest.raises(ActionError):
        MA.fit_png(big, tmp_path, FakeRunner({(M.SIPS,): (1, "", "sips: error")}), max_bytes=10)


def test_message_show(monkeypatch):
    calls = []

    def fake(ctx, argv, timeout_s):
        calls.append((argv, timeout_s))
        return 0, "button:Yes\n", ""

    monkeypatch.setattr(MA, "_run_cancellable", fake)
    params = {"title": "Hi", "body": "Restart now?", "buttons": ["yes", "no"], "timeout_s": 60}

    async def show(rt):
        ctx, _ = make_ctx()
        return await MA.make_message_show(rt)(ctx, params)

    res = run(show(Runtime(CFG, foreground=True)))
    assert res["response"] == "yes" and calls[0][0][0] == M.OSASCRIPT and calls[0][1] == 90
    monkeypatch.setattr(M, "console_user", lambda *a, **k: ("gil", 501))
    run(show(Runtime(CFG, foreground=False)))
    assert calls[1][0][:3] == [M.LAUNCHCTL, "asuser", "501"]
    monkeypatch.setattr(M, "console_user", lambda *a, **k: None)
    assert run(show(Runtime(CFG, foreground=False)))["response"] == "no_user_session"
    monkeypatch.setattr(MA, "_run_cancellable", lambda ctx, argv, t: (1, "", "syntax error"))
    with pytest.raises(ActionError):
        run(show(Runtime(CFG, foreground=True)))


def test_run_cancellable_kills_on_cancel():
    import sys

    async def main():
        ctx, _ = make_ctx()
        loop = asyncio.get_running_loop()
        loop.call_later(0.5, ctx.trigger_cancel)
        await asyncio.to_thread(MA._run_cancellable, ctx, [sys.executable, "-c", "import time; time.sleep(30)"], 20)

    with pytest.raises(ActionError) as err:
        run(main())
    assert err.value.code == "cancelled"


def _plist(folder: Path, name: str, data: dict) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{name}.plist").write_bytes(plistlib.dumps(data, fmt=plistlib.FMT_BINARY))


def test_startup_list_and_set(tmp_path):
    daemons, agents, home = tmp_path / "LaunchDaemons", tmp_path / "LaunchAgents", tmp_path / "Users" / "gil"
    _plist(daemons, "com.vendor.d", {"Label": "com.vendor.d", "ProgramArguments": ["/opt/d"], "RunAtLoad": True})
    _plist(agents, "com.vendor.a", {"Label": "com.vendor.a", "Program": "/opt/a", "Disabled": True})
    _plist(home / "Library" / "LaunchAgents", "com.me.u", {"Label": "com.me.u", "ProgramArguments": ["/u"]})
    (daemons / "broken.plist").write_text("not a plist")
    state = {"system": 'disabled services = {\n\t"com.vendor.d" => disabled\n}\n'}

    def print_disabled(argv):
        return 0, state.get(argv[2], ""), ""

    def toggle(argv):
        domain, _, label = argv[2].rpartition("/")
        line = f'\t"{label}" => {"enabled" if argv[1] == "enable" else "disabled"}\n'
        state[domain] = state.get(domain, "") + line
        return 0, "", ""

    runner = FakeRunner({(M.LAUNCHCTL, "print-disabled"): print_disabled, (M.LAUNCHCTL, "enable"): toggle,
                         (M.LAUNCHCTL, "disable"): toggle})
    roots = {"LaunchDaemons": daemons, "LaunchAgents": agents}
    console = lambda: ("gil", 501)  # noqa: E731
    lister = lambda: MA.startup_list_sync(runner, users=lambda: [("gil", 501, home)], console=console,  # noqa: E731
                                          roots=roots)
    items = {i["id"]: i for i in lister()["items"]}
    assert set(items) == {"LaunchDaemons:com.vendor.d", "LaunchAgents:com.vendor.a", "LaunchAgents_User:gil:com.me.u"}
    assert items["LaunchDaemons:com.vendor.d"]["enabled"] is False  # override
    assert items["LaunchAgents:com.vendor.a"]["enabled"] is False and items["LaunchAgents:com.vendor.a"]["user"] == "gil"
    assert items["LaunchAgents_User:gil:com.me.u"]["enabled"] is True

    item = MA.startup_set_sync("LaunchDaemons:com.vendor.d", True, runner, lister=lister, console=console)
    assert item["enabled"] is True and [M.LAUNCHCTL, "enable", "system/com.vendor.d"] in runner.calls
    item = MA.startup_set_sync("LaunchAgents_User:gil:com.me.u", False, runner, lister=lister, console=console,
                               uid_of=lambda u: 501)
    assert item["enabled"] is False and [M.LAUNCHCTL, "disable", "gui/501/com.me.u"] in runner.calls
    with pytest.raises(ActionError) as err:
        MA.startup_set_sync("LaunchAgents:com.vendor.a", True, runner, lister=lister, console=lambda: None)
    assert err.value.code == "no_user_session"
    for bad in ("LaunchDaemons:com.not.there", "HKLM_Run:x"):
        with pytest.raises(ActionError) as err:
            MA.startup_set_sync(bad, True, runner, lister=lister, console=console)
        assert err.value.code == "bad_params"


def test_firewall_set_runs_then_reads():
    fw = M.SOCKETFILTERFW
    runner = FakeRunner({(fw, "--getglobalstate"): (0, "Firewall is disabled. (State = 0)", "")})
    out = MA.firewall_set_sync({"profile": "Application", "enabled": False}, runner)
    assert runner.calls[0] == [fw, "--setglobalstate", "off"] and out["profiles"][0]["enabled"] is False
    with pytest.raises(ActionError):
        MA.firewall_set_sync({"profile": "Application", "stealth": True},
                             FakeRunner({(fw, "--setstealthmode"): (1, "", "Must be root")}))


def test_security_audit(tmp_path, monkeypatch):
    hist = tmp_path / "InstallHistory.plist"
    hist.write_bytes(plistlib.dumps([{"processName": "softwareupdated", "displayName": "macOS Sequoia 15.1",
                                      "displayVersion": "15.1", "date": dt.datetime(2026, 11, 2, 9, 0, 0)}]))
    xp = tmp_path / "XProtect.plist"
    xp.write_bytes(plistlib.dumps({"CFBundleShortVersionString": "5280"}))
    monkeypatch.setattr(M, "INSTALL_HISTORY", hist)
    monkeypatch.setattr(M, "XPROTECT_PLISTS", (tmp_path / "missing.plist", xp))
    monkeypatch.setattr(M, "SOFTWARE_UPDATE_PREFS", tmp_path / "none.plist")
    monkeypatch.setattr(M, "COMMERCE_PREFS", tmp_path / "none2.plist")
    fw = M.SOCKETFILTERFW
    runner = FakeRunner({
        ("/usr/bin/sw_vers",): (0, "ProductVersion: 15.1\nBuildVersion: 24B83\n", ""),
        (fw, "--getglobalstate"): (0, "Firewall is enabled. (State = 1)", ""),
        (M.FDESETUP, "status"): (0, "FileVault is On.\n", ""),
        (M.SPCTL, "--status"): (0, "assessments enabled\n", ""),
        (M.CSRUTIL, "status"): (0, "System Integrity Protection status: enabled.\n", ""),
        (M.DSCL,): (0, "GroupMembership: root gil\n", ""),
        (M.LAUNCHCTL, "print-disabled", "system"): (0, '"com.openssh.sshd" => enabled\n', ""),
    })
    a = MA.security_audit_sync(runner, ports=lambda: [{"port": 22, "address": "0.0.0.0", "process": "launchd"}])
    assert a["platform"] == "macos"
    assert a["os"]["name"] == "macOS Sequoia 15.1" and a["os"]["build"] == "24B83"
    assert a["patch"]["last_hotfix"] == "macOS Sequoia 15.1"
    assert a["firewall"] == [{"name": "Application firewall", "enabled": True}]
    assert a["filevault"]["enabled"] is True and a["gatekeeper"] is True and a["sip"]["enabled"] is True
    assert a["local_admins"] == ["root", "gil"] and a["xprotect"] == {"version": "5280"}
    assert a["remote_login"] is True and a["screen_sharing"] is False
    assert a["auto_updates"]["check"] is None and a["listening_ports"][0]["port"] == 22
    # Every tool missing: still a report, with nulls.
    empty = MA.security_audit_sync(FakeRunner(default=(-1, "", "missing")), ports=lambda: 1 / 0)
    assert empty["firewall"] is None and empty["filevault"] is None and empty["listening_ports"] is None


def test_softwareupdate_actions(monkeypatch):
    res = MA.softwareupdate_list_sync(FakeRunner({(M.SOFTWAREUPDATE, "--list"): (0, SU_LIST, "")}))
    assert res["count"] == 2 and res["restart_required"] is True
    empty = MA.softwareupdate_list_sync(FakeRunner({(M.SOFTWAREUPDATE, "--list"): (0, "", "No new software available.")}))
    assert empty["updates"] == []
    with pytest.raises(ActionError):
        MA.softwareupdate_list_sync(FakeRunner({(M.SOFTWAREUPDATE, "--list"): (1, "", "network down")}))

    seen = {}

    async def fake_stream(ctx, argv, encoding, timeout):
        seen.update(argv=argv, timeout=timeout)
        return {"exit_code": 0, "timed_out": False, "duration_s": 1.0}

    monkeypatch.setattr(MA.procs, "run_streaming", fake_stream)

    async def main():
        ctx, _ = make_ctx()
        return await MA.softwareupdate_install(ctx, {"labels": ["Safari-17.1"], "all": False, "restart": False})

    out = run(main())
    assert seen["argv"] == [M.SOFTWAREUPDATE, "--install", "Safari-17.1"] and out["labels"] == ["Safari-17.1"]


# ── the LaunchDaemon ──

def test_launchd_plist():
    data = plistlib.loads(service_macos.render_plist("/usr/local/lpve-agent/venv/bin/python"))
    assert data["Label"] == "com.localpve.agent"
    assert data["ProgramArguments"] == ["/usr/local/lpve-agent/venv/bin/python", "-m", "lpve_agent", "run"]
    assert data["RunAtLoad"] is True and data["KeepAlive"] is True
    with pytest.raises(ValueError):
        service_macos.render_plist("/x\n/y")
    assert service_macos.parse_print_state("system/com.localpve.agent = {\n\tactive count = 1\n\tstate = running\n") \
        == "running"
    assert service_macos.parse_print_state("") is None


def test_installer_script_is_lf_and_has_the_flags():
    script = Path(__file__).resolve().parent.parent / "install" / "install-macos.sh"
    raw = script.read_bytes()
    assert b"\r\n" not in raw and raw.startswith(b"#!/bin/bash")
    text = raw.decode("utf-8")
    for needle in ("--server", "--token", "--uninstall", "/Library/LaunchDaemons", "com.localpve.agent",
                   "/usr/local/lpve-agent", '"os": "macos"'):
        assert needle in text, needle
