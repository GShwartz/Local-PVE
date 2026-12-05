"""Pure helpers: host facts, screenshots, Linux bits, enrollment, service unit."""

from __future__ import annotations

import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace

import pytest

from lpve_agent import hostinfo, protocol, screenshot
from lpve_agent.actions import linux
from lpve_agent.config import ConfigError
from lpve_agent.protocol import ActionError


def test_normalize_mac():
    assert hostinfo.normalize_mac("BC-24-11-AA-BB-CC") == "bc:24:11:aa:bb:cc"
    assert hostinfo.normalize_mac("bc24.11aa.bbcc") == "bc:24:11:aa:bb:cc"
    assert hostinfo.normalize_mac("00:00:00:00:00:00") is None
    assert hostinfo.normalize_mac("zz") is None
    assert hostinfo.normalize_mac(None) is None  # type: ignore[arg-type]


def test_usable_ip():
    assert hostinfo.usable_ip("10.0.0.51") == "10.0.0.51"
    for addr in ["127.0.0.1", "169.254.1.1", "fe80::1%12", "::1", "0.0.0.0", "224.0.0.1", "junk"]:
        assert hostinfo.usable_ip(addr) is None
    assert hostinfo.usable_ip("2001:db8::5") == "2001:db8::5"


def test_collect_network_filters():
    link = getattr(hostinfo.psutil, "AF_LINK", -1)
    A = lambda fam, addr: SimpleNamespace(family=fam, address=addr)  # noqa: E731
    addrs = {
        "eth0": [A(link, "BC-24-11-AA-BB-CC"), A(socket.AF_INET, "10.0.0.51"), A(socket.AF_INET6, "fe80::1"),
                 A(socket.AF_INET6, "2001:db8::1")],
        "lo": [A(link, "00:00:00:00:00:00"), A(socket.AF_INET, "127.0.0.1")],
        "down0": [A(link, "aa:bb:cc:dd:ee:ff"), A(socket.AF_INET, "10.9.9.9")],
    }
    stats = {"eth0": SimpleNamespace(isup=True), "lo": SimpleNamespace(isup=True), "down0": SimpleNamespace(isup=False)}
    macs, ips = hostinfo.collect_network(addrs, stats)
    assert macs == ["bc:24:11:aa:bb:cc"]
    assert ips == ["10.0.0.51", "2001:db8::1"]


def test_os_release_and_product_name():
    rel = hostinfo.parse_os_release('NAME="Ubuntu"\nVERSION_ID="24.04"\n# c\nPRETTY_NAME=\'Ubuntu 24.04 LTS\'\nID=ubuntu\n')
    assert rel == {"NAME": "Ubuntu", "VERSION_ID": "24.04", "PRETTY_NAME": "Ubuntu 24.04 LTS", "ID": "ubuntu"}
    assert hostinfo.windows_product_name("Windows 10 Pro", 26100) == "Windows 11 Pro"
    assert hostinfo.windows_product_name("Windows 10 Pro", 19045) == "Windows 10 Pro"
    assert hostinfo.windows_product_name("Windows Server 2022 Standard", 20348) == "Windows Server 2022 Standard"


def test_pick_linux_console_user():
    users = [{"name": "ssh-user", "terminal": "pts/0", "host": "10.0.0.2"}, {"name": "gil", "terminal": ":0", "host": ""}]
    assert hostinfo.pick_linux_console_user(users) == "gil"
    assert hostinfo.pick_linux_console_user([{"name": "a", "terminal": "pts/1"}, {"name": "b", "terminal": "tty1"}]) == "b"
    assert hostinfo.pick_linux_console_user([]) is None


def test_iso_utc():
    assert hostinfo.iso_utc(0) == "1970-01-01T00:00:00Z"


def test_protocol_messages():
    assert protocol.result_error("1", "weird", "m")["error"]["code"] == "failed"
    assert protocol.decode("[1]") is None and protocol.decode("{") is None and protocol.decode('{"type":1}') is None
    assert protocol.decode(b'{"type":"cancel","id":"x","extra":1}')["id"] == "x"
    assert ActionError("bogus", "m").code == "failed"


def test_scale_and_png():
    import mss.tools

    w, h = 8, 4
    rgb = bytes((x * 30) % 256 for x in range(w * h * 3))
    same, sw, sh = screenshot.scale_rgb(rgb, w, h, 10)
    assert (same, sw, sh) == (rgb, w, h)
    small, nw, nh = screenshot.scale_rgb(rgb, w, h, 4)
    assert (nw, nh) == (4, 2) and len(small) == 4 * 2 * 3
    assert small[:3] == rgb[:3]  # top-left pixel kept
    png = mss.tools.to_png(small, (nw, nh))
    assert screenshot.png_size(png) == (4, 2)
    with pytest.raises(ValueError):
        screenshot.png_size(b"nope")
    res = screenshot.to_result(png)
    assert res["mime"] == "image/png" and res["width"] == 4


