"""The Windows tray icon: shared file formats, the icon, the service-side manager and the tray controller.
Everything runs with fakes (no WTS, no window, no network, no real update)."""

from __future__ import annotations

import asyncio
import json
import struct
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from lpve_agent import __main__ as cli
from lpve_agent import __version__, tray_icon, tray_manager, tray_shared as T, update, win_session
from lpve_agent.config import Config
from lpve_agent.protocol import ActionError
from lpve_agent.tray import CMD_ABOUT, CMD_CHECK, CMD_HELP, TrayController, notice_path

SECRET = "S3cr3t-" + "x" * 36
CFG = Config(server_url="http://10.0.0.5:8000", agent_id="a1b2c3", agent_secret=SECRET)


class Clock:
    def __init__(self, t: float = 1_000_000.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


def status(now: float, **kw) -> dict:
    base = T.build_status(version=__version__, agent_id="a1b2c3", agent_name="vm-win11", server_url=CFG.server_url,
                          connected=True, connected_since=now - 60, last_error=None, packaging="exe",
                          can_update=True, log_path="C:/ProgramData/LocalPVE-Agent/agent.log", replies={}, now=now)
    base.update(kw)
    return base


# ── tray_shared ──────────────────────────────────────────────────────────────────────────────────────────────────
def test_status_states_and_texts():
    now = 1000.0
    s = status(now)
    assert T.icon_state(s, now) == T.CONNECTED
    assert T.icon_state(status(now, connected=False), now) == T.DISCONNECTED
    assert T.icon_state(status(now - 30), now) == T.NOT_RUNNING  # stale
    assert T.icon_state(status(now, state="stopped"), now) == T.NOT_RUNNING
    assert T.icon_state(None, now) == T.NOT_RUNNING

    tip = T.tooltip_text(s, __version__, now)
    assert "Connected to 10.0.0.5:8000" in tip and len(tip) <= 127
    assert len(T.tooltip_text(status(now, server_url="http://" + "h" * 300), __version__, now)) <= 127
    assert "not running" in T.tooltip_text(None, __version__, now)

    about = T.about_text(s, __version__, now)
    assert "vm-win11 (a1b2c3)" in about and "http://10.0.0.5:8000" in about and "connected since" in about
    assert "not connected (cannot reach the server)" in T.about_text(
        status(now, connected=False, last_error="cannot reach the server"), __version__, now)
    assert "has not reported" in T.about_text(None, __version__, now)
    assert T.help_url(s) == "http://10.0.0.5:8000/"
    assert T.help_url(status(now, server_url="javascript:alert(1)")) is None
    assert T.help_url(None) is None


def test_should_exit():
    now = 1000.0
    assert T.should_exit(status(now), __version__, now) is None
    assert "stopped" in T.should_exit(status(now, state="stopped"), __version__, now)
    assert "9.9.9" in T.should_exit(status(now, agent_version="9.9.9"), __version__, now)
    # a stale status from an old version doesn't make the tray quit (the service may be restarting)
    assert T.should_exit(status(now - 60, agent_version="9.9.9"), __version__, now) is None
    assert T.should_exit(None, __version__, now) is None


def test_requests_are_validated():
    req = T.make_request("check", "abc-123", 2, now=5.0)
    assert T.parse_request(req) == {"id": "abc-123", "action": "check"}
    assert T.parse_request({"id": "x", "action": "update", "url": "http://evil/x.exe"}) == {"id": "x", "action": "update"}
    for bad in ({"id": "x", "action": "shell"}, {"id": "../x", "action": "check"}, {"id": 5, "action": "check"},
                {"action": "check"}, None, []):
        assert T.parse_request(bad) is None
    with pytest.raises(ValueError):
        T.make_request("rm", "x", 1)


def test_read_json_limits(tmp_path):
    p = tmp_path / "x.json"
    assert T.read_json(p) is None
    p.write_text('{"a": 1', encoding="utf-8")  # half-written
    assert T.read_json(p) is None
    p.write_text("[1]", encoding="utf-8")
    assert T.read_json(p) is None
    p.write_text(json.dumps({"a": "b" * 100}), encoding="utf-8")
    assert T.read_json(p, max_bytes=50) is None
    assert T.read_json(p)["a"] == "b" * 100


def test_pick_update():
    info = {"version": "2.6.0", "sha256": "a" * 64,
            "exe": {"version": "2.6.1", "sha256": "b" * 64, "url": "/agents/download/lpve-agent.exe"}}
    assert T.pick_update(info, "exe") == {"version": "2.6.1", "sha256": "b" * 64,
                                          "url": "/agents/download/lpve-agent.exe"}
    assert T.pick_update(info, "source") == {"version": "2.6.0", "sha256": "a" * 64, "url": "/agents/package"}
    assert T.pick_update({"version": "2.6.0", "sha256": "a" * 64, "exe": None}, "exe") is None
    assert T.pick_update(None, "exe") is None


def test_describe_reply():
    text, offer = T.describe_reply(T.reply("check", "available", current="2.5.0", latest="2.6.0", can_update=True))
    assert offer and "2.6.0" in text and "Update now" in text
    text, offer = T.describe_reply(T.reply("check", "available", current="2.5.0", latest="2.6.0"))
    assert not offer and "administrator" in text
    assert T.describe_reply(T.reply("check", "up_to_date", current="2.5.0"))[0].startswith("The agent is up to date")
    assert "boom" in T.describe_reply(T.reply("check", "error", current="2.5.0", message="boom"))[0]


def test_planner_backoff():
    p = T.TrayPlanner(grace_s=20, max_backoff_s=80)
    assert p.plan({1, 2}, set(), 0) == [1, 2]
    assert p.plan({1, 2}, {1}, 5) == []  # 1 is alive; 2 is within its grace period
    assert p.plan({1, 2}, {1}, 21) == [2]  # 2 never came up: relaunch, then wait 40 s
    assert p.plan({1, 2}, {1}, 50) == []
    assert p.plan({1, 2}, {1}, 61) == [2]  # then 80 s (capped)
    assert p.plan({1, 2}, {1}, 140) == []
    assert p.plan({1, 2}, {1}, 141) == [2]
    assert p.plan({1, 2}, {1, 2}, 150) == []  # it came up: back-off reset
    assert p._launches[2].failures == 0
    assert p.plan({1}, {1}, 151) == []  # session 2 logged off
    assert 2 not in p._launches
    assert p.plan({1, 2}, {1}, 152) == [2]  # a new logon in session 2 launches at once
    p.forget(1)
    assert p.plan({1, 2}, {2}, 153) == [1]


def test_trim_replies():
    replies = {str(i): {"ts": float(i)} for i in range(20)}
    kept = T.trim_replies(replies, 3)
    assert list(kept) == ["17", "18", "19"]


# ── the icon ─────────────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("size", [16, 20, 24, 32])
def test_icon_bits(size):
    bits = tray_icon.icon_bits(size, T.CONNECTED)
    header = struct.unpack("<IiiHHIIiiII", bits[:40])
    assert header[:5] == (40, size, size * 2, 1, 32)
    mask = ((size + 31) // 32) * 4 * size
    assert len(bits) == 40 + size * size * 4 + mask


def test_icon_pixels_and_states():
    px = tray_icon.render_rgba(32, T.CONNECTED)
    assert px[0][3] == 0  # rounded corner: transparent
    assert px[2 * 32 + 16] == tray_icon.BACKGROUND  # top edge, middle: blue
    dot = px[int(0.76 * 32) * 32 + int(0.76 * 32)]
    assert dot == tray_icon.DOT_COLORS[T.CONNECTED]
    grey = tray_icon.render_rgba(32, T.NOT_RUNNING)[int(0.76 * 32) * 32 + int(0.76 * 32)]
    assert grey == tray_icon.DOT_COLORS[T.NOT_RUNNING]
    with pytest.raises(ValueError):
        tray_icon.render_rgba(4, T.CONNECTED)


def test_ico_file():
    data = tray_icon.ico_file((16, 32), T.DISCONNECTED)
    reserved, kind, count = struct.unpack("<HHH", data[:6])
    assert (reserved, kind, count) == (0, 1, 2)
    w, h, _c, _r, _planes, bpp, size, offset = struct.unpack("<BBBBHHII", data[6:22])
    assert (w, h, bpp) == (16, 16, 32) and data[offset:offset + size] == tray_icon.icon_bits(16, T.DISCONNECTED)


# ── the service side ─────────────────────────────────────────────────────────────────────────────────────────────
class Harness:
    def __init__(self, tmp_path: Path, *, can_update: bool = True, info: dict | None = None,
                 sessions: dict | None = None, allowed: bool = True) -> None:
        self.clock = Clock()
        self.status_file = tmp_path / "data" / "tray-status.json"
        self.status_file.parent.mkdir(parents=True)
        self.shared = tmp_path / "public"
        self.shared.mkdir(parents=True)
        self.launched: list[int] = []
        self.killed: list[tuple[int, int]] = []
        self.applied: list[dict] = []
        self.restarted = 0
        self.granted: list[Path] = []
        self.info = info if info is not None else {
            "version": "9.0.0", "sha256": "a" * 64,
            "exe": {"version": "9.0.1", "sha256": "b" * 64, "url": "/agents/download/lpve-agent.exe"}}
        self.fetches = 0
        self.fail_apply: Exception | None = None
        self.sessions = sessions if sessions is not None else {2: "VM\\gil", 3: "VM\\other"}
        self.conn = SimpleNamespace(agent_name="vm-win11", connected=asyncio.Event(), connected_since=None,
                                    last_error="cannot reach the server")
        self.allowed = allowed
        self.events: list[dict] = []
        runtime = SimpleNamespace(config=CFG, can_self_update=can_update, layout=None)
        self.m = tray_manager.TrayManager(
            self.conn, runtime, status_file=self.status_file, shared=self.shared,
            sessions=lambda: dict(self.sessions), launch=self.launched.append,
            kill_stale=lambda pid, sid: self.killed.append((pid, sid)),
            fetch_info=self._fetch, apply_update=self._apply, restart=self._restart,
            grant=self.granted.append, clock=self.clock, packaging="exe",
            allowed=lambda: self.allowed, report=self.events.append, owner_of=lambda p: "VM\\owner",
        )

    def _fetch(self):
        self.fetches += 1
        if isinstance(self.info, Exception):
            raise self.info
        return self.info

    def _apply(self, target):
        if self.fail_apply:
            raise self.fail_apply
        self.applied.append(target)

    def _restart(self):
        self.restarted += 1

    def read(self) -> dict:
        return json.loads(self.status_file.read_text(encoding="utf-8"))

    def request(self, sid: int, action: str, rid: str) -> None:
        T.write_json_atomic(T.request_path(self.shared, sid), T.make_request(action, rid, sid))


def test_status_file_has_no_secret(tmp_path):
    h = Harness(tmp_path)
    h.m._init_status_file()
    assert h.granted == [h.status_file]  # the read ACE for users goes on the file
    h.m.write_status(force=True)
    raw = h.status_file.read_text(encoding="utf-8")
    assert SECRET not in raw and "Bearer" not in raw
    data = h.read()
    assert data["agent_id"] == "a1b2c3" and data["agent_name"] == "vm-win11" and data["state"] == "running"
    assert data["connected"] is False and data["last_error"] == "cannot reach the server"
    h.conn.connected.set()
    h.m.write_status()
    assert h.read()["connected"] is True  # a change is written at once
    h.m.stop()
    assert h.read()["state"] == "stopped"


def test_status_written_in_place_keeps_file(tmp_path):
    h = Harness(tmp_path)
    h.m._init_status_file()
    ino = h.status_file.stat().st_ino
    h.clock.t += 10
    h.m.write_status()
    assert h.status_file.stat().st_ino == ino  # same file (keeps its ACL), not a replaced one


def test_requests_collected_and_deleted(tmp_path):
    h = Harness(tmp_path)
    h.request(2, "check", "r1")
    (h.shared / "tray-request-3.json").write_text('{"action": "shell", "id": "r2"}', encoding="utf-8")
    (h.shared / "tray-request-4.json").write_bytes(b"x" * 10000)
    reqs = h.m.collect_requests()
    assert reqs == [{"id": "r1", "action": "check", "session": 2, "owner": "VM\\owner"}]
    assert not list(h.shared.glob("tray-request-*"))


def test_check_answers(tmp_path):
    h = Harness(tmp_path)

    async def go():
        await h.m.handle_request({"id": "r1", "action": "check"})
    asyncio.run(go())
    r = h.read()["replies"]["r1"]
    assert r["state"] == "available" and r["latest"] == "9.0.1" and r["can_update"] is True

    asyncio.run(h.m.handle_request({"id": "r2", "action": "check"}))
    assert h.fetches == 1  # cached for a few seconds
    h.clock.t += T.CHECK_CACHE_S + 1
    h.info = {"version": "1.0.0", "sha256": "a" * 64, "exe": {"version": __version__, "sha256": "b" * 64}}
    asyncio.run(h.m.handle_request({"id": "r3", "action": "check"}))
    assert h.read()["replies"]["r3"]["state"] == "up_to_date"

    h.clock.t += T.CHECK_CACHE_S + 1
    h.info = {"version": "1.0.0", "sha256": "a" * 64, "exe": None}
    asyncio.run(h.m.handle_request({"id": "r4", "action": "check"}))
    assert h.read()["replies"]["r4"]["state"] == "unavailable"

    h.clock.t += T.CHECK_CACHE_S + 1
    h.info = ActionError("failed", "download failed: HTTP Error 401")
    asyncio.run(h.m.handle_request({"id": "r5", "action": "check"}))
    r5 = h.read()["replies"]["r5"]
    assert r5["state"] == "error" and "401" in r5["message"]


def test_update_runs_in_the_service(tmp_path, monkeypatch):
    monkeypatch.setattr(tray_manager, "RESTART_DELAY_S", 0)
    h = Harness(tmp_path)

    async def go():
        await h.m.handle_request({"id": "u1", "action": "update"})
        for _ in range(50):
            if h.restarted:
                break
            await asyncio.sleep(0.02)
    asyncio.run(go())
    assert h.read()["replies"]["u1"]["state"] == "updating"
    # what to install comes from the server, never from the tray's request
    assert h.applied == [{"version": "9.0.1", "sha256": "b" * 64, "url": "/agents/download/lpve-agent.exe"}]
    assert h.restarted == 1

    # the service is about to restart: a second request is "busy"
    asyncio.run(h.m.handle_request({"id": "u2", "action": "update"}))
    assert h.read()["replies"]["u2"]["state"] == "busy"


def test_update_refused_or_failed(tmp_path, monkeypatch):
    monkeypatch.setattr(tray_manager, "RESTART_DELAY_S", 0)
    h = Harness(tmp_path, can_update=False)
    asyncio.run(h.m.handle_request({"id": "u1", "action": "update"}))
    assert h.read()["replies"]["u1"]["state"] == "error" and not h.applied

    h = Harness(tmp_path / "b")
    h.info = {"version": "1.0.0", "sha256": "a" * 64, "exe": {"version": __version__, "sha256": "b" * 64}}
    asyncio.run(h.m.handle_request({"id": "u1", "action": "update"}))
    assert h.read()["replies"]["u1"]["state"] == "up_to_date" and not h.applied

    h = Harness(tmp_path / "c")
    h.fail_apply = ActionError("failed", "sha256 mismatch: download rejected")

    async def go():
        await h.m.handle_request({"id": "u1", "action": "update"})
        for _ in range(50):
            if len(h.read()["replies"]) > 1:
                break
            await asyncio.sleep(0.02)
    asyncio.run(go())
    replies = h.read()["replies"]
    assert replies["u1"]["state"] == "updating"
    failed = [r for k, r in replies.items() if k != "u1"]
    assert failed and failed[0]["state"] == "error" and "sha256" in failed[0]["message"]
    assert h.restarted == 0 and h.m._updating is False
    # retrying right away is refused (at most one tray-started update per 10 minutes)
    asyncio.run(h.m.handle_request({"id": "u3", "action": "update"}))
    assert h.read()["replies"]["u3"]["state"] == "error" and "few minutes" in h.read()["replies"]["u3"]["message"]


def test_supervise_launches_where_missing(tmp_path):
    h = Harness(tmp_path)
    T.write_json_atomic(T.alive_path(h.shared, 2), {"pid": 111, "ts": h.clock.t})
    h.m.supervise()
    assert h.launched == [3]  # session 2 has a live tray
    h.clock.t += 1
    h.m.supervise()
    assert h.launched == [3]  # within the grace period

    # session 2's tray hangs: it is ended and relaunched (once the planner allows it)
    h.clock.t += T.HEARTBEAT_STALE_S + 1
    h.m.supervise()
    assert (111, 2) in h.killed and 2 in h.launched

    # a tray that quit for a new version is relaunched at once
    h.launched.clear()
    T.write_json_atomic(T.alive_path(h.shared, 3), {"pid": 222, "ts": h.clock.t})
    h.m.supervise()
    T.write_json_atomic(T.alive_path(h.shared, 3), {"pid": 222, "ts": 0, "exiting": True})
    h.clock.t += 1
    h.m.supervise()
    assert h.launched == [3]

    # nobody logged on: nothing to do
    h.sessions = {}
    h.launched.clear()
    h.m.supervise()
    assert h.launched == []


def test_tick_handles_requests(tmp_path):
    h = Harness(tmp_path)
    h.m._init_status_file()
    h.request(2, "check", "t1")

    async def go():
        await h.m.tick()
        for _ in range(50):
            if "t1" in h.read().get("replies", {}):
                break
            await asyncio.sleep(0.02)
    asyncio.run(go())
    assert h.read()["replies"]["t1"]["state"] == "available"
    assert sorted(h.launched) == [2, 3]


def test_is_tray_cmdline():
    assert tray_manager.is_tray_cmdline([r"C:\Program Files\LocalPVE-Agent\lpve-agent.exe", "tray"])
    assert tray_manager.is_tray_cmdline([r"C:\x\venv\Scripts\pythonw.exe", "-m", "lpve_agent", "tray"])
    assert not tray_manager.is_tray_cmdline([r"C:\x\lpve-agent.exe", "service"])
    assert not tray_manager.is_tray_cmdline([r"C:\x\pythonw.exe", "-m", "lpve_agent", "run"])
    assert not tray_manager.is_tray_cmdline(["notepad.exe", "tray"])
    assert not tray_manager.is_tray_cmdline([])


def test_remove_tray_files(tmp_path):
    status_file = tmp_path / "tray-status.json"
    status_file.write_text("{}")
    (tmp_path / "tray-alive-2.json").write_text("{}")
    (tmp_path / "tray-request-2.json").write_text("{}")
    (tmp_path / "watcher-state.json").write_text("{}")
    tray_manager.remove_tray_files(tmp_path, status_file)
    assert [p.name for p in tmp_path.iterdir()] == ["watcher-state.json"]


# ── the tray process ─────────────────────────────────────────────────────────────────────────────────────────────
class FakeUI:
    def __init__(self) -> None:
        self.icons: list[tuple[str, str]] = []
        self.infos: list[str] = []
        self.asks: list[str] = []
        self.balloons: list[str] = []
        self.urls: list[str] = []
        self.answer = True

    def set_icon(self, state, tooltip):
        self.icons.append((state, tooltip))

    def info(self, text):
        self.infos.append(text)

    def ask(self, text):
        self.asks.append(text)
        return self.answer

    def balloon(self, title, text):
        self.balloons.append(text)

    def open_url(self, url):
        self.urls.append(url)


class TrayHarness:
    def __init__(self, tmp_path: Path) -> None:
        self.clock = Clock()
        self.status_file = tmp_path / "tray-status.json"
        self.shared = tmp_path / "public"
        self.shared.mkdir(parents=True)
        self.ui = FakeUI()
        self.ids = iter(f"id{i}" for i in range(100))
        self.c = TrayController(self.ui, status_file=self.status_file, shared=self.shared, session_id=2,
                                clock=self.clock, new_id=lambda: next(self.ids))

    def set_status(self, **kw) -> None:
        self.status_file.write_text(json.dumps(status(self.clock.t, **kw)), encoding="utf-8")

    def request(self) -> dict | None:
        return T.read_json(T.request_path(self.shared, 2))


def test_tray_start_icon_and_heartbeat(tmp_path):
    t = TrayHarness(tmp_path)
    t.set_status(connected=False)
    t.c.start()
    assert t.ui.icons[-1][0] == T.DISCONNECTED
    beat = T.read_json(T.alive_path(t.shared, 2))
    assert beat["ts"] == t.clock.t and beat["version"] == __version__
    t.set_status(connected=True)
    assert t.c.tick() is None
    assert t.ui.icons[-1][0] == T.CONNECTED
    n = len(t.ui.icons)
    t.c.tick()
    assert len(t.ui.icons) == n  # unchanged: no redundant Shell_NotifyIcon
    t.clock.t += T.STATUS_STALE_S + 1  # the service stopped writing
    t.c.tick()
    assert t.ui.icons[-1][0] == T.NOT_RUNNING
    assert t.c.menu()[1][1] == "Agent service not running"


def test_tray_quits_on_stop_and_new_version(tmp_path):
    t = TrayHarness(tmp_path)
    t.set_status()
    t.c.start()
    t.set_status(state="stopped")
    reason = t.c.tick()
    assert reason and "stopped" in reason
    t.c.finish(reason)
    assert not T.alive_path(t.shared, 2).exists()

    t = TrayHarness(tmp_path / "b")
    t.set_status()
    t.c.start()
    t.set_status(agent_version="9.9.9")
    reason = t.c.tick()
    assert "9.9.9" in reason
    t.c.finish(reason)
    assert T.read_json(T.alive_path(t.shared, 2))["exiting"] is True
    # the new tray shows what happened, once
    t2 = TrayController(FakeUI(), status_file=t.status_file, shared=t.shared, session_id=2, version="9.9.9",
                        clock=t.clock)
    t2.start()
    assert t2.ui.balloons == ["The agent was updated to version 9.9.9."]
    assert not notice_path(t.shared, 2).exists()


def test_tray_check_update_flow(tmp_path):
    t = TrayHarness(tmp_path)
    t.set_status()
    t.c.start()
    t.c.command(CMD_CHECK)
    assert t.request()["action"] == "check" and t.request()["id"] == "id0"
    assert t.c.menu()[-1] == (CMD_CHECK, "Checking for updates...", False)
    t.c.command(CMD_CHECK)  # a second click while waiting does nothing
    assert t.request()["id"] == "id0"

    # the service answers: newer version, can update -> the user says yes -> an update request
    t.clock.t += 1
    t.set_status(replies={"id0": T.reply("check", "available", current=__version__, latest="9.0.1",
                                         can_update=True, now=t.clock.t)})
    t.c.tick()
    assert t.ui.asks and "9.0.1" in t.ui.asks[-1]
    assert t.request() == {"id": "id1", "action": "update", "session": 2, "ts": t.clock.t}

    t.clock.t += 1
    t.set_status(replies={"id1": T.reply("update", "updating", current=__version__, latest="9.0.1",
                                         now=t.clock.t)})
    t.c.tick()
    assert t.ui.balloons[-1].startswith("Updating the agent to version 9.0.1")
    assert t.c.pending is None and t.c.update_since == t.clock.t

    # the background update fails: the service posts an error, the tray shows it
    t.clock.t += 5
    t.set_status(replies={"update-failed-1": T.reply("update", "error", current=__version__,
                                                     message="sha256 mismatch", now=t.clock.t)})
    t.c.tick()
    assert "sha256 mismatch" in t.ui.balloons[-1] and t.c.update_since is None


def test_tray_check_no_and_timeout_and_service_down(tmp_path):
    t = TrayHarness(tmp_path)
    t.set_status()
    t.c.start()
    t.ui.answer = False
    t.c.command(CMD_CHECK)
    t.set_status(replies={"id0": T.reply("check", "available", current=__version__, latest="9.0.1",
                                         can_update=True, now=t.clock.t)})
    t.c.tick()
    assert t.request()["action"] == "check"  # "No": no update request

    t.c.command(CMD_CHECK)
    t.clock.t += T.REPLY_TIMEOUT_S + 1
    t.set_status()  # fresh, but no answer for id1
    t.c.tick()
    assert "did not answer" in t.ui.infos[-1] and t.c.pending is None

    t.clock.t += T.STATUS_STALE_S + 1  # service gone
    t.c.command(CMD_CHECK)
    assert "not running" in t.ui.infos[-1]


def test_tray_about_and_help(tmp_path):
    t = TrayHarness(tmp_path)
    t.set_status()
    t.c.start()
    t.c.command(CMD_ABOUT)
    assert "vm-win11 (a1b2c3)" in t.ui.infos[-1] and SECRET not in t.ui.infos[-1]
    t.c.command(CMD_HELP)
    assert t.ui.urls == ["http://10.0.0.5:8000/"]
    t.ui.answer = False
    t.c.command(CMD_HELP)
    assert t.ui.urls == ["http://10.0.0.5:8000/"]


def test_tray_waits_while_a_dialog_is_open(tmp_path):
    t = TrayHarness(tmp_path)
    t.set_status()
    t.c.start()
    t.c.modal = True
    t.set_status(state="stopped")
    assert t.c.tick() is None  # quits only after the box is closed
    t.c.command(CMD_ABOUT)
    assert t.ui.infos == []
    t.c.modal = False
    assert t.c.tick()


# ── plumbing ─────────────────────────────────────────────────────────────────────────────────────────────────────
def test_agent_command_source_and_frozen(monkeypatch, tmp_path):
    argv = win_session.agent_command("tray")
    assert argv[1:] == ["-m", "lpve_agent", "tray"]
    exe = tmp_path / "lpve-agent.exe"
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(exe))
    assert win_session.agent_command("tray") == [str(exe), "tray"]


@pytest.mark.skipif(sys.platform != "win32", reason="the tray is Windows-only")
def test_cli_has_tray():
    args = cli.build_parser().parse_args(["tray", "--status-file", "x.json"])
    assert args.func is cli.cmd_tray and args.status_file == "x.json"


def test_update_lock_is_exclusive(tmp_path):
    exe = tmp_path / "lpve-agent.exe"
    exe.write_bytes(b"old")
    data = b"new"
    started, release = threading.Event(), threading.Event()

    def slow_fetch(url, cfg):
        started.set()
        release.wait(5)
        return data

    params = {"url": "/agents/download/lpve-agent.exe", "sha256": update.sha256_hex(data), "version": "99.0.0"}
    worker = threading.Thread(target=lambda: update.apply_exe_update(CFG, exe, params, fetch=slow_fetch,
                                                                     version_of=lambda p: "99.0.0"))
    worker.start()
    assert started.wait(5)
    assert update.update_running()
    with pytest.raises(ActionError) as info:
        update.apply_exe_update(CFG, exe, params, fetch=lambda u, c: data, version_of=lambda p: "99.0.0")
    assert "already running" in info.value.message
    release.set()
    worker.join(5)
    assert not update.update_running() and exe.read_bytes() == data
