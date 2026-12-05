"""Windows actions driven through fakes: no registry, firewall, group, update or AnyDesk changes happen."""

from __future__ import annotations

import struct
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import make_ctx, run

from lpve_agent.actions import windows as W
from lpve_agent.protocol import ActionError

SID = "S-1-5-21-1-2-3-1001"


class FakeRegistry:
    def __init__(self, data: dict[tuple[str, str], dict[str, object]] | None = None) -> None:
        self.data = {k: dict(v) for k, v in (data or {}).items()}
        self.writes: list[tuple] = []

    def key_exists(self, root, path):
        return (root, path) in self.data or any(k[0] == root and k[1].startswith(path + "\\") for k in self.data)

    def values(self, root, path):
        return list(self.data.get((root, path), {}).items())

    def get(self, root, path, name):
        return self.data.get((root, path), {}).get(name)

    def set_dword(self, root, path, name, value):
        self.writes.append(("dword", root, path, name, value))
        self.data.setdefault((root, path), {})[name] = value

    def set_binary(self, root, path, name, value):
        self.writes.append(("binary", root, path, name, value))
        self.data.setdefault((root, path), {})[name] = value


@pytest.fixture(autouse=True)
def no_com_apartment(monkeypatch):
    import contextlib

    monkeypatch.setattr(W, "com_apartment", contextlib.nullcontext)


# --- startup ---------------------------------------------------------------------------------------------


def test_approved_bytes():
    assert W.approved_enabled(None) and W.approved_enabled(b"")
    assert W.approved_enabled(b"\x02" + b"\x00" * 11)
    assert W.approved_enabled(b"\x06" + b"\x00" * 11)
    assert not W.approved_enabled(b"\x03" + b"\x00" * 11)
    assert not W.approved_enabled(b"\x07" + b"\x00" * 11)
    assert W.approved_value(True) == b"\x02" + b"\x00" * 11
    off = W.approved_value(False, now=0)
    assert off[:4] == b"\x03\x00\x00\x00" and struct.unpack("<Q", off[4:])[0] == 116444736000000000


def test_item_ids():
    assert W.make_item_id("HKLM_Run", None, "A|B") == "HKLM_Run||A|B"
    assert W.parse_item_id("HKLM_Run||A|B") == ("HKLM_Run", None, "A|B")
    assert W.parse_item_id(f"HKCU_Run|{SID}|X") == ("HKCU_Run", SID, "X")
    for bad in ["nope||x", "HKLM_Run||", "HKCU_Run||x", "garbage"]:
        with pytest.raises(ActionError):
            W.parse_item_id(bad)


def test_expand_profile_path():
    assert W.expand_profile_path(r"%USERPROFILE%\Start", r"C:\Users\gil") == r"C:\Users\gil\Start"
    assert W.expand_profile_path(r"%APPDATA%\x", r"C:\Users\gil") == r"C:\Users\gil\AppData\Roaming\x"
    assert W.expand_profile_path(r"%WEIRD%\x", r"C:\Users\gil") is None
    assert W.expand_profile_path("", "x") is None


def startup_registry() -> FakeRegistry:
    return FakeRegistry(
        {
            ("HKLM", W.RUN): {"SecurityHealth": r"C:\Windows\System32\SecurityHealthSystray.exe"},
            ("HKLM", W.RUN32): {"Old32": r"C:\old.exe"},
            ("HKLM", W.APPROVED + r"\Run32"): {"Old32": b"\x03" + b"\x00" * 11},
            ("HKU", f"{SID}\\{W.RUN}"): {"OneDrive": r'"C:\OneDrive.exe" /background', "": "ignored-default"},
            ("HKU", f"{SID}\\{W.APPROVED}\\Run"): {"OneDrive": b"\x02" + b"\x00" * 11},
            ("HKU", f"{SID}\\{W.USER_SHELL_FOLDERS}"): {"Startup": r"%USERPROFILE%\Startup"},
            ("HKLM", f"{W.PROFILE_LIST}\\{SID}"): {"ProfileImagePath": r"C:\Users\gil"},
        }
    )


