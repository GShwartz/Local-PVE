"""
Proxmox firewall through the API: the VM firewall (options, rules, the per-NIC flag) for the
expanded row, and the datacenter, node and security-group firewalls for the admin page.

Firewall writes are synchronous in Proxmox (they return null, not a UPID). Every write takes
the `digest` the client last read, so a concurrent change fails with 409 instead of being
overwritten. The pure validation lives in firewall_payload.py.
"""
from typing import Any, Dict, List, Optional
import os

from fastapi import HTTPException
import requests
import urllib3

from Modules.logger import init_logger
from Modules.services.firewall_payload import (
    FirewallPayloadError,
    build_options_payload,
    build_rule_payload,
    check_group_comment,
    check_group_name,
    check_iface,
    check_node,
    nic_firewall_flags,
    set_nic_firewall,
)

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

PROXMOX_BASE_URL = (
    f"https://{os.getenv('PROXMOX_HOST', 'pve.home.lab')}:{os.getenv('PROXMOX_PORT', '8006')}/api2/json"
)


class FirewallService:
    def __init__(self, log_file: str):
        self.session = requests.Session()
        self.session.verify = False
        self.logger = init_logger(log_file, __name__)

    # ── HTTP helpers ─────────────────────────────────────────────────────────

    def _auth(self, csrf_token: str, ticket: str) -> Dict[str, str]:
        self.session.cookies.set("PVEAuthCookie", ticket)
        return {"CSRFPreventionToken": csrf_token}

    def _raise(self, resp: requests.Response, what: str) -> None:
        detail = resp.reason or "error"
        try:
            body = resp.json()
            errors = body.get("errors")
            if isinstance(errors, dict) and errors:
                detail = "; ".join(f"{k}: {str(v).strip()}" for k, v in errors.items())
            elif body.get("message"):
                detail = str(body["message"]).strip()
        except ValueError:
            if resp.text:
                detail = resp.text.strip()[:300]
        status = resp.status_code
        # Firewall files say "detected modified configuration", the VM config "checksum mismatch".
        if any(m in detail.lower() for m in ("detected modified configuration", "checksum mismatch", "digest mismatch")):
            status = 409
            detail = "The firewall was changed elsewhere. Reload and try again."
        elif status >= 500:
            status = 502
        self.logger.error(f"Firewall {what} failed ({resp.status_code}): {detail}")
        raise HTTPException(status_code=status, detail=f"{what}: {detail}")

    def _get(self, path: str, csrf_token: str, ticket: str, what: str) -> Any:
        resp = self.session.get(f"{PROXMOX_BASE_URL}{path}", headers=self._auth(csrf_token, ticket), timeout=20)
        if resp.status_code != 200:
            self._raise(resp, what)
        return resp.json().get("data")

    def _try_get(self, path: str, csrf_token: str, ticket: str) -> Optional[Any]:
        """GET that returns None on 401/403 (the account may lack Sys.Audit for cluster objects)."""
        try:
            resp = self.session.get(f"{PROXMOX_BASE_URL}{path}", headers=self._auth(csrf_token, ticket), timeout=20)
        except requests.RequestException as e:
            self.logger.warning(f"Firewall optional GET {path} failed: {e}")
            return None
        if resp.status_code != 200:
            self.logger.info(f"Firewall optional GET {path} -> {resp.status_code}")
            return None
        return resp.json().get("data")

    def _write(self, method: str, path: str, data: Dict[str, Any], csrf_token: str, ticket: str, what: str) -> Any:
        resp = self.session.request(
            method, f"{PROXMOX_BASE_URL}{path}", data=data, headers=self._auth(csrf_token, ticket), timeout=20
        )
        if resp.status_code != 200:
            self._raise(resp, what)
        return resp.json().get("data")

    @staticmethod
    def _vm(node: str, vmid: int) -> str:
        return f"/nodes/{node}/qemu/{vmid}"

    @staticmethod
    def _bad(e: FirewallPayloadError) -> HTTPException:
        return HTTPException(status_code=400, detail=str(e))

    # ── Reads ────────────────────────────────────────────────────────────────

    def get_overview(self, node: str, vmid: int, csrf_token: str, ticket: str) -> Dict[str, Any]:
        base = self._vm(node, vmid)
        options = self._get(f"{base}/firewall/options", csrf_token, ticket, "Read firewall options") or {}
        rules = self._get(f"{base}/firewall/rules", csrf_token, ticket, "Read firewall rules") or []
        config = self._get(f"{base}/config", csrf_token, ticket, "Read VM config") or {}

        cluster = self._try_get("/cluster/firewall/options", csrf_token, ticket)
        node_opts = self._try_get(f"/nodes/{node}/firewall/options", csrf_token, ticket)

        rules = sorted(rules, key=lambda r: r.get("pos", 0))
        rules_digest = rules[0].get("digest") if rules else None
        for r in rules:
            r.pop("digest", None)

        return {
            "options": {k: v for k, v in options.items() if k != "digest"},
            "options_digest": options.get("digest"),
            "rules": rules,
            "rules_digest": rules_digest,
            "nics": nic_firewall_flags(config),
            "config_digest": config.get("digest"),
            # Datacenter firewall is off unless enable=1. Node firewall is on unless enable=0.
            "datacenter_enabled": None if cluster is None else bool(int(cluster.get("enable", 0) or 0)),
            "node_enabled": None if node_opts is None else str(node_opts.get("enable", 1)) != "0",
        }

    def get_references(self, node: str, vmid: int, csrf_token: str, ticket: str) -> Dict[str, Any]:
        macros = self._try_get("/cluster/firewall/macros", csrf_token, ticket) or []
        groups = self._try_get("/cluster/firewall/groups", csrf_token, ticket) or []
        refs = self._try_get(f"{self._vm(node, vmid)}/firewall/refs", csrf_token, ticket) or []
        return {
            "macros": sorted(
                ({"name": m.get("macro"), "descr": m.get("descr", "")} for m in macros if m.get("macro")),
                key=lambda m: m["name"].lower(),
            ),
            "groups": sorted(
                ({"name": g.get("group"), "comment": g.get("comment", "")} for g in groups if g.get("group")),
                key=lambda g: g["name"].lower(),
            ),
            "refs": [
                {"type": r.get("type"), "ref": r.get("ref") or r.get("name"), "comment": r.get("comment", "")}
                for r in refs if r.get("ref") or r.get("name")
            ],
        }

    def _group_names(self, csrf_token: str, ticket: str) -> Optional[List[str]]:
        groups = self._try_get("/cluster/firewall/groups", csrf_token, ticket)
        return None if groups is None else [g.get("group") for g in groups if g.get("group")]

    # ── Writes (shared by every scope: the paths say where) ──────────────────

    def _update_options_at(self, path: str, level: str, opts: Dict[str, Any], digest: Optional[str],
                           csrf_token: str, ticket: str) -> None:
        existing = self._get(path, csrf_token, ticket, "Read firewall options") or {}
        try:
            form, delete = build_options_payload(opts, existing, level)
        except FirewallPayloadError as e:
            raise self._bad(e)
        if delete:
            form["delete"] = ",".join(delete)
        if digest:
            form["digest"] = digest
        self.logger.info(f"Firewall options {path}: {form}")
        self._write("PUT", path, form, csrf_token, ticket, "Update firewall options")

    def _add_rule_at(self, rules_path: str, scope: str, rule: Dict[str, Any], pos: Optional[int],
                     digest: Optional[str], csrf_token: str, ticket: str) -> None:
        groups = self._group_names(csrf_token, ticket) if str(rule.get("type", "")).lower() == "group" else None
        try:
            form, _ = build_rule_payload(rule, None, groups, scope)
        except FirewallPayloadError as e:
            raise self._bad(e)
        if pos is not None:
            form["pos"] = int(pos)
        if digest:
            # Proxmox's POST .../rules accepts a digest but doesn't check it (live test
            # 2026-12-04), so compare it here: the client must have seen the current list.
            current = self._get(rules_path, csrf_token, ticket, "Read firewall rules") or []
            if (current[0].get("digest") if current else None) != digest:
                raise HTTPException(status_code=409, detail="Add rule: The firewall was changed elsewhere. Reload and try again.")
        self.logger.info(f"Firewall add rule {rules_path}: {form}")
        self._write("POST", rules_path, form, csrf_token, ticket, "Add rule")

    def _update_rule_at(self, rules_path: str, scope: str, pos: int, rule: Dict[str, Any], digest: Optional[str],
                        csrf_token: str, ticket: str) -> None:
        path = f"{rules_path}/{int(pos)}"
        existing = self._get(path, csrf_token, ticket, "Read rule") or {}
        groups = self._group_names(csrf_token, ticket) if str(rule.get("type", "")).lower() == "group" else None
        try:
            form, delete = build_rule_payload(rule, existing, groups, scope)
        except FirewallPayloadError as e:
            raise self._bad(e)
        if delete:
            form["delete"] = ",".join(delete)
        if digest:
            form["digest"] = digest
        self.logger.info(f"Firewall update rule {path}: {form}")
        self._write("PUT", path, form, csrf_token, ticket, "Update rule")

    def _enable_rule_at(self, rules_path: str, pos: int, enable: bool, digest: Optional[str],
                        csrf_token: str, ticket: str) -> None:
        form: Dict[str, Any] = {"enable": int(bool(enable))}
        if digest:
            form["digest"] = digest
        self._write("PUT", f"{rules_path}/{int(pos)}", form, csrf_token, ticket,
                    "Enable rule" if enable else "Disable rule")

    def _move_rule_at(self, rules_path: str, pos: int, moveto: int, digest: Optional[str],
                      csrf_token: str, ticket: str) -> None:
        if moveto < 0:
            raise HTTPException(status_code=400, detail="Invalid position.")
        form: Dict[str, Any] = {"moveto": int(moveto)}
        if digest:
            form["digest"] = digest
        self._write("PUT", f"{rules_path}/{int(pos)}", form, csrf_token, ticket, "Move rule")

    def _delete_rule_at(self, rules_path: str, pos: int, digest: Optional[str], csrf_token: str, ticket: str) -> None:
        self._delete(f"{rules_path}/{int(pos)}", digest, csrf_token, ticket, "Delete rule")

    def _delete(self, path: str, digest: Optional[str], csrf_token: str, ticket: str, what: str) -> None:
        params: Dict[str, Any] = {"digest": digest} if digest else {}
        resp = self.session.delete(
            f"{PROXMOX_BASE_URL}{path}", params=params, headers=self._auth(csrf_token, ticket), timeout=20,
        )
        if resp.status_code != 200:
            self._raise(resp, what)

    # ── VM writes ────────────────────────────────────────────────────────────

    def update_options(self, node: str, vmid: int, opts: Dict[str, Any], digest: Optional[str],
                       csrf_token: str, ticket: str) -> None:
        self._update_options_at(f"{self._vm(node, vmid)}/firewall/options", "vm", opts, digest, csrf_token, ticket)

    def add_rule(self, node: str, vmid: int, rule: Dict[str, Any], pos: Optional[int], digest: Optional[str],
                 csrf_token: str, ticket: str) -> None:
        self._add_rule_at(f"{self._vm(node, vmid)}/firewall/rules", "vm", rule, pos, digest, csrf_token, ticket)

    def update_rule(self, node: str, vmid: int, pos: int, rule: Dict[str, Any], digest: Optional[str],
                    csrf_token: str, ticket: str) -> None:
        self._update_rule_at(f"{self._vm(node, vmid)}/firewall/rules", "vm", pos, rule, digest, csrf_token, ticket)

    def set_rule_enabled(self, node: str, vmid: int, pos: int, enable: bool, digest: Optional[str],
                         csrf_token: str, ticket: str) -> None:
        self._enable_rule_at(f"{self._vm(node, vmid)}/firewall/rules", pos, enable, digest, csrf_token, ticket)

    def move_rule(self, node: str, vmid: int, pos: int, moveto: int, digest: Optional[str],
                  csrf_token: str, ticket: str) -> None:
        self._move_rule_at(f"{self._vm(node, vmid)}/firewall/rules", pos, moveto, digest, csrf_token, ticket)

    def delete_rule(self, node: str, vmid: int, pos: int, digest: Optional[str], csrf_token: str, ticket: str) -> None:
        self._delete_rule_at(f"{self._vm(node, vmid)}/firewall/rules", pos, digest, csrf_token, ticket)

    def set_nic_firewall(self, node: str, vmid: int, net: str, on: bool, digest: Optional[str],
                         csrf_token: str, ticket: str) -> Dict[str, str]:
        """Flip only the firewall= key of netN, keeping its MAC, bridge, VLAN tag, rate, MTU, ..."""
        try:
            check_iface(net)
        except FirewallPayloadError as e:
            raise self._bad(e)
        config = self._get(f"{self._vm(node, vmid)}/config", csrf_token, ticket, "Read VM config") or {}
        if net not in config:
            raise HTTPException(status_code=404, detail=f"The VM has no {net}.")
        try:
            new_value = set_nic_firewall(str(config[net]), on)
        except FirewallPayloadError as e:
            raise self._bad(e)
        form: Dict[str, Any] = {net: new_value, "digest": digest or config.get("digest")}
        self.logger.info(f"NIC firewall VM {vmid} on {node}: {net} -> {new_value}")
        self._write("PUT", f"{self._vm(node, vmid)}/config", form, csrf_token, ticket, f"Set {net} firewall")
        return {"net": net, "value": new_value}

    # ── Datacenter, node and security-group firewalls (admin page) ───────────
    #
    # scope "cluster" (/cluster/firewall), "node" (/nodes/{name}/firewall) or "group"
    # (/cluster/firewall/groups/{name}; a group has rules only, at the group path itself).
    # Reading needs Sys.Audit and writing Sys.Modify on "/" (cluster, groups) or /nodes/{node}.

    def _scope(self, scope: str, name: Optional[str]) -> Dict[str, Any]:
        try:
            if scope == "cluster":
                base = "/cluster/firewall"
                return {"rules": f"{base}/rules", "options": f"{base}/options", "rule_scope": "host", "level": "cluster"}
            if scope == "node":
                base = f"/nodes/{check_node(name or '')}/firewall"
                return {"rules": f"{base}/rules", "options": f"{base}/options", "rule_scope": "host", "level": "node"}
            if scope == "group":
                return {"rules": f"/cluster/firewall/groups/{check_group_name(name or '')}", "options": None,
                        "rule_scope": "group", "level": None}
        except FirewallPayloadError as e:
            raise self._bad(e)
        raise HTTPException(status_code=404, detail=f"Unknown firewall scope '{scope}'.")

    def _rules(self, path: str, csrf_token: str, ticket: str):
        rules = sorted(self._get(path, csrf_token, ticket, "Read firewall rules") or [], key=lambda r: r.get("pos", 0))
        digest = rules[0].get("digest") if rules else None
        for r in rules:
            r.pop("digest", None)
        return rules, digest

    def get_scope(self, scope: str, name: Optional[str], csrf_token: str, ticket: str) -> Dict[str, Any]:
        t = self._scope(scope, name)
        out: Dict[str, Any] = {"scope": scope, "name": name}
        if t["options"]:
            options = self._get(t["options"], csrf_token, ticket, "Read firewall options") or {}
            out["options"] = {k: v for k, v in options.items() if k != "digest"}
            out["options_digest"] = options.get("digest")
        out["rules"], out["rules_digest"] = self._rules(t["rules"], csrf_token, ticket)
        if scope == "cluster":
            out["groups"], out["groups_digest"] = self.list_groups(csrf_token, ticket)
        return out

    def list_nodes(self, csrf_token: str, ticket: str) -> List[Dict[str, Any]]:
        nodes = self._get("/nodes", csrf_token, ticket, "List nodes") or []
        return sorted(({"node": n.get("node"), "status": n.get("status")} for n in nodes if n.get("node")),
                      key=lambda n: n["node"])

    def list_groups(self, csrf_token: str, ticket: str):
        groups = self._get("/cluster/firewall/groups", csrf_token, ticket, "List security groups") or []
        digest = groups[0].get("digest") if groups else None
        return sorted(({"name": g.get("group"), "comment": g.get("comment", "")} for g in groups if g.get("group")),
                      key=lambda g: g["name"].lower()), digest

    def get_cluster_references(self, csrf_token: str, ticket: str) -> Dict[str, Any]:
        macros = self._try_get("/cluster/firewall/macros", csrf_token, ticket) or []
        groups = self._try_get("/cluster/firewall/groups", csrf_token, ticket) or []
        refs = self._try_get("/cluster/firewall/refs", csrf_token, ticket) or []
        return {
            "macros": sorted(
                ({"name": m.get("macro"), "descr": m.get("descr", "")} for m in macros if m.get("macro")),
                key=lambda m: m["name"].lower(),
            ),
            "groups": sorted(
                ({"name": g.get("group"), "comment": g.get("comment", "")} for g in groups if g.get("group")),
                key=lambda g: g["name"].lower(),
            ),
            "refs": [
                {"type": r.get("type"), "ref": r.get("ref") or r.get("name"), "comment": r.get("comment", "")}
                for r in refs if r.get("ref") or r.get("name")
            ],
        }

    def update_scope_options(self, scope: str, name: Optional[str], opts: Dict[str, Any], digest: Optional[str],
                             csrf_token: str, ticket: str) -> None:
        t = self._scope(scope, name)
        if not t["options"]:
            raise HTTPException(status_code=400, detail="A security group has no options.")
        self._update_options_at(t["options"], t["level"], opts, digest, csrf_token, ticket)

    def scope_add_rule(self, scope: str, name: Optional[str], rule: Dict[str, Any], pos: Optional[int],
                       digest: Optional[str], csrf_token: str, ticket: str) -> None:
        t = self._scope(scope, name)
        self._add_rule_at(t["rules"], t["rule_scope"], rule, pos, digest, csrf_token, ticket)

    def scope_update_rule(self, scope: str, name: Optional[str], pos: int, rule: Dict[str, Any],
                          digest: Optional[str], csrf_token: str, ticket: str) -> None:
        t = self._scope(scope, name)
        self._update_rule_at(t["rules"], t["rule_scope"], pos, rule, digest, csrf_token, ticket)

    def scope_enable_rule(self, scope: str, name: Optional[str], pos: int, enable: bool, digest: Optional[str],
                          csrf_token: str, ticket: str) -> None:
        self._enable_rule_at(self._scope(scope, name)["rules"], pos, enable, digest, csrf_token, ticket)

    def scope_move_rule(self, scope: str, name: Optional[str], pos: int, moveto: int, digest: Optional[str],
                        csrf_token: str, ticket: str) -> None:
        self._move_rule_at(self._scope(scope, name)["rules"], pos, moveto, digest, csrf_token, ticket)

    def scope_delete_rule(self, scope: str, name: Optional[str], pos: int, digest: Optional[str],
                          csrf_token: str, ticket: str) -> None:
        self._delete_rule_at(self._scope(scope, name)["rules"], pos, digest, csrf_token, ticket)

    def create_group(self, group: str, comment: Optional[str], csrf_token: str, ticket: str) -> None:
        try:
            form: Dict[str, Any] = {"group": check_group_name(group)}
            c = check_group_comment(comment)
        except FirewallPayloadError as e:
            raise self._bad(e)
        if c:
            form["comment"] = c
        self._write("POST", "/cluster/firewall/groups", form, csrf_token, ticket, "Create security group")

    def delete_group(self, group: str, digest: Optional[str], csrf_token: str, ticket: str) -> None:
        try:
            check_group_name(group)
        except FirewallPayloadError as e:
            raise self._bad(e)
        # Proxmox refuses to delete a group that still has rules ("... is not empty").
        self._delete(f"/cluster/firewall/groups/{group}", digest, csrf_token, ticket, "Delete security group")
