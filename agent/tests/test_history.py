"""Terminal history recording (docs/AGENTS_DESIGN.md §16): the pure parsers, the incremental reader, and the
HistoryManager's queue/seed/flush. Everything runs with real temp files and fakes — no network, no service."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from lpve_agent import history_reader as R
from lpve_agent.history_manager import HistoryManager, HistoryQueue


# ── pure parsers ──────────────────────────────────────────────────────────────
def test_parse_bash_plain_and_timestamps():
    out = R.parse_bash("ls -la\n#1700000000\ngit status\n\n  echo hi  \n")
    assert [c for c, _ in out] == ["ls -la", "git status", "echo hi"]
    assert out[1] == ("git status", 1700000000.0)   # the #epoch line timed the next command
    assert out[0][1] is None and out[2][1] is None


def test_parse_zsh_extended_and_continuation():
    text = ": 1699999999:0;echo one\nplain two\n: 1700000005:3;for i in 1 2; do\\\necho $i; done\n"
    out = R.parse_zsh(text)
    assert out[0] == ("echo one", 1699999999.0)
    assert out[1] == ("plain two", None)
    assert out[2][0] == "for i in 1 2; do\necho $i; done" and out[2][1] == 1700000005.0


def test_parse_psreadline_backtick_continuation():
    out = R.parse_psreadline("Get-Process\nif ($true) {`\n  'hi'`\n}\n")
    assert out[0] == ("Get-Process", None)
    assert out[1][0] == "if ($true) {\n  'hi'\n}"


def test_command_truncated():
    long = "a" * (R.MAX_LINE + 50)
    assert len(R.parse_bash(long + "\n")[0][0]) == R.MAX_LINE


# ── incremental read ──────────────────────────────────────────────────────────
def _write(path: Path, text: str, append: bool = False) -> None:
    with path.open("ab" if append else "wb") as fh:
        fh.write(text.encode("utf-8"))  # keep \n (text mode would add CRLF on Windows)


def test_read_new_text_incremental_and_truncation(tmp_path: Path):
    f = tmp_path / ".bash_history"
    _write(f, "one\ntwo\n")
    text, state, base = R.read_new_text(f, {})
    assert text == "one\ntwo\n" and base == 0 and state["offset"] == len(text.encode())
    # nothing new
    text2, state2, _ = R.read_new_text(f, state)
    assert text2 is None and state2["offset"] == state["offset"]
    # append
    _write(f, "three\n", append=True)
    text3, state3, base3 = R.read_new_text(f, state2)
    assert text3 == "three\n" and base3 == 0
    # truncate / rewrite smaller: restart from the top
    _write(f, "x\n")
    text4, state4, base4 = R.read_new_text(f, state3)
    assert text4 == "x\n" and state4["offset"] == 2


def test_collect_numbers_lines_and_caps(tmp_path: Path):
    f = tmp_path / ".zsh_history"
    f.write_text("a\nb\nc\n", encoding="utf-8")
    files = [("gil", "zsh", f)]
    recs, state = R.collect(files, {})
    assert [r.command for r in recs] == ["a", "b", "c"]
    assert [r.seq for r in recs] == [0, 1, 2] and recs[0].user == "gil"
    # already consumed
    recs2, state2 = R.collect(files, state)
    assert recs2 == []
    # cap stops mid and does not advance that file's offset, so the rest comes next pass
    f.write_text("\n".join(f"c{i}" for i in range(10)) + "\n", encoding="utf-8")
    recs3, state3 = R.collect(files, {}, max_records=4)
    assert len(recs3) == 4
    recs4, _ = R.collect(files, state3, max_records=100)
    assert len(recs4) == 10  # offset wasn't advanced past the cap, so all 10 are read next time


def test_seed_state_marks_everything_seen(tmp_path: Path):
    f = tmp_path / ".bash_history"
    f.write_text("old1\nold2\n", encoding="utf-8")
    files = [("gil", "bash", f)]
    state = R.seed_state(files)
    recs, _ = R.collect(files, state)
    assert recs == []  # seeded: existing lines are not shipped
    with f.open("a", encoding="utf-8") as fh:
        fh.write("new\n")
    recs2, _ = R.collect(files, state)
    assert [r.command for r in recs2] == ["new"]


# ── manager ───────────────────────────────────────────────────────────────────
def _runtime(tmp_path, monkeypatch):
    monkeypatch.setattr("lpve_agent.history_manager.data_dir", lambda: tmp_path)
    return SimpleNamespace(foreground=False)


def test_queue_persist_and_ack(tmp_path: Path):
    q = HistoryQueue(tmp_path / "pending-history.json")
    q.add({"batch_id": "a" * 32, "items": []})
    q.add({"batch_id": "b" * 32, "items": []})
    assert len(q) == 2
    q2 = HistoryQueue(tmp_path / "pending-history.json")  # reloads from disk
    assert len(q2) == 2
    assert q2.ack("a" * 32) and len(q2) == 1
    assert not q2.ack("zzz")


def test_manager_seeds_on_first_enable(tmp_path: Path, monkeypatch):
    rt = _runtime(tmp_path, monkeypatch)
    hist = tmp_path / ".bash_history"
    hist.write_text("preexisting\n", encoding="utf-8")
    monkeypatch.setattr(R, "user_history_files", lambda: [("gil", "bash", hist)])
    mgr = HistoryManager(rt)
    mgr.apply({"history_recorder": {"enabled": True, "interval_s": 60}})
    mgr._collect_once()
    assert len(mgr.queue) == 0  # seeded on enable, so the old line is not queued
    with hist.open("a", encoding="utf-8") as fh:
        fh.write("fresh\n")
    mgr._collect_once()
    assert len(mgr.queue) == 1
    assert [i["command"] for i in mgr.queue.pending()[0]["items"]] == ["fresh"]


def test_manager_reseeds_after_off_and_keeps_offsets_across_restart(tmp_path: Path, monkeypatch):
    rt = _runtime(tmp_path, monkeypatch)
    hist = tmp_path / ".bash_history"
    _write(hist, "old\n")
    monkeypatch.setattr(R, "user_history_files", lambda: [("gil", "bash", hist)])
    on = {"history_recorder": {"enabled": True, "interval_s": 60}}
    mgr = HistoryManager(rt)
    mgr.apply(on)
    # A restart while on keeps the offsets: a line typed meanwhile is still caught.
    with hist.open("ab") as fh:
        fh.write(b"while-restarting\n")
    mgr2 = HistoryManager(rt)
    mgr2.apply(on)
    mgr2._collect_once()
    assert [i["command"] for i in mgr2.queue.pending()[0]["items"]] == ["while-restarting"]
    # Off, then lines typed while off, then on again: those lines are never sent.
    mgr2.apply({})
    assert not (tmp_path / "history-offsets.json").exists()
    with hist.open("ab") as fh:
        fh.write(b"typed-while-off\n")
    mgr2.apply(on)
    mgr2._collect_once()
    assert len(mgr2.queue) == 1  # only the earlier batch
    with hist.open("ab") as fh:
        fh.write(b"after-on\n")
    mgr2._collect_once()
    assert [i["command"] for i in mgr2.queue.pending()[-1]["items"]] == ["after-on"]


def test_manager_disabled_collects_nothing(tmp_path: Path, monkeypatch):
    rt = _runtime(tmp_path, monkeypatch)
    hist = tmp_path / ".bash_history"
    hist.write_text("x\n", encoding="utf-8")
    monkeypatch.setattr(R, "user_history_files", lambda: [("gil", "bash", hist)])
    mgr = HistoryManager(rt)
    mgr.apply({})  # no recorder -> disabled
    assert mgr._enabled is False


def test_manager_flush_only_when_supported(tmp_path: Path, monkeypatch):
    rt = _runtime(tmp_path, monkeypatch)
    monkeypatch.setattr(R, "user_history_files", lambda: [])
    mgr = HistoryManager(rt)
    mgr.queue.add({"batch_id": "c" * 32, "items": [{"shell": "bash", "command": "ls"}]})
    sent = []

    class Conn:
        history_supported = False

        async def send(self, frame):
            sent.append(frame)

    conn = Conn()
    mgr._conn = conn
    asyncio.run(mgr._flush())
    assert sent == []            # not advertised -> nothing sent
    conn.history_supported = True
    mgr.on_connected()
    asyncio.run(mgr._flush())
    assert len(sent) == 1 and sent[0]["batch_id"] == "c" * 32
    # ack clears it
    mgr.ack("c" * 32)
    assert len(mgr.queue) == 0