def test_encode_fitting_scales_until_small():
    import os

    w, h = 2560, 40
    noise = os.urandom(w * h * 3)  # incompressible
    png = screenshot.encode_fitting(noise, w, h, max_bytes=200_000)
    width, _ = screenshot.png_size(png)
    assert width <= 1920 and len(png) <= 200_000
    with pytest.raises(ActionError):
        screenshot.encode_fitting(noise, w, h, max_bytes=100)


def test_linux_display_and_screenshot(monkeypatch):
    assert linux.display_kind({}) is None
    assert linux.display_kind({"DISPLAY": ":0"}) == "x11"
    assert linux.display_kind({"WAYLAND_DISPLAY": "wayland-0"}) == "wayland"
    assert linux.has_display({"DISPLAY": ":0", "WAYLAND_DISPLAY": "w"})
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    import asyncio

    with pytest.raises(ActionError) as info:
        asyncio.run(linux.screenshot(None, {}))
    assert info.value.code == "not_supported"


def test_linux_sysinfo_extra(tmp_path):
    rel = tmp_path / "os-release"
    rel.write_text('ID=debian\nVERSION_ID="12"\nPRETTY_NAME="Debian GNU/Linux 12 (bookworm)"\n')
    assert linux.sysinfo_extra(rel)["distro"] == {"id": "debian", "version_id": "12", "name": "Debian GNU/Linux 12 (bookworm)"}


def test_linux_action_table(monkeypatch):
    from lpve_agent.actions import build_actions
    from lpve_agent.config import Config
    from lpve_agent.runtime import Runtime

    cfg = Config("http://x", "a", "s")
    monkeypatch.setattr(linux, "has_display", lambda env=None: False)
    names = set(build_actions(Runtime(cfg, foreground=False), windows=False))
    assert names == {"ping", "sysinfo", "processes.list", "processes.kill", "power.reboot", "shell.run",
                     "fs.list", "fs.read", "fs.write", "script.run", "net.scan"}
    monkeypatch.setattr(linux, "has_display", lambda env=None: True)
    assert "screenshot" in build_actions(Runtime(cfg, foreground=True), windows=False)
    win = set(build_actions(Runtime(cfg, foreground=True), windows=True))
    assert {"winupdate.status", "winupdate.run", "rdp.enable", "startup.set", "anydesk.launch", "screenshot"} <= win
    assert "agent.update" not in win  # foreground: no self-update


def test_systemd_unit():
    from lpve_agent.service_linux import render_unit

    unit = render_unit("/opt/lpve-agent/venv/bin/python")
    assert "ExecStart=/opt/lpve-agent/venv/bin/python -m lpve_agent run" in unit and "Restart=always" in unit
    with pytest.raises(ValueError):
        render_unit("/bad path/python")


class _EnrollHandler(BaseHTTPRequestHandler):
    seen: list = []

    def do_POST(self):  # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        _EnrollHandler.seen.append((self.path, body))
        if body["token"] == "good":
            reply = json.dumps({"agent_id": "id-1", "agent_secret": "sec-1"}).encode()
            self.send_response(200)
        else:
            reply = b'{"detail":"bad token"}'
            self.send_response(401)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(reply)))
        self.end_headers()
        self.wfile.write(reply)

    def log_message(self, *args):
        pass


def test_enroll_against_fake_server(tmp_path):
    from lpve_agent.config import load_config, save_config
    from lpve_agent.enroll import EnrollError, enroll

    server = HTTPServer(("127.0.0.1", 0), _EnrollHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/"
        cfg = enroll(url, "good")
        path, body = _EnrollHandler.seen[-1]
        assert path == "/agents/enroll"
        assert set(body) == {"token", "hostname", "os", "macs"}
        assert cfg.agent_id == "id-1" and cfg.agent_secret == "sec-1" and cfg.server_url == url.rstrip("/")
        save_config(tmp_path / "c.json", cfg, restrict=False)
        assert load_config(tmp_path / "c.json") == cfg
        with pytest.raises(EnrollError, match="rejected"):
            enroll(url, "bad")
    finally:
        server.shutdown()
        server.server_close()
    with pytest.raises(ConfigError):
        enroll("http://8.8.8.8:1", "good", post=lambda *a: {})
    with pytest.raises(EnrollError):
        enroll("http://10.0.0.1:1", "good", post=lambda *a: {"agent_id": "x"})


def test_unit_file_matches_template():
    from pathlib import Path

    from lpve_agent.service_linux import render_unit

    shipped = (Path(__file__).resolve().parent.parent / "install" / "lpve-agent.service").read_text()
    assert render_unit("/opt/lpve-agent/venv/bin/python") == shipped
