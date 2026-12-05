"""Remote desktop, agent 2.6.0 (design §16.4): pure helpers, params, status schema, rdp.enable {firewall},
registration, and the tunnel against a local TCP server + a local websockets server playing the backend.

Nothing here touches RDP, the firewall or the registry of this machine: fakes and loopback sockets only."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import socket
from http import HTTPStatus

import pytest
from conftest import Recorder, make_ctx, run
from test_windows_actions import FakeRegistry, rdp_env
from websockets.asyncio.server import serve

from lpve_agent import params as P
from lpve_agent import __version__, protocol, rdp_pure
from lpve_agent import rdp_tunnel as RT
from lpve_agent.actions import windows as W
from lpve_agent.config import Config
from lpve_agent.dispatcher import ActionSpec, Dispatcher
from lpve_agent.protocol import ActionError

SID = "AbCdEfGhIjKlMnOpQrStUv"  # 22 chars, like secrets.token_urlsafe(16)
TOKEN = "T0k3n_" + "x" * 37  # 43 chars
SECRET = "s3cret-value"
REAL_PRECHECK = W.tunnel_precheck  # the autouse fixture below replaces it for the tunnel tests


@pytest.fixture(autouse=True)
def no_com_apartment(monkeypatch):
    import contextlib

    monkeypatch.setattr(W, "com_apartment", contextlib.nullcontext)


# ── pure ─────────────────────────────────────────────────────────────────────────────────────────────────────


def test_can_host_table():
    for edition in ("Core", "CoreN", "CoreSingleLanguage", "CoreCountrySpecific", "core"):
        assert rdp_pure.can_host(edition) is False, edition
    for edition in ("Professional", "ProfessionalN", "Enterprise", "Education", "ServerStandard", "ServerDatacenter"):
        assert rdp_pure.can_host(edition) is True, edition
    assert rdp_pure.can_host(None) is True


def test_valid_port_table():
    assert rdp_pure.valid_port(3389) == 3389
    assert rdp_pure.valid_port(3390) == 3390
    assert rdp_pure.valid_port(65535) == 65535
    assert rdp_pure.valid_port(1) == 1
    for bad in (None, 0, -1, 70000, 65536, True, "3390", 3390.0):
        assert rdp_pure.valid_port(bad) == 3389, bad


def test_build_string():
    assert rdp_pure.build_string("26300", 10075) == "26300.10075"
    assert rdp_pure.build_string("26300", None) == "26300"
    assert rdp_pure.build_string(None, 5) is None
    assert rdp_pure.build_string("", 5) is None


def test_tunnel_url():
    assert rdp_pure.tunnel_url("http://10.0.0.5:8000", SID) == f"ws://10.0.0.5:8000/ws/agent/tunnel/{SID}"
    assert rdp_pure.tunnel_url("https://lpve.lan", SID) == f"wss://lpve.lan/ws/agent/tunnel/{SID}"
    assert rdp_pure.tunnel_url("https://h.lan/base/", SID) == f"wss://h.lan/base/ws/agent/tunnel/{SID}"
    # The session id can't smuggle a host, a path or a query: it must match the format.
    for bad in ("short", "../../ws/agent/xxxxxxxx", "a" * 15, "a" * 65, "x@evil.example:1/aaaaaaaaaaaaaaaa",
                "aaaaaaaaaaaaaaaa?host=x", "aaaaaaaaaaaaaaaa/x", None, 5):
        with pytest.raises(ValueError):
            rdp_pure.tunnel_url("http://10.0.0.5:8000", bad)  # type: ignore[arg-type]


def test_is_ours_table():
    assert rdp_pure.is_ours("LPVE-WEB", "127.0.0.1")
    assert rdp_pure.is_ours("lpve-web", "::1")
    assert rdp_pure.is_ours(" Lpve-Web ", "127.0.0.1")
    assert not rdp_pure.is_ours("LPVE-WEB", "10.0.0.20")  # someone else's mstsc named like ours
    assert not rdp_pure.is_ours("DESKTOP-1", "127.0.0.1")
    assert not rdp_pure.is_ours(None, "127.0.0.1")
    assert not rdp_pure.is_ours("LPVE-WEB", None)
    assert not rdp_pure.is_ours("lpve-spike", "127.0.0.1")


def _s(**kw):
    base = {"id": 2, "user": "PC\\gil", "state": "active", "protocol": "rdp", "client_name": None,
            "client_addr": None, "locked": None, "ours": False}
    return base | kw


def test_blocking_sessions():
    active_console = _s(id=1, protocol="console")
    active_rdp_other = _s(id=2, client_name="LAPTOP", client_addr="10.0.0.20")
    active_ours = _s(id=3, client_name="LPVE-WEB", client_addr="127.0.0.1", ours=True)
    disconnected = _s(id=4, state="disconnected")
    other = _s(id=5, state="other")
    assert rdp_pure.blocking_sessions([active_console, active_rdp_other, active_ours, disconnected, other]) == [
        active_console,
        active_rdp_other,
    ]
    assert rdp_pure.blocking_sessions([active_ours, disconnected]) == []
    assert rdp_pure.blocking_sessions([]) == []


def test_session_from_raw():
    ipv4 = {"AddressFamily": 2, "Address": (0, 0, 127, 0, 0, 1) + (0,) * 14}
    s = rdp_pure.session_from_raw({"id": 3, "state": 0, "user": "gil", "domain": "PC", "protocol": 2,
                                   "client_name": "LPVE-WEB", "client_address": ipv4, "flags": 1})
    assert s == {"id": 3, "user": "PC\\gil", "state": "active", "protocol": "rdp", "client_name": "LPVE-WEB",
                 "client_addr": "127.0.0.1", "locked": False, "ours": True}
    s = rdp_pure.session_from_raw({"id": 1, "state": 4, "user": "bob", "domain": "", "protocol": 0,
                                   "client_name": "", "client_address": {"AddressFamily": 0, "Address": (0,) * 20},
                                   "flags": 0})
    assert s == {"id": 1, "user": "bob", "state": "disconnected", "protocol": "console", "client_name": None,
                 "client_addr": None, "locked": True, "ours": False}
    # The sign-in screen (no user) and session 0 aren't listed.
    assert rdp_pure.session_from_raw({"id": 1, "state": 1, "user": ""}) is None
    assert rdp_pure.session_from_raw({"id": 0, "state": 0, "user": "SYSTEM"}) is None
    assert rdp_pure.session_from_raw({"id": "x", "user": "a"}) is None
    # Unknown state/protocol/flags; a session with only id and user.
    s = rdp_pure.session_from_raw({"id": 7, "user": "a", "state": 1, "protocol": 1, "flags": -1})
    assert (s["state"], s["protocol"], s["locked"], s["client_addr"]) == ("other", "other", None, None)
    assert rdp_pure.session_from_raw({"id": 8, "user": "a"})["locked"] is None


def test_client_address():
    v6 = {"AddressFamily": 23, "Address": (0, 0) + (0,) * 15 + (1,) + (0, 0)}
    assert rdp_pure.client_address(v6) == "::1"
    v4 = {"AddressFamily": 2, "Address": (0, 0, 10, 0, 0, 20) + (0,) * 14}
    assert rdp_pure.client_address(v4) == "10.0.0.20"
    assert rdp_pure.client_address({"AddressFamily": 2, "Address": (0,) * 20}) is None  # 0.0.0.0
    assert rdp_pure.client_address({"AddressFamily": 2, "Address": (1, 2)}) is None
    assert rdp_pure.client_address({"AddressFamily": 99, "Address": (1,) * 20}) is None
    assert rdp_pure.client_address(" 10.1.1.1 ") == "10.1.1.1"
    assert rdp_pure.client_address("") is None
    assert rdp_pure.client_address(None) is None


def test_messages():
    console = _s(user="PC\\gil", protocol="console")
    rdp = _s(user="PC\\bob", client_name="LAPTOP", client_addr="10.0.0.20")
    assert rdp_pure.describe_session(console) == "PC\\gil is active at the console"
    assert rdp_pure.describe_session(rdp) == "PC\\bob is active over RDP from LAPTOP (10.0.0.20)"
    assert rdp_pure.describe_session(_s(client_name="LAPTOP")) == "PC\\gil is active over RDP from LAPTOP"
    assert rdp_pure.session_active_message([console, rdp]).count("is active") == 2
    assert rdp_pure.unreachable_message(3390) == "Remote Desktop isn't listening on 127.0.0.1:3390"


# ── params and protocol ──────────────────────────────────────────────────────────────────────────────────────


def bad(fn, value):
    with pytest.raises(ActionError) as info:
        fn(value)
    assert info.value.code == "bad_params"


def test_params_rdp_tunnel():
    clean = P.rdp_tunnel({"session_id": SID, "token": TOKEN, "host": "evil", "port": 22, "url": "ws://x"})
    assert clean == {"session_id": SID, "token": TOKEN}  # unknown keys dropped
    bad(P.rdp_tunnel, {})
    bad(P.rdp_tunnel, {"session_id": SID})
    bad(P.rdp_tunnel, {"token": TOKEN})
    for sid in ("short", "a" * 65, "aaaaaaaaaaaaaaaa/../x", 123, None, "aaaaaaaa aaaaaaaa"):
        bad(P.rdp_tunnel, {"session_id": sid, "token": TOKEN})
    for token in ("x" * 31, "x" * 129, "x" * 40 + "+", 5, None, "x" * 40 + "\n"):
        bad(P.rdp_tunnel, {"session_id": SID, "token": token})


def test_params_rdp_enable_firewall():
    assert P.rdp_enable({}) == {"include_current_user": True, "firewall": True}
    assert P.rdp_enable({"firewall": False, "x": 1}) == {"include_current_user": True, "firewall": False}
    bad(P.rdp_enable, {"firewall": "no"})


def test_protocol_error_codes_and_extra():
    for code in ("disabled", "busy", "session_active", "unreachable", "tunnel_refused", "not_supported"):
        assert code in protocol.ERROR_CODES
    err = protocol.result_error("j", "session_active", "m", {"sessions": [1], "code": "x", "message": "y"})
    assert err["error"] == {"code": "session_active", "message": "m", "sessions": [1]}
    assert protocol.result_error("j", "busy", "m")["error"] == {"code": "busy", "message": "m"}
    assert ActionError("session_active", "m", {"sessions": []}).extra == {"sessions": []}
    assert ActionError("failed", "m").extra == {}


# ── Windows actions through fakes ────────────────────────────────────────────────────────────────────────────

CV = ("HKLM", W.CURRENT_VERSION_KEY)


def status_env(monkeypatch, *, edition="Professional", port=3389, sessions=None, listening=True):
    reg, fw, added = rdp_env(monkeypatch, deny=0)
    reg.data[("HKLM", W.RDP_TCP_KEY)]["PortNumber"] = port
    reg.data[CV] = {"EditionID": edition, "InstallationType": "Client", "CurrentBuild": "26300", "UBR": 10075}
    seen_ports = []
    monkeypatch.setattr(W, "rdp_sessions", lambda: list(sessions or []))

    def listening_on(p):
        seen_ports.append(p)
        return listening

    monkeypatch.setattr(W, "port_listening", listening_on)
    return reg, fw, seen_ports


def test_rdp_status_schema(monkeypatch):
    session = _s(id=2, client_name="LAPTOP", client_addr="10.0.0.20", locked=False)
    _reg, _fw, seen = status_env(monkeypatch, port=70000, sessions=[session])
    status = W.rdp_status_sync()
    types = {
        "enabled": bool, "nla": (bool, type(None)), "port": int, "firewall_enabled": (bool, type(None)),
        "rdp_users": list, "current_user": (str, type(None)), "current_user_allowed": (bool, type(None)),
        "edition": (str, type(None)), "installation_type": (str, type(None)), "build": (str, type(None)),
        "can_host": bool, "listening": bool, "sessions": list,
    }
    assert set(status) == set(types)
    for key, typ in types.items():
        assert isinstance(status[key], typ), key
    assert status["port"] == 3389 and seen == [3389]  # 70000 → default, and listening checks that port
    assert (status["edition"], status["installation_type"], status["build"]) == ("Professional", "Client",
                                                                                 "26300.10075")
    assert status["can_host"] is True and status["listening"] is True and status["enabled"] is True
    assert status["sessions"] == [session]
    assert set(status["sessions"][0]) == {"id", "user", "state", "protocol", "client_name", "client_addr",
                                          "locked", "ours"}


def test_rdp_status_home_and_failing_parts(monkeypatch):
    status_env(monkeypatch, edition="CoreSingleLanguage")

    def boom():
        raise OSError("wts down")

    monkeypatch.setattr(W, "rdp_sessions", boom)
    monkeypatch.setattr(W, "port_listening", lambda p: (_ for _ in ()).throw(OSError("x")))
    status = W.rdp_status_sync()
    assert status["can_host"] is False and status["sessions"] == [] and status["listening"] is False


def test_rdp_port_from_registry(monkeypatch):
    reg = FakeRegistry({("HKLM", W.RDP_TCP_KEY): {}})
    monkeypatch.setattr(W, "registry", reg)
    assert W.rdp_port() == 3389  # missing
    for raw, expected in ((3390, 3390), (0, 3389), (70000, 3389), (3389, 3389)):
        reg.data[("HKLM", W.RDP_TCP_KEY)]["PortNumber"] = raw
        assert W.rdp_port() == expected


def test_rdp_enable_firewall_false_skips_rule_group(monkeypatch):
    reg, fw, added = rdp_env(monkeypatch, deny=1)
    monkeypatch.setattr(W, "edition_info", lambda: {"edition": "Professional"})
    async def main():
        ctx, _rec = make_ctx()
        return await W.rdp_enable(ctx, P.rdp_enable({"firewall": False}))

    status = run(main())
    assert ("dword", "HKLM", W.TS_KEY, "fDenyTSConnections", 0) in reg.writes
    assert fw.calls == []  # EnableRuleGroup never called
    assert added == [("Remotedesktopbenutzer", "PC\\gil")]
    assert status["enabled"] is True and status["firewall_enabled"] is False

    async def default():
        ctx, _rec = make_ctx()
        return await W.rdp_enable(ctx, P.rdp_enable({}))

    run(default())
    assert fw.calls == [(W.NET_FW_PROFILE2_ALL, W.RDP_FW_GROUP, True)]  # firewall: true keeps the old behaviour


def test_tunnel_precheck(monkeypatch):
    reg, _fw, _added = rdp_env(monkeypatch, deny=1)
    reg.data[CV] = {"EditionID": "Core"}
    with pytest.raises(ActionError) as info:
        REAL_PRECHECK()
    assert info.value.code == "not_supported"
    reg.data[CV] = {"EditionID": "Professional"}
    with pytest.raises(ActionError) as info:
        REAL_PRECHECK()
    assert info.value.code == "disabled"
    reg.data[("HKLM", W.TS_KEY)]["fDenyTSConnections"] = 0
    REAL_PRECHECK()


def test_registration(monkeypatch):
    from lpve_agent.actions import build_actions
    from lpve_agent.runtime import Runtime

    rt = Runtime(Config("http://x", "a", "s"), foreground=True)
    monkeypatch.setattr(W, "edition_info", lambda: {"edition": "Professional"})
    win = build_actions(rt, windows=True)
    assert "rdp.tunnel" in win and win["rdp.tunnel"].timeout_for({}) == 25
    assert win["rdp.tunnel"].validate is P.rdp_tunnel
    monkeypatch.setattr(W, "edition_info", lambda: {"edition": "CoreN"})
    assert "rdp.tunnel" not in build_actions(rt, windows=True)
    assert {"rdp.status", "rdp.enable", "rdp.disable"} <= set(build_actions(rt, windows=True))
    assert "rdp.tunnel" not in build_actions(rt, windows=False)


def test_port_listening_fallback(monkeypatch):
    import psutil

    def denied(kind="tcp"):
        raise psutil.AccessDenied()

    monkeypatch.setattr(psutil, "net_connections", denied)
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen()
    port = srv.getsockname()[1]
    try:
        assert W.port_listening(port) is True
    finally:
        srv.close()
    assert W.port_listening(port) is False


# ── the tunnel: local TCP target + local websockets "backend" ────────────────────────────────────────────────


class Env:
    """A loopback TCP server standing in for RDP, and a websockets server standing in for the backend."""

    def __init__(self, mode: str = "pair", sessions=None, port_value=None, **manager_kw) -> None:
        self.mode = mode
        self.sessions = sessions or []
        self.port_value = port_value
        self.manager_kw = manager_kw
        self.targets: asyncio.Queue = asyncio.Queue()
        self.conns: asyncio.Queue = asyncio.Queue()
        self.requests = []
        self.target_writers = []

    def process_request(self, connection, request):
        self.requests.append(request)
        if self.mode == "http403":
            return connection.respond(HTTPStatus.FORBIDDEN, "no\n")
        if request.headers.get("Authorization") != f"Bearer agent-1.{SECRET}":
            return connection.respond(HTTPStatus.UNAUTHORIZED, "bad credentials\n")
        return None

    async def handler(self, ws):
        if self.mode == "close4401":
            await ws.close(4401, "bad token")
            return
        if self.mode == "pair":
            await ws.send(json.dumps({"type": "paired"}))
        elif self.mode == "binary_first":
            await ws.send(b"\x03\x00")
        await self.conns.put(ws)
        await ws.wait_closed()

    async def on_target(self, reader, writer):
        self.target_writers.append(writer)
        await self.targets.put((reader, writer))

    async def __aenter__(self):
        self.tcp = await asyncio.start_server(self.on_target, "127.0.0.1", 0)
        self.tcp_port = self.tcp.sockets[0].getsockname()[1]
        self.ws_server = await serve(self.handler, "127.0.0.1", 0, process_request=self.process_request)
        ws_port = self.ws_server.sockets[0].getsockname()[1]
        self.cfg = Config(f"http://127.0.0.1:{ws_port}", "agent-1", SECRET)
        port_value = self.tcp_port if self.port_value is None else self.port_value
        kw = {"paired_timeout_s": 2.0} | self.manager_kw
        self.manager = RT.TunnelManager(self.cfg, sessions=lambda: list(self.sessions), port=lambda: port_value, **kw)
        self.rec = Recorder()
        self.disp = Dispatcher({"rdp.tunnel": ActionSpec("rdp.tunnel", W.make_rdp_tunnel(None, self.manager),
                                                         P.rdp_tunnel, 25)}, self.rec, output_interval=0.01)
        return self

    async def __aexit__(self, *exc):
        await self.manager.close_all()
        self.ws_server.close()
        await self.ws_server.wait_closed()
        self.tcp.close()
        for writer in self.target_writers:  # Server.wait_closed() waits for its connections (3.12+)
            writer.close()
        await asyncio.wait_for(self.tcp.wait_closed(), 5)

    async def request(self, job="j1", sid=SID, token=TOKEN, **extra):
        await self.disp.handle_request({"type": "request", "id": job, "action": "rdp.tunnel",
                                        "params": {"session_id": sid, "token": token, **extra}})

    async def result(self, job="j1", timeout=10):
        return await self.rec.wait_result(job, timeout)


@pytest.fixture(autouse=True)
def no_precheck(monkeypatch):
    monkeypatch.setattr(W, "tunnel_precheck", lambda: None)


async def _recv_bytes(ws, total: int, frames: list[int]) -> bytes:
    buf = bytearray()
    while len(buf) < total:
        msg = await asyncio.wait_for(ws.recv(), 10)
        assert isinstance(msg, bytes)
        frames.append(len(msg))
        buf += msg
    return bytes(buf)


def test_tunnel_relays_both_ways_and_backend_close_closes_tcp():
    async def main():
        async with Env() as env:
            await env.request(host="evil.example", port=22)  # unknown keys dropped
            res = await env.result()
            assert res["ok"], res
            assert res["result"] == {"connected": True, "port": env.tcp_port}
            req = env.requests[0]
            assert req.path == f"/ws/agent/tunnel/{SID}"
            assert req.headers["Authorization"] == f"Bearer agent-1.{SECRET}"
            assert req.headers["X-LPVE-Tunnel"] == TOKEN
            assert req.headers["User-Agent"] == f"lpve-agent/{__version__}"
            ws = await asyncio.wait_for(env.conns.get(), 5)
            reader, writer = await asyncio.wait_for(env.targets.get(), 5)
            assert env.manager.in_use == 1

            # backend → target: small frames and one 1 MiB frame (the cap)
            await ws.send(b"\x03\x00\x00\x13hello-x224")
            assert await asyncio.wait_for(reader.readexactly(14), 5) == b"\x03\x00\x00\x13hello-x224"
            big = os.urandom(1_048_576)
            await ws.send(big)
            assert await asyncio.wait_for(reader.readexactly(len(big)), 10) == big
            burst = [os.urandom(65536) for _ in range(16)]
            for chunk in burst:
                await ws.send(chunk)
            assert await asyncio.wait_for(reader.readexactly(1 << 20), 10) == b"".join(burst)

            # target → backend: a 1 MiB burst arrives intact, in frames of at most 64 KiB
            up = os.urandom(1 << 20)
            writer.write(up)
            await writer.drain()
            frames: list[int] = []
            assert await _recv_bytes(ws, len(up), frames) == up
            assert max(frames) <= 65536

            # backend closes → the agent closes the TCP side
            await ws.close(1000, "viewer_closed")
            assert await asyncio.wait_for(reader.read(), 5) == b""
            for _ in range(100):
                if env.manager.in_use == 0:
                    break
                await asyncio.sleep(0.02)
            assert env.manager.in_use == 0
            writer.close()

    run(main())


def test_tcp_close_closes_ws_1000():
    async def main():
        async with Env() as env:
            await env.request()
            assert (await env.result())["ok"]
            ws = await env.conns.get()
            _reader, writer = await env.targets.get()
            writer.close()
            await asyncio.wait_for(ws.wait_closed(), 5)
            assert ws.close_code == 1000 and ws.close_reason == "target closed"

    run(main())


def test_text_frame_after_paired_closes_1003():
    async def main():
        async with Env() as env:
            await env.request()
            assert (await env.result())["ok"]
            ws = await env.conns.get()
            reader, _writer = await env.targets.get()
            await ws.send("not binary")
            await asyncio.wait_for(ws.wait_closed(), 5)
            assert ws.close_code == 1003
            assert await asyncio.wait_for(reader.read(), 5) == b""

    run(main())


def test_no_paired_is_tunnel_refused_and_closes_tcp():
    async def main():
        async with Env(mode="nopair", paired_timeout_s=0.3) as env:
            await env.request()
            res = await env.result()
            assert res["error"]["code"] == "tunnel_refused" and "pair" in res["error"]["message"]
            reader, _writer = await env.targets.get()
            assert await asyncio.wait_for(reader.read(), 5) == b""
            ws = await env.conns.get()
            await asyncio.wait_for(ws.wait_closed(), 5)
            assert env.manager.in_use == 0

    run(main())


def test_binary_first_frame_is_tunnel_refused():
    async def main():
        async with Env(mode="binary_first") as env:
            await env.request()
            res = await env.result()
            assert res["error"]["code"] == "tunnel_refused"

    run(main())


def test_close_4401_is_tunnel_refused():
    async def main():
        async with Env(mode="close4401") as env:
            await env.request()
            res = await env.result()
            assert res["error"]["code"] == "tunnel_refused" and "4401" in res["error"]["message"]
            reader, _writer = await env.targets.get()
            assert await asyncio.wait_for(reader.read(), 5) == b""

    run(main())


def test_http_refusal_is_tunnel_refused():
    async def main():
        async with Env(mode="http403") as env:
            await env.request()
            res = await env.result()
            assert res["error"]["code"] == "tunnel_refused" and "403" in res["error"]["message"]

    run(main())


def test_cancel_before_pairing():
    async def main():
        async with Env(mode="nopair", paired_timeout_s=10) as env:
            await env.request()
            ws = await asyncio.wait_for(env.conns.get(), 5)
            reader, _writer = await env.targets.get()
            assert env.disp.cancel("j1")
            res = await env.result()
            assert res["error"]["code"] == "cancelled"
            await asyncio.wait_for(ws.wait_closed(), 5)
            assert await asyncio.wait_for(reader.read(), 5) == b""
            assert env.manager.in_use == 0

    run(main())


def test_cap_of_two_then_slot_freed():
    async def main():
        async with Env() as env:
            await env.request("a")
            await env.request("b")
            assert (await env.result("a"))["ok"] and (await env.result("b"))["ok"]
            await env.request("c")
            res = await env.result("c")
            assert res["error"]["code"] == "busy"
            ws = await env.conns.get()
            await ws.close(1000, "viewer_closed")
            for _ in range(100):
                if env.manager.in_use < 2:
                    break
                await asyncio.sleep(0.02)
            await env.request("d")
            assert (await env.result("d"))["ok"]

    run(main())


def test_recheck_refuses_active_session_with_sessions():
    blocking = _s(id=2, user="PC\\bob", client_name="LAPTOP", client_addr="10.0.0.20")
    console = _s(id=1, user="PC\\gil", protocol="console", locked=True)

    async def main():
        async with Env(sessions=[blocking, console]) as env:
            await env.request()
            res = await env.result()
            err = res["error"]
            assert err["code"] == "session_active"
            assert "PC\\bob is active over RDP from LAPTOP (10.0.0.20)" in err["message"]
            assert "PC\\gil is active at the console" in err["message"]
            assert err["sessions"] == [blocking, console]
            assert env.requests == [] and env.targets.empty()  # nothing dialled

    run(main())


def test_recheck_allows_ours_and_disconnected():
    ours = _s(id=2, client_name="LPVE-WEB", client_addr="127.0.0.1", ours=True)
    gone = _s(id=3, state="disconnected", protocol="console")

    async def main():
        async with Env(sessions=[ours, gone]) as env:
            await env.request()
            assert (await env.result())["ok"]

    run(main())


def test_unreachable_when_nothing_listens():
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    closed_port = probe.getsockname()[1]
    probe.close()

    async def main():
        async with Env(port_value=closed_port) as env:
            await env.request()
            res = await env.result()
            assert res["error"] == {"code": "unreachable",
                                    "message": f"Remote Desktop isn't listening on 127.0.0.1:{closed_port}"}
            assert env.requests == []  # no tunnel socket without a target

    run(main())


@pytest.mark.parametrize("raw,expected", [(3390, 3390), (None, 3389), (0, 3389), (70000, 3389)])
def test_always_dials_loopback_with_registry_port(raw, expected):
    dialled = []

    async def fake_connect(host, port):
        dialled.append((host, port))
        raise ConnectionRefusedError()

    async def main():
        mgr = RT.TunnelManager(Config("http://10.9.9.9:8000", "a", "s"), sessions=lambda: [], port=lambda: raw,
                               tcp_connect=fake_connect)
        with pytest.raises(ActionError) as info:
            await mgr.open(SID, TOKEN)
        assert info.value.code == "unreachable"

    run(main())
    assert dialled == [("127.0.0.1", expected)]


def test_close_all_closes_1001_and_refuses_new():
    async def main():
        async with Env() as env:
            await env.request()
            assert (await env.result())["ok"]
            ws = await env.conns.get()
            await env.manager.close_all()
            await asyncio.wait_for(ws.wait_closed(), 5)
            assert ws.close_code == 1001
            with pytest.raises(ActionError):
                await env.manager.open(SID, TOKEN)

    run(main())


def test_close_all_tunnels_module_helper():
    async def main():
        async with Env() as env:
            await env.request()
            assert (await env.result())["ok"]
            ws = await env.conns.get()
            await RT.close_all_tunnels()
            await asyncio.wait_for(ws.wait_closed(), 5)
            assert ws.close_code == 1001

    run(main())


def test_max_duration_closes_both():
    async def main():
        async with Env(max_duration_s=0.3) as env:
            await env.request()
            assert (await env.result())["ok"]
            ws = await env.conns.get()
            reader, _writer = await env.targets.get()
            await asyncio.wait_for(ws.wait_closed(), 5)
            assert ws.close_code == 1000 and ws.close_reason == "max duration"
            assert await asyncio.wait_for(reader.read(), 5) == b""

    run(main())


def test_token_and_data_never_logged(caplog):
    ws_logger = logging.getLogger("websockets")
    old = ws_logger.level
    ws_logger.setLevel(logging.WARNING)  # as logsetup does in the agent
    caplog.set_level(logging.DEBUG)
    marker = b"SECRET-PAYLOAD-123"

    async def main():
        async with Env() as env:
            await env.request()
            assert (await env.result())["ok"]
            ws = await env.conns.get()
            reader, writer = await env.targets.get()
            await ws.send(marker)
            await reader.readexactly(len(marker))
            writer.write(marker)
            await writer.drain()
            await ws.recv()
            await ws.close(1000, "viewer_closed")
            await asyncio.wait_for(reader.read(), 5)
            for _ in range(100):
                if env.manager.in_use == 0:
                    break
                await asyncio.sleep(0.02)

    try:
        run(main())
    finally:
        ws_logger.setLevel(old)
    text = caplog.text
    assert TOKEN not in text and SECRET not in text and marker.decode() not in text
    assert SID not in text and SID[:8] in text  # only the first 8 chars of the session id
    assert "rdp tunnel" in text and "open" in text and "closed" in text
