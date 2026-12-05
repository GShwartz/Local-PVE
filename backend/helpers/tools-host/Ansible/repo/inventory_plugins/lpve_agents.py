# Local-PVE agents as an Ansible inventory.
from __future__ import annotations

DOCUMENTATION = r"""
name: lpve_agents
short_description: Machines running the Local-PVE agent
description:
  - Signs in to the Local-PVE backend in Agent mode, lists its agents (GET /agents) and signs out.
  - One host per agent, named after the agent (or its hostname). C(ansible_host) is the first
    IPv4 the agent reports.
  - Groups C(agents), C(windows), C(linux), C(agents_online), C(agents_offline), C(protected)
    (hosts named in O(protected_hosts)), and C(agent_vm) (agents running in a Proxmox VM).
  - Host variables C(lpve_agent_id), C(lpve_agent_online), C(lpve_agent_version), C(lpve_os),
    C(lpve_os_name), C(lpve_os_version), C(lpve_hostname), C(lpve_ips), C(lpve_macs),
    C(lpve_current_user), C(lpve_vm) (Proxmox node/vmid/name when matched), C(lpve_capabilities).
options:
  plugin:
    description: Marks this file as a source for this plugin.
    required: true
    choices: [lpve_agents]
  url:
    description: Local-PVE backend URL, e.g. http://10.0.0.5:8000.
    type: str
    env: [{name: LPVE_URL}]
  username:
    description: Account to sign in with (a Proxmox user, a local agent account, or a legacy app user).
    type: str
    env: [{name: LPVE_USER}]
  password:
    description: Its password.
    type: str
    env: [{name: LPVE_PASSWORD}]
  validate_certs:
    description: Check the backend's TLS certificate (only matters for https).
    type: bool
    default: true
    env: [{name: LPVE_VALIDATE_CERTS}]
  online_only:
    description: Leave out agents that are not connected right now.
    type: bool
    default: false
  name_by:
    description: Name hosts after the agent's display name or its hostname.
    type: str
    choices: [name, hostname]
    default: name
  protected_hosts:
    description: Agent names or hostnames (case ignored) to put in the C(protected) group.
    type: list
    elements: str
    default: []
  timeout:
    description: Seconds per request.
    type: int
    default: 20
extends_documentation_fragment:
  - constructed
"""

EXAMPLES = r"""
# agents.lpve_agents.yml
plugin: lpve_agents
online_only: true
protected_hosts: [MY-WORKSTATION]
keyed_groups:
  - key: lpve_os_name
    prefix: os
"""

import ipaddress
import json
import re
from urllib.parse import urlencode

from ansible.errors import AnsibleParserError
from ansible.module_utils.urls import open_url
from ansible.plugins.inventory import BaseInventoryPlugin, Constructable

_SAFE = re.compile(r"[^A-Za-z0-9_.-]+")


def _first_ipv4(ips):
    for ip in ips or []:
        try:
            addr = ipaddress.ip_address(str(ip).split("%", 1)[0])
        except ValueError:
            continue
        if addr.version == 4 and not (addr.is_loopback or addr.is_link_local):
            return str(addr)
    return None


class InventoryModule(BaseInventoryPlugin, Constructable):
    NAME = "lpve_agents"

    def verify_file(self, path):
        return super().verify_file(path) and path.endswith(("lpve_agents.yml", "lpve_agents.yaml"))

    def _request(self, method, path, query=None, body=None):
        url = self.base + path + ("?" + urlencode(query) if query else "")
        data = json.dumps(body) if body is not None else None
        headers = {"Accept": "application/json"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        try:
            resp = open_url(url, data=data, method=method, headers=headers,
                            validate_certs=self.get_option("validate_certs"),
                            timeout=self.get_option("timeout"))
            raw = resp.read()
        except Exception as e:  # HTTPError, URLError, socket errors
            detail = ""
            if hasattr(e, "read"):
                try:
                    detail = json.loads(e.read()).get("detail", "")
                except Exception:
                    pass
            raise AnsibleParserError(f"lpve_agents: {method} {path} failed: {e} {detail}".strip())
        return json.loads(raw) if raw.strip() else None

    def parse(self, inventory, loader, path, cache=True):
        super().parse(inventory, loader, path, cache)
        self._read_config_data(path)

        url = (self.get_option("url") or "").rstrip("/")
        user = self.get_option("username")
        password = self.get_option("password")
        if not (url and user and password):
            raise AnsibleParserError("lpve_agents: set LPVE_URL, LPVE_USER and LPVE_PASSWORD "
                                     "(or url/username/password in the inventory file)")
        self.base = url

        auth = self._request("POST", "/login", body={"username": user, "password": password, "mode": "agent"})
        ticket = (auth or {}).get("ticket")
        if not ticket:
            raise AnsibleParserError("lpve_agents: the backend's /login answer has no ticket")
        try:
            data = self._request("GET", "/agents", query={"ticket": ticket,
                                                         "csrf_token": auth.get("csrf_token") or ""})
        finally:
            try:
                self._request("POST", "/auth/logout", query={"ticket": ticket})
            except AnsibleParserError:
                pass

        protected = {p.lower() for p in self.get_option("protected_hosts") or []}
        strict = self.get_option("strict")
        for group in ("agents", "windows", "linux", "agents_online", "agents_offline", "protected", "agent_vm"):
            self.inventory.add_group(group)

        seen = set()
        for agent in (data or {}).get("agents") or []:
            if not agent.get("enabled", True):
                continue
            online = bool(agent.get("online"))
            if self.get_option("online_only") and not online:
                continue
            raw_name = agent.get(self.get_option("name_by")) or agent.get("name") or agent.get("hostname") or agent["id"]
            host = _SAFE.sub("-", str(raw_name)).strip("-") or str(agent["id"])
            if host in seen:  # two agents with one name: keep both, tell them apart by id
                host = f"{host}-{str(agent['id'])[:8]}"
            seen.add(host)

            self.inventory.add_host(host, group="agents")
            hostvars = {
                "lpve_agent_id": agent.get("id"),
                "lpve_agent_online": online,
                "lpve_agent_version": agent.get("agent_version"),
                "lpve_os": agent.get("os"),
                "lpve_os_name": agent.get("os_name"),
                "lpve_os_version": agent.get("os_version"),
                "lpve_hostname": agent.get("hostname"),
                "lpve_ips": agent.get("ips") or [],
                "lpve_macs": agent.get("macs") or [],
                "lpve_current_user": agent.get("current_user"),
                "lpve_capabilities": agent.get("capabilities") or [],
                "lpve_vm": agent.get("vm"),
            }
            ip = _first_ipv4(agent.get("ips"))
            if ip:
                hostvars["ansible_host"] = ip
            for key, value in hostvars.items():
                self.inventory.set_variable(host, key, value)

            if agent.get("os") in ("windows", "linux"):
                self.inventory.add_child(agent["os"], host)
            self.inventory.add_child("agents_online" if online else "agents_offline", host)
            if agent.get("vm"):
                self.inventory.add_child("agent_vm", host)
            names = {str(raw_name).lower(), str(agent.get("hostname") or "").lower(), host.lower()}
            if names & protected:
                self.inventory.add_child("protected", host)

            self._set_composite_vars(self.get_option("compose"), hostvars, host, strict=strict)
            self._add_host_to_composed_groups(self.get_option("groups"), hostvars, host, strict=strict)
            self._add_host_to_keyed_groups(self.get_option("keyed_groups"), hostvars, host, strict=strict)
