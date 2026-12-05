from __future__ import annotations

import asyncio
import threading
import time

from conftest import Recorder, run

from lpve_agent.dispatcher import ActionSpec, Dispatcher, OutputBatcher, chunk_text
from lpve_agent.protocol import ActionError


async def h_ok(ctx, params):
    return {"echo": params}


async def h_fail(ctx, params):
    raise ActionError("not_supported", "nope")


async def h_crash(ctx, params):
    raise RuntimeError("boom")


async def h_stream(ctx, params):
    for i in range(params.get("n", 3)):
        ctx.emit("stdout", f"line {i}\n")
        await asyncio.sleep(0)
    ctx.emit("stderr", "warn\n")
    return {"done": True}


async def h_thread_stream(ctx, params):
    def work():
        for i in range(5):
            ctx.emit("progress", f"{i}\n")
        return 5

    return {"n": await asyncio.to_thread(work)}


async def h_sleep(ctx, params):
    killed = threading.Event()
    ctx.on_cancel(killed.set)
    await asyncio.sleep(params.get("s", 30))
    return {"slept": True}


def validate_x(params):
    if "x" not in params:
        raise ActionError("bad_params", "x required")
    return {"x": params["x"]}


def table(**overrides):
    specs = [
        ActionSpec("ok", h_ok, None),
        ActionSpec("valid", h_ok, validate_x),
        ActionSpec("fail", h_fail),
        ActionSpec("crash", h_crash),
        ActionSpec("stream", h_stream),
        ActionSpec("tstream", h_thread_stream),
        ActionSpec("sleep", h_sleep, None, 30),
        ActionSpec("short", h_sleep, None, 0.2),
    ]
    out = {s.name: s for s in specs}
    out.update(overrides)
    return out


def req(job_id, action, params=None):
    msg = {"type": "request", "id": job_id, "action": action}
    if params is not None:
        msg["params"] = params
    return msg


def test_basic_results():
    async def main():
        rec = Recorder()
        d = Dispatcher(table(), rec, output_interval=0.01)
        await d.handle_request(req("1", "ok", {"a": 1}))
        await d.handle_request(req("2", "nope"))
        await d.handle_request(req("3", "valid", {}))
        await d.handle_request(req("4", "valid", {"x": 5, "junk": 1}))
        await d.handle_request(req("5", "fail"))
        await d.handle_request(req("6", "crash"))
        await d.handle_request(req("7", "ok", [1]))
        r1 = await rec.wait_result("1")
        assert r1 == {"type": "result", "id": "1", "ok": True, "result": {"echo": {"a": 1}}}
        assert (await rec.wait_result("2"))["error"]["code"] == "unknown_action"
        assert (await rec.wait_result("3"))["error"] == {"code": "bad_params", "message": "x required"}
        assert (await rec.wait_result("4"))["result"] == {"echo": {"x": 5}}
        assert (await rec.wait_result("5"))["error"]["code"] == "not_supported"
        r6 = await rec.wait_result("6")
        assert r6["error"] == {"code": "failed", "message": "boom"}
        assert (await rec.wait_result("7"))["error"]["code"] == "bad_params"
        assert d.jobs == {}

    run(main())


def test_backend_probe_ping_is_a_normal_request():
    async def main():
        rec = Recorder()
        d = Dispatcher(table(), rec)
        await d.handle_request(req("probe-1a2b", "ok"))
        assert (await rec.wait_result("probe-1a2b"))["ok"] is True

    run(main())


def test_missing_id_and_duplicate():
    async def main():
        rec = Recorder()
        d = Dispatcher(table(), rec)
        await d.handle_request({"type": "request", "action": "ok"})
        assert rec.frames == []
        await d.handle_request(req("dup", "sleep"))
        await d.handle_request(req("dup", "ok"))
        r = await rec.wait_result("dup")
        assert r["error"]["message"] == "duplicate job id"
        d.cancel("dup")
        await d.wait_idle()

    run(main())


