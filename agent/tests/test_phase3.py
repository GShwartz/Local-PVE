"""Phase 3: network scan helpers, security audit normalization, action registration."""

from __future__ import annotations

from lpve_agent import netscan
from lpve_agent import params as P


def test_subnet_and_mac():
    net = netscan.subnet_for("10.0.0.110")
    assert str(net) == "10.0.0.0/24"
    assert len(list(net.hosts())) == 254
    assert netscan.normalize_mac("AA-BB-CC-DD-EE-FF") == "aa:bb:cc:dd:ee:ff"
    assert netscan.normalize_mac("aa:bb:cc:dd:ee:ff") == "aa:bb:cc:dd:ee:ff"


def test_neighbor_parse(monkeypatch):
    # Windows `arp -a` style and Linux `ip neigh` style both parse through the same regexes.
    win = "Interface: 10.0.0.10 --- 0x5\n  Internet Address      Physical Address      Type\n" \
          "  10.0.0.1          48-55-5e-81-83-a2     dynamic\n  10.0.0.255        ff-ff-ff-ff-ff-ff     static\n"
    lin = "10.0.0.1 dev eth0 lladdr 48:55:5e:81:83:a2 REACHABLE\n10.0.0.3 dev eth0 lladdr f2:3d:8a:e9:97:8b STALE\n"

    class R:
        def __init__(self, out):
            self.stdout = out

    monkeypatch.setattr(netscan.subprocess, "run", lambda *a, **k: R(win))
    t = netscan.neighbor_table()
    assert t.get("10.0.0.1") == "48:55:5e:81:83:a2"
    assert "10.0.0.255" not in t  # broadcast mac filtered

    monkeypatch.setattr(netscan.subprocess, "run", lambda *a, **k: R(lin))
    t = netscan.neighbor_table()
    assert t == {"10.0.0.1": "48:55:5e:81:83:a2", "10.0.0.3": "f2:3d:8a:e9:97:8b"}


def test_scan_merges(monkeypatch):
    monkeypatch.setattr(netscan, "primary_ipv4", lambda: "192.168.1.50")
    monkeypatch.setattr(netscan, "ping", lambda ip, timeout_ms=500: ip in ("192.168.1.1", "192.168.1.50"))
    monkeypatch.setattr(netscan, "neighbor_table", lambda: {"192.168.1.1": "aa:bb:cc:dd:ee:01", "192.168.1.9": "aa:bb:cc:dd:ee:09"})
    r = netscan.scan()
    ips = {d["ip"]: d for d in r["devices"]}
    assert r["subnet"] == "192.168.1.0/24" and r["self_ip"] == "192.168.1.50"
    assert ips["192.168.1.1"]["mac"] == "aa:bb:cc:dd:ee:01" and ips["192.168.1.1"]["reachable"]
    assert ips["192.168.1.9"]["mac"] == "aa:bb:cc:dd:ee:09" and not ips["192.168.1.9"]["reachable"]  # arp-only
    assert ips["192.168.1.50"]["is_self"] is True


def test_scan_fills_own_mac(monkeypatch):
    # The agent's own IP is never in its ARP table; its MAC comes from the local interface (seen live on the VM).
    import socket
    from types import SimpleNamespace as NS

    import psutil

    link = getattr(psutil, "AF_LINK", -1)
    monkeypatch.setattr(psutil, "net_if_addrs", lambda: {
        "lo": [NS(family=socket.AF_INET, address="127.0.0.1")],
        "eth0": [NS(family=link, address="00-0C-29-DB-B5-AB"), NS(family=socket.AF_INET, address="192.168.1.50")],
    })
    assert netscan.own_mac("192.168.1.50") == "00:0c:29:db:b5:ab"
    assert netscan.own_mac("192.168.1.99") is None
    monkeypatch.setattr(netscan, "primary_ipv4", lambda: "192.168.1.50")
    monkeypatch.setattr(netscan, "ping", lambda ip, timeout_ms=500: ip in ("192.168.1.1", "192.168.1.50"))
    monkeypatch.setattr(netscan, "neighbor_table", lambda: {"192.168.1.1": "aa:bb:cc:dd:ee:01"})
    ips = {d["ip"]: d for d in netscan.scan()["devices"]}
    assert ips["192.168.1.50"]["mac"] == "00:0c:29:db:b5:ab" and ips["192.168.1.50"]["is_self"]
    assert ips["192.168.1.1"]["mac"] == "aa:bb:cc:dd:ee:01"


def test_reverse_dns_leaves_default_timeout(monkeypatch):
    import socket

    before = socket.getdefaulttimeout()
    monkeypatch.setattr(socket, "gethostbyaddr", lambda ip: ("host.lab", [], [ip]))
    assert netscan.reverse_dns("10.0.0.1") == "host.lab"
    monkeypatch.setattr(socket, "gethostbyaddr", lambda ip: (_ for _ in ()).throw(socket.herror("nope")))
    assert netscan.reverse_dns("10.0.0.2") is None
    assert socket.getdefaulttimeout() == before


def test_net_scan_param():
    assert P.net_scan({"resolve_names": True}) == {"resolve_names": True}
    assert P.net_scan({}) == {"resolve_names": False}


def test_security_audit_normalizes_single_items(monkeypatch):
    from lpve_agent.actions import windows_system as WS

    # ConvertTo-Json collapses a single-element list to an object; the action re-wraps it.
    monkeypatch.setattr(WS, "_ps_json", lambda s, timeout=120: {
        "os": {"name": "Windows 11 Pro"},
        "firewall": {"name": "Domain", "enabled": True},  # single -> object
        "local_admins": "Administrator",                  # single -> string
        "listening_ports": [{"port": 445}],
        "pending_reboot": {"pending": False, "reasons": []},
    })
    r = WS.security_audit_sync()
    assert isinstance(r["firewall"], list) and r["firewall"][0]["name"] == "Domain"
    assert r["local_admins"] == ["Administrator"]
    assert isinstance(r["listening_ports"], list)


def test_phase3_registration():
    from lpve_agent.actions import build_actions
    from lpve_agent.config import Config
    from lpve_agent.runtime import Runtime

    win = set(build_actions(Runtime(Config("http://x", "a", "s"), foreground=True), windows=True))
    linux = set(build_actions(Runtime(Config("http://x", "a", "s"), foreground=True), windows=False))
    assert "net.scan" in win and "net.scan" in linux       # cross-platform
    assert "security.audit" in win and "security.audit" not in linux  # Windows only