def test_list_and_set_startup(tmp_path, monkeypatch):
    monkeypatch.setattr(W, "shortcut_command", lambda p: f"target-of:{p.name}")
    reg = startup_registry()
    user_dir = tmp_path / "user"
    common_dir = tmp_path / "common"
    user_dir.mkdir()
    common_dir.mkdir()
    (user_dir / "Notes.lnk").write_text("x")
    (user_dir / "desktop.ini").write_text("x")
    (common_dir / "Tool.lnk").write_text("x")
    user = W.UserContext("PC\\gil", SID, user_dir)

    items = {i["id"]: i for i in W.list_startup(reg, user, common_dir)}
    assert set(items) == {
        "HKLM_Run||SecurityHealth",
        "HKLM_Run32||Old32",
        f"HKCU_Run|{SID}|OneDrive",
        f"Startup_User|{SID}|Notes.lnk",
        "Startup_Common||Tool.lnk",
    }
    assert items["HKLM_Run32||Old32"]["enabled"] is False
    assert items[f"HKCU_Run|{SID}|OneDrive"]["user"] == "PC\\gil"
    assert items[f"Startup_User|{SID}|Notes.lnk"]["name"] == "Notes"
    assert items["Startup_Common||Tool.lnk"]["command"] == "target-of:Tool.lnk"

    updated = W.set_startup(reg, f"HKCU_Run|{SID}|OneDrive", False, user, common_dir)
    assert updated["enabled"] is False
    kind, root, path, name, value = reg.writes[-1]
    assert (kind, root, path, name) == ("binary", "HKU", f"{SID}\\{W.APPROVED}\\Run", "OneDrive")
    assert value[0] == 3

    updated = W.set_startup(reg, "Startup_Common||Tool.lnk", False, user, common_dir)
    assert reg.writes[-1][2] == W.APPROVED + r"\StartupFolder" and updated["enabled"] is False
    assert W.set_startup(reg, "HKLM_Run32||Old32", True, user, common_dir)["enabled"] is True

    with pytest.raises(ActionError) as info:
        W.set_startup(reg, "HKLM_Run||Missing", True, user, common_dir)
    assert info.value.code == "bad_params"
    with pytest.raises(ActionError):
        W.set_startup(reg, "HKCU_Run|S-1-5-21-9|OneDrive", True, user, common_dir)
    with pytest.raises(ActionError):
        W.set_startup(reg, f"HKCU_Run|{SID}|OneDrive", True, None, common_dir)


def test_resolve_user():
    reg = startup_registry()
    ctx = W.resolve_user(reg, "PC\\gil", sid_lookup=lambda u: SID)
    assert ctx is not None and ctx.startup_dir == Path(r"C:\Users\gil\Startup")
    assert W.resolve_user(reg, None) is None
    assert W.resolve_user(reg, "PC\\x", sid_lookup=lambda u: "S-1-5-21-404") is None  # hive not loaded


# --- RDP -------------------------------------------------------------------------------------------------


def test_same_account_and_allowed():
    assert W.same_account("PC\\Gil", "pc\\gil")
    assert W.same_account("gil", "PC\\gil", "PC")
    assert W.same_account(".\\gil", "PC\\gil", "pc")
    assert not W.same_account("DOM\\gil", "PC\\gil", "PC")
    assert W.user_allowed("PC\\gil", ["PC\\bob"], ["PC\\gil"], "PC") is True
    assert W.user_allowed("PC\\gil", ["PC\\bob"], ["PC\\Administrator"], "PC") is False
    assert W.user_allowed(None, [], []) is None


class FakeFirewall:
    def __init__(self, enabled: bool) -> None:
        self.enabled = enabled
        self.calls: list[tuple] = []

    def IsRuleGroupCurrentlyEnabled(self, group):  # noqa: N802
        assert group == W.RDP_FW_GROUP
        return self.enabled

    def EnableRuleGroup(self, profiles, group, enable):  # noqa: N802
        self.calls.append((profiles, group, enable))
        self.enabled = enable


