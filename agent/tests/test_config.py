from __future__ import annotations

import json

import pytest

from lpve_agent.config import (
    Config,
    ConfigError,
    check_transport,
    config_from_dict,
    is_private_address,
    load_config,
    normalize_server_url,
    save_config,
    ws_url,
)


def test_normalize_and_ws_url():
    assert normalize_server_url(" http://10.0.0.5:8000/ ") == "http://10.0.0.5:8000"
    assert normalize_server_url("HTTPS://pve.lab/api/") == "https://pve.lab/api"
    assert ws_url("http://10.0.0.5:8000") == "ws://10.0.0.5:8000/ws/agent"
    assert ws_url("https://pve.lab/api") == "wss://pve.lab/api/ws/agent"


@pytest.mark.parametrize("bad", ["", "ftp://x", "10.0.0.5:8000", "http://", "http://u:p@host", "http://h:99999"])
def test_normalize_rejects(bad):
    with pytest.raises(ConfigError):
        normalize_server_url(bad)


def test_private_addresses():
    assert is_private_address("10.0.0.5")
    assert is_private_address("192.168.1.1")
    assert is_private_address("127.0.0.1")
    assert is_private_address("fe80::1%eth0")
    assert not is_private_address("8.8.8.8")
    assert not is_private_address("not-an-ip")


def test_check_transport():
    check_transport("https://8.8.8.8", insecure=False)
    check_transport("http://10.0.0.5:8000", insecure=False)
    check_transport("http://pve.home.lab", insecure=False, resolve=lambda h: ["10.0.0.100"])
    with pytest.raises(ConfigError):
        check_transport("http://8.8.8.8", insecure=False)
    with pytest.raises(ConfigError):
        check_transport("http://example.org", insecure=False, resolve=lambda h: ["93.184.216.34"])
    with pytest.raises(ConfigError):
        check_transport("http://nowhere.invalid", insecure=False, resolve=lambda h: [])
    check_transport("http://8.8.8.8", insecure=True)


def test_config_roundtrip(tmp_path):
    path = tmp_path / "sub" / "config.json"
    cfg = Config("http://10.0.0.5:8000", "abc-123", "s3cret-value", verify_tls=False)
    save_config(path, cfg, restrict=False)
    data = json.loads(path.read_text())
    assert data["agent_secret"] == "s3cret-value"
    assert load_config(path) == cfg
    assert not path.with_name("config.json.tmp").exists()


def test_config_with_bom(tmp_path):
    path = tmp_path / "c.json"
    path.write_bytes(b"\xef\xbb\xbf" + json.dumps({"server_url": "http://x", "agent_id": "a", "agent_secret": "s"}).encode())
    assert load_config(path).agent_id == "a"


def test_config_validation(tmp_path):
    with pytest.raises(ConfigError):
        load_config(tmp_path / "missing.json")
    (tmp_path / "bad.json").write_text("{not json")
    with pytest.raises(ConfigError):
        load_config(tmp_path / "bad.json")
    with pytest.raises(ConfigError):
        config_from_dict({"server_url": "http://x", "agent_id": "", "agent_secret": "s"})
    with pytest.raises(ConfigError):
        config_from_dict({"server_url": "http://x", "agent_id": "a.b", "agent_secret": "s"})
    with pytest.raises(ConfigError):
        config_from_dict([1, 2])
    cfg = config_from_dict({"server_url": "http://x/", "agent_id": "a", "agent_secret": "s", "extra": 1})
    assert cfg.server_url == "http://x" and cfg.verify_tls is True and cfg.insecure is False


def test_bearer_and_redacted():
    cfg = Config("http://x", "id1", "sec")
    assert cfg.bearer() == "Bearer id1.sec"
    assert cfg.redacted()["agent_secret"] == "***"


def test_log_redaction(tmp_path):
    import logging

    from lpve_agent.logsetup import clip, register_secret, setup_logging

    log_file = tmp_path / "agent.log"
    setup_logging(log_file)
    register_secret("TOPSECRET123")
    logging.getLogger("t").info("header Bearer id.%s sent", "TOPSECRET123")
    for h in logging.getLogger().handlers:
        h.flush()
    text = log_file.read_text()
    assert "TOPSECRET123" not in text and "Bearer id.***" in text
    assert len(clip("x" * 500)) < 260
    for h in list(logging.getLogger().handlers):
        logging.getLogger().removeHandler(h)
        h.close()
