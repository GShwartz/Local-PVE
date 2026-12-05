"""Agent 2.5.1: tray updates gated by the server's ``tray.allow_update`` and reported as audit events.

Covers the pure parts (texts, request names, the event shape, the persistent queue), the service-side manager with
fakes (refused / updated / failed events, the refusal rate limit, who asked), the config push wiring, and the event
frames over a real local WebSocket (sent only when the backend's welcome lists "events", acked, resent after a
reconnect, kept on disk)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from conftest import run
from websockets.asyncio.server import serve

from lpve_agent import __version__, events as E, tray_manager, tray_shared as T
from lpve_agent.agent import make_connection, tray_allows_update
from lpve_agent.config import Config
from lpve_agent.tray import CMD_CHECK

from test_connection import auth_check, make_conn, recv_json
from test_tray import CFG, Harness, TrayHarness


def test_version_at_least_2_5_1():
    # The tray policy arrived in 2.5.1; later versions keep it (2.6.0: remote desktop tunnel).
    assert tuple(int(p) for p in __version__.split(".")) >= (2, 5, 1)


# ── pure ─────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_describe_reply_not_allowed_and_refused():
    r = T.reply("check", "available", current="2.5.1", latest="2.6.0", can_update=False, allowed=False)
    text, offer = T.describe_reply(r)
    assert not offer and "2.6.0" in text and "administrator" in text and "turned off" in text
    # allowed but this install can't update itself: the old text
    text, offer = T.describe_reply(T.reply("check", "available", current="2.5.1", latest="2.6.0", allowed=True))
    assert not offer and "can't update itself" in text
    text, offer = T.describe_reply(T.reply("update", "refused", current="2.5.1", allowed=False,
                                           message=T.NOT_ALLOWED_TEXT))
    assert not offer and text == T.NOT_ALLOWED_TEXT
    assert "allowed" not in T.reply("check", "up_to_date", current="2.5.1")


def test_request_session_from_name():
    assert T.request_session(Path("x") / "tray-request-3.json") == 3
    assert T.request_session(Path("tray-request-12345.json")) == 12345
    for bad in ("tray-request-.json", "tray-request-3.json.tmp", "tray-request-a.json", "tray-request-123456.json",
                "tray-alive-3.json"):
        assert T.request_session(Path(bad)) is None


def test_tray_update_event_shape():
    ev = E.tray_update_event("updated", from_version="2.5.1", to_version="2.6.0", session_id=2,
                             session_user="VM\\gil", requested_by="VM\\gil", now=5.0)
    assert ev["type"] == "event" and ev["kind"] == "tray_update" and len(ev["event_id"]) == 32
    assert {k: ev[k] for k in ("outcome", "from_version", "to_version", "session_id", "session_user", "ts")} == {
        "outcome": "updated", "from_version": "2.5.1", "to_version": "2.6.0", "session_id": 2,
        "session_user": "VM\\gil", "ts": 5.0}
    assert ev["message"] is None and ev["suppressed"] == 0
    long = E.tray_update_event("failed", from_version="1", to_version="2", session_id=None, session_user=None,
                               requested_by=None, message="x" * 2000)
    assert len(long["message"]) == 500
    with pytest.raises(ValueError):
        E.tray_update_event("installed", from_version="1", to_version="2", session_id=None, session_user=None,
                            requested_by=None)


def _ev(i: int = 0) -> dict:
    return E.tray_update_event("refused", from_version="2.5.1", to_version=None, session_id=i, session_user=None,
                               requested_by=None, event_id=f"{i:032x}")


def test_event_queue_persists_bounds_and_acks(tmp_path):
    path = tmp_path / "data" / "pending-events.json"
    q = E.EventQueue(path, limit=3)
    assert len(q) == 0 and not path.exists()
    for i in range(5):
        q.add(_ev(i))
    assert [e["session_id"] for e in q.pending()] == [2, 3, 4]  # oldest dropped
    again = E.EventQueue(path, limit=3)  # a restart (after an update) keeps them
    assert [e["event_id"] for e in again.pending()] == [e["event_id"] for e in q.pending()]
    assert f"{3:032x}" in again
    assert again.ack(f"{3:032x}") and not again.ack(f"{3:032x}") and not again.ack(None)
    assert [e["session_id"] for e in E.EventQueue(path).pending()] == [2, 4]
    again.ack(f"{2:032x}")
    again.ack(f"{4:032x}")
    assert not path.exists()  # empty queue: no file left behind


def test_event_queue_tolerates_junk(tmp_path):
    path = tmp_path / "pending-events.json"
    path.write_text("{not json", encoding="utf-8")
    assert len(E.EventQueue(path)) == 0
    path.write_text(json.dumps([_ev(1), {"type": "event", "event_id": "../../x"}, "x", {"type": "result"}]),
                    encoding="utf-8")
    assert [e["session_id"] for e in E.EventQueue(path).pending()] == [1]
    mem = E.EventQueue(None)
    mem.add(_ev(7))
    assert len(mem) == 1  # memory only, nothing written


def test_tray_allows_update_only_on_explicit_true():
    assert tray_allows_update({"tray": {"allow_update": True}}) is True
    for cfg in ({}, None, {"tray": None}, {"tray": {"allow_update": "true"}}, {"tray": {"allow_update": 1}},
                {"tray": {"allow_update": False}}, {"tray": True}):
        assert tray_allows_update(cfg) is False  # type: ignore[arg-type]


def test_make_connection_applies_the_pushed_tray_policy():
    conn = make_connection(CFG, foreground=True, actions={})
    seen: list[dict] = []
    conn.watcher_manager.apply = seen.append  # don't write the real watcher state file
    assert conn.tray_allow_update is False  # fail closed until the server says otherwise
    assert conn.events.path is None  # foreground: events kept in memory only
    conn._on_config({"tray": {"allow_update": True}, "screenshot_watcher": {"enabled": False}})
    assert conn.tray_allow_update is True and seen[-1]["screenshot_watcher"] == {"enabled": False}
    conn._on_config({})  # a later push without it (or an older backend) turns it off again
    assert conn.tray_allow_update is False


# ── the service side (TrayManager with fakes) ─────────────────────────────────────────────────────────────────────
def test_status_mirrors_the_policy(tmp_path):
    h = Harness(tmp_path, allowed=False)
    h.m.write_status(force=True)
    assert h.read()["update_allowed"] is False
    h.allowed = True
    h.m.write_status()
    assert h.read()["update_allowed"] is True  # a change is written at once


def test_check_when_not_allowed_still_reports_availability(tmp_path):
    h = Harness(tmp_path, allowed=False)
    asyncio.run(h.m.handle_request({"id": "c1", "action": "check"}))
    r = h.read()["replies"]["c1"]
    assert r["state"] == "available" and r["latest"] == "9.0.1" and r["can_update"] is False and r["allowed"] is False
    h.allowed = True  # the admin turns it on: the cached answer follows at once
    asyncio.run(h.m.handle_request({"id": "c2", "action": "check"}))
    r = h.read()["replies"]["c2"]
    assert h.fetches == 1 and r["can_update"] is True and r["allowed"] is True
    assert h.events == []  # a check is not audited


def test_check_allowed_but_not_installable(tmp_path):
    h = Harness(tmp_path, allowed=True, can_update=False)
    asyncio.run(h.m.handle_request({"id": "c1", "action": "check"}))
    r = h.read()["replies"]["c1"]
    assert r["can_update"] is False and r["allowed"] is True


def test_update_refused_by_policy_is_audited_and_rate_limited(tmp_path):
    h = Harness(tmp_path, allowed=False)
    h.m.supervise()  # learns the session users

    def ask(rid: str, sid: int = 2, owner: str | None = "VM\\gil") -> dict:
        asyncio.run(h.m.handle_request({"id": rid, "action": "update", "session": sid, "owner": owner}))
        return h.read()["replies"][rid]

    r = ask("u1")
    assert r["state"] == "refused" and r["allowed"] is False and "administrator" in r["message"]
    assert h.applied == [] and h.fetches == 0  # the service doesn't even ask the server
    assert len(h.events) == 1
    ev = h.events[0]
    assert ev["kind"] == "tray_update" and ev["outcome"] == "refused" and ev["from_version"] == __version__
    assert ev["to_version"] is None and ev["session_id"] == 2 and ev["session_user"] == "VM\\gil"
    assert ev["requested_by"] == "VM\\gil" and ev["suppressed"] == 0

    ask("u2")
    ask("u3", sid=3, owner="VM\\gil")  # someone writing a request for another session: both names recorded
    assert len(h.events) == 1  # at most one refusal event a minute
    h.clock.t += T.REFUSED_EVENT_MIN_INTERVAL_S + 1
    ask("u4", sid=3, owner="VM\\gil")
    assert len(h.events) == 2 and h.events[1]["suppressed"] == 2
    assert h.events[1]["session_user"] == "VM\\other" and h.events[1]["requested_by"] == "VM\\gil"


def test_update_allowed_reports_updated(tmp_path, monkeypatch):
    monkeypatch.setattr(tray_manager, "RESTART_DELAY_S", 0)
    h = Harness(tmp_path, allowed=True, sessions={})  # session list not known yet: asked when needed
    waited: list[tuple[str, float]] = []

    async def wait_acked(eid, timeout):
        waited.append((eid, timeout))
        return True

    h.conn.wait_event_acked = wait_acked
    h.sessions = {5: "VM\\late"}

    async def go():
        await h.m.handle_request({"id": "u1", "action": "update", "session": 5, "owner": "VM\\late"})
        for _ in range(50):
            if h.restarted:
                break
            await asyncio.sleep(0.02)
    asyncio.run(go())
    assert h.read()["replies"]["u1"]["state"] == "updating" and h.restarted == 1
    assert [e["outcome"] for e in h.events] == ["updated"]
    ev = h.events[0]
    assert ev["from_version"] == __version__ and ev["to_version"] == "9.0.1"
    assert ev["session_id"] == 5 and ev["session_user"] == "VM\\late" and ev["requested_by"] == "VM\\late"
    assert waited == [(ev["event_id"], tray_manager.EVENT_ACK_WAIT_S)]  # waits for the ack before restarting


def test_update_failure_reported(tmp_path, monkeypatch):
    monkeypatch.setattr(tray_manager, "RESTART_DELAY_S", 0)
    h = Harness(tmp_path, allowed=True)
    h.fail_apply = RuntimeError("sha256 mismatch")

    async def go():
        await h.m.handle_request({"id": "u1", "action": "update", "session": 2, "owner": None})
        for _ in range(50):
            if h.events:
                break
            await asyncio.sleep(0.02)
    asyncio.run(go())
    assert [e["outcome"] for e in h.events] == ["failed"]
    assert h.events[0]["message"] == "sha256 mismatch" and h.events[0]["to_version"] == "9.0.1"
    assert h.restarted == 0


def test_update_without_reporter_still_works(tmp_path, monkeypatch):
    """A connection without report_event (or a report that raises) never blocks the update."""
    monkeypatch.setattr(tray_manager, "RESTART_DELAY_S", 0)
    h = Harness(tmp_path, allowed=True)

    def boom(event):
        raise OSError("disk full")

    h.m._report = boom

    async def go():
        await h.m.handle_request({"id": "u1", "action": "update"})
        for _ in range(50):
            if h.restarted:
                break
            await asyncio.sleep(0.02)
    asyncio.run(go())
    assert h.restarted == 1


def test_default_policy_reads_the_connection(tmp_path):
    h = Harness(tmp_path)
    m = tray_manager.TrayManager(h.conn, h.m.runtime, status_file=h.status_file, shared=h.shared,
                                 sessions=lambda: {}, launch=lambda sid: None, grant=lambda p: None, clock=h.clock)
    assert m.update_allowed() is False  # no attribute: closed
    h.conn.tray_allow_update = True
    assert m.update_allowed() is True
    h.conn.tray_allow_update = "yes"
    assert m.update_allowed() is False  # only a real True
    assert m._report is None  # SimpleNamespace has no report_event


def test_tray_shows_ask_an_admin(tmp_path):
    t = TrayHarness(tmp_path)
    t.set_status(update_allowed=False)
    t.c.start()
    t.c.command(CMD_CHECK)
    t.clock.t += 1
    t.set_status(update_allowed=False, replies={"id0": T.reply("check", "available", current=__version__,
                                                               latest="9.0.1", allowed=False, now=t.clock.t)})
    t.c.tick()
    assert not t.ui.asks and "administrator" in t.ui.infos[-1]  # no "Update now?" question
    assert t.request()["id"] == "id0"  # no "update" request was written


# ── events over a real WebSocket ─────────────────────────────────────────────────────────────────────────────────
def test_events_sent_acked_and_resent_after_reconnect(tmp_path):
    rounds: list[list[dict]] = []

    async def backend(ws):
        await recv_json(ws)  # hello
        n = len(rounds)
        got: list[dict] = []
        rounds.append(got)
        if n == 0:
            # an older backend: no "features" -> the agent must not send events
            await ws.send(json.dumps({"type": "welcome", "agent_id": "agent-1", "name": "t"}))
            await asyncio.sleep(0.3)
            await ws.close(1000)
            return
        await ws.send(json.dumps({"type": "welcome", "agent_id": "agent-1", "name": "t", "features": ["events"]}))
        try:
            while True:
                msg = await recv_json(ws, timeout=0.5)
                got.append(msg)
                if n == 2:  # ack this time
                    await ws.send(json.dumps({"type": "event_ack", "event_id": msg["event_id"]}))
        except (asyncio.TimeoutError, Exception):
            pass
        await ws.close(1000)

    async def main():
        async with serve(backend, "127.0.0.1", 0, process_request=auth_check) as server:
            port = server.sockets[0].getsockname()[1]
            conn = make_conn(port)
            conn.events = E.EventQueue(tmp_path / "pending-events.json")
            conn.report_event(_ev(1))  # offline: queued only
            for _ in range(3):
                await asyncio.wait_for(conn.connect_once(), 10)
            return conn

    conn = run(main())
    assert rounds[0] == []  # old backend: nothing sent
    assert [m["event_id"] for m in rounds[1]] == [f"{1:032x}"]  # sent, not acked
    assert [m["event_id"] for m in rounds[2]] == [f"{1:032x}"]  # resent after the reconnect, acked
    assert rounds[1][0]["type"] == "event" and rounds[1][0]["kind"] == "tray_update"
    assert len(conn.events) == 0 and not (tmp_path / "pending-events.json").exists()


def test_report_event_while_connected_and_wait_acked(tmp_path):
    seen: dict = {}

    async def backend(ws):
        await recv_json(ws)
        await ws.send(json.dumps({"type": "welcome", "agent_id": "agent-1", "name": "t", "features": ["events"]}))
        msg = await recv_json(ws)
        seen["event"] = msg
        await asyncio.sleep(0.1)
        await ws.send(json.dumps({"type": "event_ack", "event_id": "f" * 32}))  # someone else's id: ignored
        await ws.send(json.dumps({"type": "event_ack", "event_id": msg["event_id"]}))
        await asyncio.sleep(0.3)
        await ws.close(1000)

    async def main():
        async with serve(backend, "127.0.0.1", 0, process_request=auth_check) as server:
            port = server.sockets[0].getsockname()[1]
            conn = make_conn(port)
            task = asyncio.create_task(conn.connect_once())
            for _ in range(100):
                if conn.events_supported:
                    break
                await asyncio.sleep(0.02)
            ev = _ev(9)
            conn.report_event(ev)
            seen["acked"] = await conn.wait_event_acked(ev["event_id"], 5)
            seen["timeout"] = await conn.wait_event_acked("e" * 32, 0)  # not queued: already "acked"
            conn.events.add(_ev(10))
            seen["not_acked"] = await conn.wait_event_acked(f"{10:032x}", 0.2)
            await asyncio.wait_for(task, 10)

    run(main())
    assert seen["event"]["event_id"] == f"{9:032x}" and seen["acked"] is True
    assert seen["timeout"] is True and seen["not_acked"] is False


def test_unrelated_config_keys_do_not_break_older_parts():
    """The pushed config grows a ``tray`` key; the watcher manager only reads its own slice."""
    from lpve_agent.watcher_manager import WatcherManager

    class R:
        foreground = True

    wm = WatcherManager(R())  # type: ignore[arg-type]
    written: list[dict] = []
    wm._write_state = written.append  # type: ignore[method-assign]
    wm.apply({"tray": {"allow_update": True}})
    assert written == [{"enabled": False}]


def test_config_object_unchanged():
    assert Config.__dataclass_fields__  # sanity: the config holds no tray policy (it is server-pushed only)
    assert "tray" not in Config.__dataclass_fields__