def rdp_env(monkeypatch, *, deny=1, members=None, user="PC\\gil"):
    reg = FakeRegistry(
        {
            ("HKLM", W.TS_KEY): {"fDenyTSConnections": deny},
            ("HKLM", W.RDP_TCP_KEY): {"UserAuthentication": 1, "PortNumber": 3389},
        }
    )
    fw = FakeFirewall(enabled=not deny)
    groups = {"Remotedesktopbenutzer": list(members or []), "Administratoren": ["PC\\Administrator"]}
    added = []
    monkeypatch.setattr(W, "registry", reg)
    monkeypatch.setattr(W, "com_dispatch", lambda progid: fw)
    monkeypatch.setattr(
        W, "group_name", lambda sid: {W.RDP_USERS_SID: "Remotedesktopbenutzer", W.ADMINS_SID: "Administratoren"}[sid]
    )
    monkeypatch.setattr(W, "group_members", lambda g: list(groups[g]))

    def add(group, u):
        added.append((group, u))
        groups[group].append(u)

    monkeypatch.setattr(W, "group_add", add)
    monkeypatch.setattr(W, "console_user", lambda: user)
    monkeypatch.setattr(W.socket, "gethostname", lambda: "PC")
    # agent 2.6.0 status fields: keep them off the real machine
    monkeypatch.setattr(W, "rdp_sessions", lambda: [])
    monkeypatch.setattr(W, "port_listening", lambda port: False)
    return reg, fw, added


def test_rdp_status(monkeypatch):
    rdp_env(monkeypatch, deny=1)
    status = W.rdp_status_sync()
    assert status == {
        "enabled": False,
        "nla": True,
        "port": 3389,
        "firewall_enabled": False,
        "rdp_users": [],
        "current_user": "PC\\gil",
        "current_user_allowed": False,
        # agent 2.6.0 (the fake registry has no CurrentVersion values; the full schema is in test_rdp.py)
        "edition": None,
        "installation_type": None,
        "build": None,
        "can_host": True,
        "listening": False,
        "sessions": [],
    }


def test_rdp_enable_adds_user_by_localised_group(monkeypatch):
    reg, fw, added = rdp_env(monkeypatch, deny=1)
    status = W.rdp_set_sync(True, True)
    assert ("dword", "HKLM", W.TS_KEY, "fDenyTSConnections", 0) in reg.writes
    assert fw.calls == [(W.NET_FW_PROFILE2_ALL, W.RDP_FW_GROUP, True)]
    assert added == [("Remotedesktopbenutzer", "PC\\gil")]
    assert status["enabled"] and status["firewall_enabled"] and status["current_user_allowed"]


def test_rdp_enable_skips_existing_member_and_disable(monkeypatch):
    reg, fw, added = rdp_env(monkeypatch, deny=1, members=["PC\\gil"])
    W.rdp_set_sync(True, True)
    assert added == []
    status = W.rdp_set_sync(False, False)
    assert reg.writes[-1] == ("dword", "HKLM", W.TS_KEY, "fDenyTSConnections", 1)
    assert fw.calls[-1] == (W.NET_FW_PROFILE2_ALL, W.RDP_FW_GROUP, False)
    assert status["enabled"] is False


# --- Windows Update ----------------------------------------------------------------------------------------


class Coll:
    def __init__(self, items=None):
        self.items = list(items or [])

    @property
    def Count(self):  # noqa: N802
        return len(self.items)

    def Item(self, i):  # noqa: N802
        return self.items[i]

    def Add(self, item):  # noqa: N802
        self.items.append(item)


def fake_update(uid, title, kb, downloaded=False, reboot=1):
    return SimpleNamespace(
        Identity=SimpleNamespace(UpdateID=uid),
        Title=title,
        KBArticleIDs=Coll([kb]),
        MsrcSeverity="Important",
        MaxDownloadSize=1024,
        IsDownloaded=downloaded,
        InstallationBehavior=SimpleNamespace(RebootBehavior=reboot),
        EulaAccepted=False,
        AcceptEula=lambda: None,
    )


class FakeWU:
    def __init__(self, updates, fail_kb=None):
        self.updates = updates
        self.fail_kb = fail_kb
        self.installed: list[str] = []
        self.criteria = None

    def dispatch(self, progid):
        if progid == "Microsoft.Update.Session":
            return self
        if progid == "Microsoft.Update.UpdateColl":
            return Coll()
        if progid == "Microsoft.Update.SystemInfo":
            return SimpleNamespace(RebootRequired=True)
        if progid == "Microsoft.Update.AutoUpdate":
            return SimpleNamespace(Results=SimpleNamespace(LastInstallationSuccessDate=None))
        raise AssertionError(progid)

    def CreateUpdateSearcher(self):  # noqa: N802
        outer = self

        class Searcher:
            def Search(self, criteria):  # noqa: N802
                outer.criteria = criteria
                return SimpleNamespace(Updates=Coll(outer.updates))

        return Searcher()

    def CreateUpdateDownloader(self):  # noqa: N802
        return SimpleNamespace(Updates=None, Download=lambda: SimpleNamespace(ResultCode=2))

    def CreateUpdateInstaller(self):  # noqa: N802
        outer = self
        inst = SimpleNamespace(Updates=None)

        def install():
            kb = inst.Updates.Item(0).KBArticleIDs.Item(0)
            if kb == outer.fail_kb:
                return SimpleNamespace(ResultCode=4, RebootRequired=False)
            outer.installed.append(kb)
            return SimpleNamespace(ResultCode=2, RebootRequired=True)

        inst.Install = install
        return inst


