"""Phase 2: param validation, registry value coercion/validation, privacy map, action registration."""

from __future__ import annotations

import base64

import pytest

from lpve_agent import params as P
from lpve_agent import winreg_util as R
from lpve_agent.protocol import ActionError


def test_firewall_set_params():
    assert P.firewall_set({"profile": "Public", "enabled": False}) == {"profile": "Public", "enabled": False}
    assert P.firewall_set({"profile": "All", "inbound": "Block", "outbound": "Allow"}) == {
        "profile": "All", "inbound": "Block", "outbound": "Allow"}
    with pytest.raises(ActionError):
        P.firewall_set({"profile": "Nope"})
    with pytest.raises(ActionError):
        P.firewall_set({"profile": "Public"})  # nothing to change
    with pytest.raises(ActionError):
        P.firewall_set({"profile": "Public", "inbound": "Maybe"})


def test_registry_params():
    s = P.registry_set({"hive": "hklm", "path": "\\SOFTWARE\\X", "name": "N", "type": "dword", "value": 5})
    assert s == {"hive": "HKLM", "path": "SOFTWARE\\X", "name": "N", "type": "dword", "value": 5}
    assert P.registry_get({"hive": "HKCU", "path": "Env"}) == {"hive": "HKCU", "path": "Env", "name": None}
    with pytest.raises(ActionError):
        P.registry_set({"hive": "BAD", "path": "X", "name": "N", "type": "dword", "value": 1})
    with pytest.raises(ActionError):
        P.registry_set({"hive": "HKLM", "path": "X", "name": "N", "type": "float", "value": 1})
    with pytest.raises(ActionError):
        P.registry_set({"hive": "HKLM", "path": "X", "name": "N", "type": "dword"})  # no value


def test_privacy_and_apps_params():
    assert P.privacy_set({"setting": "telemetry", "enabled": True}) == {"setting": "telemetry", "enabled": True}
    with pytest.raises(ActionError):
        P.privacy_set({"setting": "nope", "enabled": True})
    assert P.apps_install({"id": "  Mozilla.Firefox  "}) == {"id": "Mozilla.Firefox"}
    assert P.apps_execute({"path": "C:/x.exe", "args": ["-q"]})["in_user_session"] is True
    with pytest.raises(ActionError):
        P.apps_execute({"path": "C:/x.exe", "args": [1]})


def test_registry_coerce():
    assert R._coerce("dword", 7) == 7
    assert R._coerce("string", "hi") == "hi"
    assert R._coerce("multi", ["a", "b"]) == ["a", "b"]
    assert R._coerce("binary", base64.b64encode(b"\x01\x02").decode()) == b"\x01\x02"
    with pytest.raises(ActionError):
        R._coerce("dword", "x")
    with pytest.raises(ActionError):
        R._coerce("string", 5)
    with pytest.raises(ActionError):
        R._coerce("binary", "not base64!!")


def test_registry_jsonable_and_hive():
    assert R._jsonable(b"\x00\x01") == base64.b64encode(b"\x00\x01").decode()
    assert R.canon_hive("hklm") == "HKEY_LOCAL_MACHINE"
    assert R.short_hive("HKEY_CURRENT_USER") == "HKCU"
    with pytest.raises(ActionError):
        R.canon_hive("nope")


def test_privacy_map_consistent():
    from lpve_agent.actions import windows_system as WS

    for key, spec in WS.PRIVACY.items():
        assert spec["hive"] in ("HKLM", "HKCU")
        assert spec["type"] in R.VALUE_TYPES
        assert "on" in spec and "off" in spec and spec["label"]
    assert set(WS.PRIVACY) == set(P.PRIVACY_KEYS)


def test_phase2_actions_registered():
    from lpve_agent.actions import build_actions
    from lpve_agent.config import Config
    from lpve_agent.runtime import Runtime

    win = set(build_actions(Runtime(Config("http://x", "a", "s"), foreground=True), windows=True))
    expected = {"firewall.get", "firewall.set", "registry.get", "registry.set", "registry.delete",
                "privacy.get", "privacy.set", "apps.list", "apps.install", "apps.uninstall", "apps.execute"}
    assert expected <= win
    linux = set(build_actions(Runtime(Config("http://x", "a", "s"), foreground=True), windows=False))
    assert not (expected & linux)  # Windows only