def test_streaming_output_order_and_flush():
    async def main():
        rec = Recorder()
        d = Dispatcher(table(), rec, output_interval=0.01)
        await d.handle_request(req("s", "stream", {"n": 3}))
        await d.handle_request(req("t", "tstream"))
        r = await rec.wait_result("s")
        assert r["ok"]
        outs = rec.of("output", "s")
        assert "".join(o["data"] for o in outs if o["stream"] == "stdout") == "line 0\nline 1\nline 2\n"
        assert any(o["stream"] == "stderr" and o["data"] == "warn\n" for o in outs)
        # every output frame comes before the result
        idx_result = rec.frames.index(r)
        assert all(rec.frames.index(o) < idx_result for o in outs)
        await rec.wait_result("t")
        assert "".join(o["data"] for o in rec.of("output", "t")) == "0\n1\n2\n3\n4\n"

    run(main())


def test_cancel_runs_hooks_and_reports_cancelled():
    async def main():
        rec = Recorder()
        d = Dispatcher(table(), rec)
        await d.handle_request(req("c", "sleep"))
        await asyncio.sleep(0.05)
        ctx = d.jobs["c"].ctx
        assert d.cancel("c") is True
        r = await rec.wait_result("c")
        assert r["ok"] is False and r["error"]["code"] == "cancelled"
        assert ctx.cancelled.is_set()
        assert d.cancel("c") is False  # already gone

    run(main())


def test_agent_side_timeout():
    async def main():
        rec = Recorder()
        d = Dispatcher(table(), rec)
        t0 = time.monotonic()
        await d.handle_request(req("t", "short"))
        r = await rec.wait_result("t")
        assert r["error"]["code"] == "timeout"
        assert time.monotonic() - t0 < 3

    run(main())


def test_concurrency_and_limit():
    async def main():
        rec = Recorder()
        d = Dispatcher(table(), rec, max_jobs=2)
        await d.handle_request(req("a", "sleep", {"s": 0.3}))
        await d.handle_request(req("b", "sleep", {"s": 0.3}))
        await d.handle_request(req("c", "ok"))
        assert (await rec.wait_result("c"))["error"]["message"] == "too many concurrent jobs"
        t0 = time.monotonic()
        await rec.wait_result("a")
        await rec.wait_result("b")
        assert time.monotonic() - t0 < 0.6  # ran side by side

    run(main())


def test_cancel_all():
    async def main():
        rec = Recorder()
        d = Dispatcher(table(), rec)
        for i in range(3):
            await d.handle_request(req(f"j{i}", "sleep"))
        await asyncio.sleep(0.02)
        await d.cancel_all()
        assert d.jobs == {}
        assert all(rec.of("result", f"j{i}")[0]["error"]["code"] == "cancelled" for i in range(3))

    run(main())


def test_oversized_result_replaced():
    async def big(ctx, params):
        return {"blob": "x" * 1_100_000}

    async def main():
        rec = Recorder()
        d = Dispatcher(table(big=ActionSpec("big", big)), rec)
        await d.handle_request(req("b", "big"))
        r = await rec.wait_result("b")
        assert r["error"] == {"code": "failed", "message": "result larger than 1 MB"}

    run(main())


def test_chunk_text_utf8_boundaries():
    text = "ab" + "é" * 10 + "€" * 5
    pieces = chunk_text(text, 5)
    assert "".join(pieces) == text
    assert all(len(p.encode()) <= 5 for p in pieces)
    assert chunk_text("", 10) == []


def test_batcher_frame_size_rate_and_drop():
    async def main():
        rec = Recorder()
        b = OutputBatcher("j", rec, interval=0.05, max_bytes=1000, max_pending=5000)
        task = asyncio.create_task(b.run())
        b.push("stdout", "a" * 3000)
        b.push("stdout", "b" * 1500)
        b.push("stdout", "c" * 2000)  # over max_pending: dropped
        t0 = time.monotonic()
        await asyncio.sleep(0.01)
        await b.flush()
        elapsed = time.monotonic() - t0
        task.cancel()
        datas = [f["data"] for f in rec.frames]
        assert all(len(d.encode()) <= 1000 for d in datas[:-1])
        assert "".join(datas[:-1]) == "a" * 3000 + "b" * 1500
        assert "2000 bytes of output dropped" in datas[-1]
        # Rate limited. Windows timers can wake a few ms early against monotonic(), hence the slack.
        assert elapsed >= 0.05 * (len(datas) - 2) - 0.015

    run(main())