def test_winupdate_status(monkeypatch):
    wu = FakeWU([fake_update("u1", "Cumulative", "5030219", downloaded=True), fake_update("u2", "Defender", "2267602", reboot=0)])
    monkeypatch.setattr(W, "com_dispatch", wu.dispatch)
    out = W.winupdate_status_sync()
    assert wu.criteria == "IsInstalled=0 and Type='Software' and IsHidden=0"
    assert out["reboot_pending"] is True and out["last_install"] is None and out["last_search"].endswith("Z")
    assert out["pending"][0] == {
        "id": "u1", "title": "Cumulative", "kb": "KB5030219", "severity": "Important", "size": 1024,
        "is_downloaded": True, "reboot_required": True,
    }
    assert out["pending"][1]["reboot_required"] is False


def test_select_updates():
    ups = [{"id": "u1", "kb": "KB1111"}, {"id": "u2", "kb": "KB2222"}, {"id": "u3", "kb": None}]
    assert W.select_updates(ups, []) == ([0, 1, 2], [])
    assert W.select_updates(ups, ["KB2222", "u3", "KB9999"]) == ([1, 2], ["KB9999"])


def test_winupdate_run_progress_and_failures(monkeypatch):
    wu = FakeWU([fake_update("u1", "A", "1111"), fake_update("u2", "B", "2222"), fake_update("u3", "C", "3333")], fail_kb="2222")
    monkeypatch.setattr(W, "com_dispatch", wu.dispatch)

    async def main():
        ctx, rec = make_ctx()
        res = W.winupdate_run_sync(ctx, ["KB1111", "KB2222", "KB4444"])
        await ctx.batcher.flush()
        return res, "".join(f["data"] for f in rec.frames if f["stream"] == "progress")

    res, progress = run(main())
    assert wu.installed == ["1111"]
    assert res["installed"] == [{"id": "u1", "title": "A", "kb": "KB1111"}]
    assert res["failed"][0]["kb"] == "KB2222" and res["reboot_required"] is True
    assert "Not found or already installed: KB4444" in progress
    assert "[1/2] KB1111 A: downloading" in progress and "[2/2] KB2222 B: failed" in progress


def test_winupdate_run_cancel(monkeypatch):
    wu = FakeWU([fake_update("u1", "A", "1111")])
    monkeypatch.setattr(W, "com_dispatch", wu.dispatch)

    async def main():
        ctx, _ = make_ctx()
        ctx.trigger_cancel()
        W.winupdate_run_sync(ctx, [])

    with pytest.raises(ActionError) as info:
        run(main())
    assert info.value.code == "cancelled" and wu.installed == []


# --- AnyDesk / screenshot ---------------------------------------------------------------------------------


def test_anydesk_not_installed(monkeypatch):
    monkeypatch.setattr(W, "find_anydesk", lambda c=None: None)
    with pytest.raises(ActionError) as info:
        W.anydesk_launch_sync(False, foreground=False)
    assert info.value.code == "not_installed"


def test_anydesk_launch_in_session(monkeypatch, tmp_path):
    exe = tmp_path / "AnyDesk.exe"
    exe.write_text("x")
    calls = []
    monkeypatch.setattr(W, "find_anydesk", lambda c=None: exe)
    monkeypatch.setattr(W.win_session, "run_in_session", lambda argv, wait, **kw: calls.append((argv, wait)))
    assert W.anydesk_launch_sync(False, foreground=False) == {"launched": True}
    assert calls == [([str(exe)], False)]


def test_anydesk_install_path(monkeypatch, tmp_path):
    exe = tmp_path / "AnyDesk.exe"
    state = {"installed": False}
    steps = []
    monkeypatch.setattr(W, "find_anydesk", lambda c=None: exe if state["installed"] else None)
    monkeypatch.setattr(W.win_session, "active_session_id", lambda: 2)
    monkeypatch.setattr(W, "download_anydesk", lambda dest: steps.append("download") or dest)

    def install(path):
        steps.append("install")
        state["installed"] = True

    monkeypatch.setattr(W, "install_anydesk", install)
    monkeypatch.setattr(W, "launch_anydesk", lambda path, fg: steps.append(("launch", path)))
    assert W.anydesk_launch_sync(True, foreground=False) == {"launched": True}
    assert steps == ["download", "install", ("launch", exe)]


