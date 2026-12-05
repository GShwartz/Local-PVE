"""Phase 1: file transfer helpers, script/message params, the screenshot watcher planner and manager state."""

from __future__ import annotations

import json

import pytest

from lpve_agent import params as P
from lpve_agent import transfer, winmsg
from lpve_agent.config import Config
from lpve_agent.protocol import ActionError
from lpve_agent.watcher import ShotPlanner

CFG = Config(server_url="http://10.0.0.5:8000", agent_id="a1", agent_secret="s" * 43)


# ── params ──
def test_fs_and_script_params():
    assert P.fs_list({"path": "C:/x"}) == {"path": "C:/x"}
    w = P.fs_write({"path": "C:/x", "url": "/agents/files/1", "sha256": "a" * 64})
    assert w["overwrite"] is False and w["sha256"] == "a" * 64
    s = P.script_run({"interpreter": "bash", "url": "/x", "sha256": "b" * 64, "args": ["--v", "1"]})
    assert s["interpreter"] == "bash" and s["args"] == ["--v", "1"] and s["timeout_s"] == 300
    with pytest.raises(ActionError):
        P.script_run({"interpreter": "ruby", "url": "/x", "sha256": "b" * 64})
    with pytest.raises(ActionError):
        P.fs_write({"path": "C:/x", "url": "ftp://x", "sha256": "a" * 64})
    with pytest.raises(ActionError):
        P.fs_write({"path": "C:/x", "url": "/x", "sha256": "nothex"})


def test_message_params():
    assert P.message_show({"title": "t", "body": "b"})["buttons"] == ["ok"]
    assert P.message_show({"title": "t", "body": "b", "buttons": ["yes", "no"]})["buttons"] == ["yes", "no"]
    with pytest.raises(ActionError):
        P.message_show({"title": "t", "body": "b", "buttons": ["maybe"]})


def test_message_response_mapping():
    assert winmsg.response_for(1) == "ok"
    assert winmsg.response_for(6) == "yes"
    assert winmsg.response_for(7) == "no"
    assert winmsg.response_for(32000) == "timeout"
    assert winmsg.response_for(999) == "closed"


# ── transfer ──
def test_download_to_file_verifies_hash(tmp_path):
    data = b"payload here"
    sha = transfer.sha256_hex(data)
    dest = tmp_path / "out.bin"
    n = transfer.download_to_file(CFG, "/agents/files/x", sha, dest, fetch=lambda u, c: data)
    assert n == len(data) and dest.read_bytes() == data
    with pytest.raises(ActionError) as info:
        transfer.download_to_file(CFG, "/agents/files/x", "0" * 64, tmp_path / "bad.bin", fetch=lambda u, c: data)
    assert info.value.code == "failed"
    assert not (tmp_path / "bad.bin").exists()


def test_download_rejects_foreign_origin(tmp_path):
    with pytest.raises(ActionError) as info:
        transfer.download_to_file(CFG, "http://evil.example/x", "a" * 64, tmp_path / "x", fetch=lambda u, c: b"")
    assert info.value.code == "bad_params"


def test_upload_file(tmp_path):
    src = tmp_path / "doc.txt"
    src.write_bytes(b"hello")
    sent = {}

    def fake_send(url, data, headers, cfg):
        sent["url"] = url
        sent["sha"] = headers["X-File-Sha256"]
        return json.dumps({"transfer_id": "T1", "name": "doc.txt", "size": len(data), "sha256": headers["X-File-Sha256"]}).encode()

    meta = transfer.upload_file(CFG, src, send=fake_send)
    assert meta["transfer_id"] == "T1" and sent["url"].endswith("/agents/files")
    assert sent["sha"] == transfer.sha256_hex(b"hello")


# ── screenshot watcher planner ──
def test_shot_planner_static_thresholds():
    p = ShotPlanner([30, 60, 120], active_delay_s=1, min_interval_s=5)
    out = []
    for t in range(0, 121):
        out += p.tick(float(t), float(t))
    assert out == ["pointer-static-30sec", "pointer-static-60sec", "pointer-static-120sec"]


def test_shot_planner_active_after_movement():
    p = ShotPlanner([30], active_delay_s=1, min_interval_s=5)
    labels = []
    for t in range(0, 31):  # idle up to 30 -> static-30
        labels += p.tick(float(t), float(t))
    labels += p.tick(0.0, 100.0)  # activity: idle resets
    got = []
    for t in range(0, 31):  # idle grows; active-1sec at 1, static-30 again at 30
        got += p.tick(float(t), 101.0 + t)
    assert "pointer-static-30sec" in labels
    assert got[0] == "pointer-active-1sec"
    assert "pointer-static-30sec" in got


def test_shot_planner_min_interval():
    # Two thresholds 1s apart with a 5s floor: the second is suppressed.
    p = ShotPlanner([10, 11], active_delay_s=1, min_interval_s=5)
    out = []
    for t in range(0, 20):
        out += p.tick(float(t), float(t))
    assert out == ["pointer-static-10sec"]  # the 11s shot fell inside the 5s floor


# ── watcher manager state file ──
def test_watcher_manager_state_roundtrip(tmp_path, monkeypatch):
    import lpve_agent.watcher_manager as wm

    monkeypatch.setattr(wm, "shared_dir", lambda: tmp_path)
    from lpve_agent.runtime import Runtime

    mgr = wm.WatcherManager(Runtime(CFG, foreground=True))
    mgr.apply({"screenshot_watcher": {"enabled": True, "thresholds_s": [45], "active_delay_s": 2,
                                      "min_interval_s": 5, "dir": str(tmp_path / "shots")}})
    state = mgr.read_state()
    assert state["enabled"] is True and state["thresholds_s"] == [45]
    mgr.apply({})  # no watcher section -> disabled
    assert mgr.read_state()["enabled"] is False


def test_watch_loop_exits_when_disabled():
    """A watch loop started against a disabled/unreadable state takes no shots and returns at once."""
    from lpve_agent import watcher

    shots = []
    watcher.run_watch_loop(lambda: {"enabled": False}, save_fn=lambda d, lbl: shots.append(lbl),
                           idle_fn=lambda: 9999.0)
    assert shots == []
