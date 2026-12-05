"""End to end against a fake backend: hello -> welcome -> request/output/result -> cancel -> close codes."""

from __future__ import annotations

import asyncio
import json
from http import HTTPStatus

from conftest import run
from websockets.asyncio.server import serve

from lpve_agent.config import Config
from lpve_agent.connection import REJECTED_BACKOFF_S, AgentConnection, Backoff, HelloThrottle
from lpve_agent.dispatcher import ActionSpec, Dispatcher

SECRET = "sekret-xyz"


async def h_ping(ctx, params):
    return {"pong": True}


async def h_stream(ctx, params):
    for i in range(3):
        ctx.emit("stdout", f"{i}\n")
        await asyncio.sleep(0.01)
    return {"exit_code": 0}


async def h_hang(ctx, params):
    await asyncio.sleep(60)
    return {}


ACTIONS = {
    "ping": ActionSpec("ping", h_ping),
    "stream": ActionSpec("stream", h_stream),
    "hang": ActionSpec("hang", h_hang),
}


def make_conn(port: int, *, secret: str = SECRET, sleeps: list[float] | None = None) -> AgentConnection:
    cfg = Config(f"http://127.0.0.1:{port}", "agent-1", secret)

    async def fake_sleep(delay: float) -> None:
        if sleeps is not None:
            sleeps.append(delay)
        await asyncio.sleep(0)

    return AgentConnection(
        cfg,
        lambda send: Dispatcher(ACTIONS, send, output_interval=0.01),
        lambda caps: {"agent_version": "2.0.0", "os": "test", "current_user": None, "ips": ["10.0.0.9"],
                      "capabilities": caps},
        lambda: (None, ("10.0.0.9",)),
        backoff=Backoff(rng=lambda: 0.5),
        sleep=fake_sleep,
    )


def auth_check(connection, request):
    if request.headers.get("Authorization") != f"Bearer agent-1.{SECRET}":
        return connection.respond(HTTPStatus.UNAUTHORIZED, "bad credentials\n")
    return None


async def recv_json(ws, timeout=5):
    return json.loads(await asyncio.wait_for(ws.recv(), timeout))


async def until_result(ws, job_id):
    outputs = []
    while True:
        msg = await recv_json(ws)
        if msg["type"] == "output" and msg["id"] == job_id:
            outputs.append(msg)
        elif msg["type"] == "result" and msg["id"] == job_id:
            return msg, outputs


def test_full_flow_and_4401():
    seen: dict = {}

    async def backend(ws):
        hello = await recv_json(ws)
        seen["hello"] = hello
        seen["ua"] = ws.request.headers.get("User-Agent")
        await ws.send(json.dumps({"type": "welcome", "agent_id": "agent-1", "name": "test", "extra": 1}))
        await ws.send("not json")  # ignored
        await ws.send(json.dumps({"type": "mystery"}))  # ignored

        await ws.send(json.dumps({"type": "request", "id": "p1", "action": "ping", "params": {}}))
        seen["ping"], _ = await until_result(ws, "p1")

        await ws.send(json.dumps({"type": "request", "id": "s1", "action": "stream"}))
        seen["stream"], seen["stream_out"] = await until_result(ws, "s1")

        await ws.send(json.dumps({"type": "request", "id": "u1", "action": "nope"}))
        seen["unknown"], _ = await until_result(ws, "u1")

        await ws.send(json.dumps({"type": "request", "id": "h1", "action": "hang"}))
        await asyncio.sleep(0.1)
        await ws.send(json.dumps({"type": "cancel", "id": "h1"}))
        seen["cancel"], _ = await until_result(ws, "h1")

        await ws.close(4401, "revoked")

    async def main():
        async with serve(backend, "127.0.0.1", 0, process_request=auth_check) as server:
            port = server.sockets[0].getsockname()[1]
            conn = make_conn(port)
            delay = await asyncio.wait_for(conn.connect_once(), 10)
            assert delay == REJECTED_BACKOFF_S

    run(main())
    hello = seen["hello"]
    assert hello["type"] == "hello" and hello["capabilities"] == ["hang", "ping", "stream"]
    assert seen["ua"].startswith("lpve-agent/")
    assert seen["ping"] == {"type": "result", "id": "p1", "ok": True, "result": {"pong": True}}
    assert seen["stream"]["result"] == {"exit_code": 0}
    assert "".join(o["data"] for o in seen["stream_out"]) == "0\n1\n2\n"
    assert seen["unknown"]["error"]["code"] == "unknown_action"
    assert seen["cancel"]["ok"] is False and seen["cancel"]["error"]["code"] == "cancelled"


def test_handshake_401_backs_off_5_minutes():
    async def backend(ws):  # never reached
        await ws.close()

    async def main():
        async with serve(backend, "127.0.0.1", 0, process_request=auth_check) as server:
            port = server.sockets[0].getsockname()[1]
            conn = make_conn(port, secret="wrong")
            assert await conn.connect_once() == REJECTED_BACKOFF_S

    run(main())


def test_server_errors_use_backoff_and_stop():
    async def backend(ws):  # never reached
        await ws.close()

    def unavailable(connection, request):
        return connection.respond(HTTPStatus.SERVICE_UNAVAILABLE, "down")

    async def main():
        sleeps: list[float] = []
        async with serve(backend, "127.0.0.1", 0, process_request=unavailable) as server:
            conn = make_conn(server.sockets[0].getsockname()[1], sleeps=sleeps)

            async def stopper():
                while len(sleeps) < 4:
                    await asyncio.sleep(0.01)
                conn.stop()

            await asyncio.wait_for(asyncio.gather(conn.run_forever(), stopper()), 30)
        assert sleeps[:4] == [1.0, 2.0, 4.0, 8.0]

    run(main())


def test_disconnect_cancels_running_jobs_and_stop_closes_1001():
    seen: dict = {}

    async def backend(ws):
        await recv_json(ws)
        await ws.send(json.dumps({"type": "request", "id": "h", "action": "hang"}))
        try:
            await asyncio.wait_for(ws.wait_closed(), 5)
        finally:
            seen["code"] = ws.close_code

    async def main():
        async with serve(backend, "127.0.0.1", 0, process_request=auth_check) as server:
            port = server.sockets[0].getsockname()[1]
            conn = make_conn(port)
            task = asyncio.create_task(conn.run_forever())
            await asyncio.wait_for(conn.connected.wait(), 5)
            for _ in range(100):
                if conn.dispatcher.jobs:
                    break
                await asyncio.sleep(0.01)
            assert "h" in conn.dispatcher.jobs
            conn.stop()
            await asyncio.wait_for(task, 10)
            assert conn.dispatcher.jobs == {}
            await asyncio.sleep(0.1)

    run(main())
    assert seen["code"] == 1001


def test_backoff_and_hello_throttle():
    b = Backoff(rng=lambda: 0.5)
    assert [b.next() for _ in range(8)] == [1, 2, 4, 8, 16, 32, 60, 60]
    b.reset()
    assert b.next() == 1
    jitter = Backoff(rng=lambda: 0.0)
    assert jitter.next() == 0.8

    t = HelloThrottle(min_interval=60)
    t.sent(("gil", ("10.0.0.5",)), now=100)
    assert not t.due(("gil", ("10.0.0.5",)), now=500)  # unchanged
    assert not t.due((None, ("10.0.0.5",)), now=130)  # changed, too soon
    assert t.due((None, ("10.0.0.5",)), now=161)