def test_anydesk_install_needs_session(monkeypatch):
    monkeypatch.setattr(W, "find_anydesk", lambda c=None: None)
    monkeypatch.setattr(W.win_session, "active_session_id", lambda: None)
    with pytest.raises(ActionError) as info:
        W.anydesk_launch_sync(True, foreground=False)
    assert info.value.code == "no_user_session"


def test_signer_check():
    assert W.signer_ok("Valid", "CN=AnyDesk Software GmbH, O=AnyDesk Software GmbH, C=DE")
    assert W.signer_ok("Valid", 'CN="philandro Software GmbH", O=x')
    assert not W.signer_ok("HashMismatch", "CN=AnyDesk Software GmbH")
    assert not W.signer_ok("Valid", "CN=Evil Corp")


def test_screenshot_via_session(monkeypatch, tmp_path):
    from lpve_agent.screenshot import png_size

    import mss.tools

    png = mss.tools.to_png(b"\x00\x00\xff" * 6, (3, 2))
    monkeypatch.setattr(W.win_session, "temp_dir_for_session_files", lambda: str(tmp_path))
    monkeypatch.setattr(W.win_session, "active_session_id", lambda: 1)
    monkeypatch.setattr(W.win_session, "run_as_system_in_session", lambda *a, **k: pytest.fail("no fallback"))
    seen = {}

    def fake_run(argv, wait, timeout_s, cwd, session_id):
        seen.update(argv=argv, session_id=session_id)
        Path(argv[4]).write_bytes(png)
        return 0

    monkeypatch.setattr(W.win_session, "run_in_session", fake_run)
    data = W.screenshot_via_session()
    assert png_size(data) == (3, 2)
    assert seen["argv"][1:4] == ["-m", "lpve_agent.session_helper", "screenshot"]
    assert "--input-desktop" not in seen["argv"] and seen["session_id"] == 1
    assert list(tmp_path.iterdir()) == []  # temp file deleted


def test_screenshot_locked_session_captures_as_system_in_that_session(monkeypatch, tmp_path):
    """The user's helper exits 4 (locked / secure desktop): SYSTEM retries in the same session."""
    from lpve_agent.screenshot import png_size

    import mss.tools

    png = mss.tools.to_png(b"\x00\x00\xff" * 6, (3, 2))
    shared, private = tmp_path / "public", tmp_path / "programdata"
    shared.mkdir()
    monkeypatch.setattr(W.win_session, "temp_dir_for_session_files", lambda: str(shared))
    monkeypatch.setattr(W, "data_dir", lambda: private)
    sessions = iter([3])  # read once: both attempts must target the same session
    monkeypatch.setattr(W.win_session, "active_session_id", lambda: next(sessions))
    seen = {}

    def user_run(argv, wait, timeout_s, cwd, session_id):
        seen["user"] = (argv, session_id)
        return W.SECURE_DESKTOP

    def as_system(argv, *, session_id, wait, timeout_s, cwd):
        seen["system"] = (argv, session_id)
        Path(argv[4]).write_bytes(png)
        return 0

    monkeypatch.setattr(W.win_session, "run_in_session", user_run)
    monkeypatch.setattr(W.win_session, "run_as_system_in_session", as_system)
    assert png_size(W.screenshot_via_session()) == (3, 2)
    assert seen["user"][1] == 3 and "--input-desktop" not in seen["user"][0]
    assert seen["system"][1] == 3 and seen["system"][0][-1] == "--input-desktop"
    assert list(private.iterdir()) == [] and list(shared.iterdir()) == []


def test_screenshot_system_exit_4_is_a_plain_failure(monkeypatch, tmp_path):
    monkeypatch.setattr(W.win_session, "temp_dir_for_session_files", lambda: str(tmp_path))
    monkeypatch.setattr(W, "data_dir", lambda: tmp_path)
    monkeypatch.setattr(W.win_session, "active_session_id", lambda: 2)
    monkeypatch.setattr(W.win_session, "run_in_session", lambda *a, **k: W.SECURE_DESKTOP)
    monkeypatch.setattr(W.win_session, "run_as_system_in_session", lambda *a, **k: W.SECURE_DESKTOP)
    with pytest.raises(ActionError) as info:
        W.screenshot_via_session()
    assert info.value.code == "failed"


