"""``enroll``: trade a one-time token for agent credentials (contract §2.3, §4.3)."""

from __future__ import annotations

import json
import logging
import socket
import ssl
import urllib.error
import urllib.request
from typing import Any, Callable

from . import __version__, hostinfo
from .config import Config, ConfigError, check_transport, http_url, normalize_server_url

log = logging.getLogger(__name__)


class EnrollError(Exception):
    pass


def enroll_payload(token: str) -> dict[str, Any]:
    macs, _ips = hostinfo.collect_network()
    return {"token": token, "hostname": socket.gethostname(), "os": hostinfo.OS_KEY, "macs": macs}


def post_json(url: str, body: dict[str, Any], verify_tls: bool, timeout: float = 30) -> dict[str, Any]:
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        method="POST",
        headers={"Content-Type": "application/json", "User-Agent": f"lpve-agent/{__version__}"},
    )
    context = None
    if url.startswith("https://") and not verify_tls:
        context = ssl.create_default_context()
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=context) as resp:
            reply = json.loads(resp.read(1_000_000).decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code == 401:
            raise EnrollError("the enrollment token was rejected (wrong, expired or used up)") from None
        raise EnrollError(f"server answered HTTP {exc.code}") from None
    except (urllib.error.URLError, OSError) as exc:
        raise EnrollError(f"cannot reach the server: {getattr(exc, 'reason', exc)}") from None
    except ValueError:
        raise EnrollError("server reply is not JSON") from None
    if not isinstance(reply, dict):
        raise EnrollError("unexpected server reply")
    return reply


def enroll(
    server: str,
    token: str,
    *,
    verify_tls: bool = True,
    insecure: bool = False,
    post: Callable[[str, dict[str, Any], bool], dict[str, Any]] = post_json,
) -> Config:
    server_url = normalize_server_url(server)
    check_transport(server_url, insecure)
    reply = post(http_url(server_url, "/agents/enroll"), enroll_payload(token), verify_tls)
    agent_id, secret = reply.get("agent_id"), reply.get("agent_secret")
    if not isinstance(agent_id, str) or not isinstance(secret, str) or not agent_id or not secret:
        raise EnrollError("server reply lacks agent_id / agent_secret")
    if "." in agent_id:
        raise ConfigError("server sent an agent_id containing '.'")
    return Config(server_url=server_url, agent_id=agent_id, agent_secret=secret, verify_tls=verify_tls, insecure=insecure)