def test_screenshot_nobody_signed_in_captures_as_system(monkeypatch, tmp_path):
    """Sign-in screen: no user token, so the helper runs as SYSTEM in the console session on the input desktop,
    writing into the admin-only data dir (not the world-writable hand-off dir)."""
    from lpve_agent.screenshot import png_size

    import mss.tools

    png = mss.tools.to_png(b"\x00\x00\xff" * 6, (3, 2))
    shared, private = tmp_path / "public", tmp_path / "programdata"
    shared.mkdir()
    monkeypatch.setattr(W.win_session, "temp_dir_for_session_files", lambda: str(shared))
    monkeypatch.setattr(W, "data_dir", lambda: private)
    monkeypatch.setattr(W.win_session, "active_session_id", lambda: 2)

    def no_session(*a, **k):
        raise ActionError("no_user_session", "no user token for session 2")

    seen = {}

    def as_system(argv, *, session_id, wait, timeout_s, cwd):
        seen.update(argv=argv, session_id=session_id)
        Path(argv[4]).write_bytes(png)
        return 0

    monkeypatch.setattr(W.win_session, "run_in_session", no_session)
    monkeypatch.setattr(W.win_session, "run_as_system_in_session", as_system)
    assert png_size(W.screenshot_via_session(monitor=0)) == (3, 2)
    assert seen["session_id"] == 2
    assert seen["argv"][-3:] == ["--monitor", "0", "--input-desktop"]
    assert Path(seen["argv"][4]).parent == private
    assert list(private.iterdir()) == [] and list(shared.iterdir()) == []


def test_screenshot_no_console_session(monkeypatch, tmp_path):
    monkeypatch.setattr(W.win_session, "temp_dir_for_session_files", lambda: str(tmp_path))
    monkeypatch.setattr(W.win_session, "active_session_id", lambda: None)

    def no_session(*a, **k):
        raise ActionError("no_user_session", "nobody")

    monkeypatch.setattr(W.win_session, "run_in_session", no_session)
    monkeypatch.setattr(W.win_session, "run_as_system_in_session",
                        lambda *a, **k: pytest.fail("must not launch without a session"))
    with pytest.raises(ActionError) as info:
        W.screenshot_via_session()
    assert info.value.code == "failed"


def test_screenshot_other_errors_do_not_fall_back(monkeypatch, tmp_path):
    monkeypatch.setattr(W.win_session, "temp_dir_for_session_files", lambda: str(tmp_path))

    def boom(*a, **k):
        raise ActionError("timeout", "slow")

    monkeypatch.setattr(W.win_session, "run_in_session", boom)
    monkeypatch.setattr(W.win_session, "run_as_system_in_session", lambda *a, **k: pytest.fail("no fallback"))
    with pytest.raises(ActionError) as info:
        W.screenshot_via_session()
    assert info.value.code == "timeout"


def test_session_helper_input_desktop_flag(monkeypatch, tmp_path):
    import lpve_agent.screenshot as S
    import lpve_agent.session_helper as helper

    calls = []
    desktop = {"name": "Default"}
    monkeypatch.setattr(S, "attach_input_desktop", lambda: calls.append("attach"))
    monkeypatch.setattr(S, "input_desktop_name", lambda: calls.append("probe") or desktop["name"])
    monkeypatch.setattr(S, "capture_png", lambda monitor: calls.append(("capture", monitor)) or b"png")
    out = tmp_path / "a.png"
    assert helper.main(["screenshot", str(out), "--monitor", "0", "--input-desktop"]) == 0
    assert calls == ["attach", ("capture", 0)] and out.read_bytes() == b"png"
    calls.clear()
    assert helper.main(["screenshot", str(tmp_path / "b.png")]) == 0
    assert calls == ["probe", ("capture", 1)]
    # Locked (Winlogon) or unreadable input desktop: exit 4, nothing captured or written.
    for name in ("Winlogon", None):
        calls.clear()
        desktop["name"] = name
        assert helper.main(["screenshot", str(tmp_path / "c.png")]) == helper.SECURE_DESKTOP
        assert calls == ["probe"] and not (tmp_path / "c.png").exists()
