"""
App users as real Proxmox users: sign-in role lookup and User Management (create, re-role,
enable/disable, reset password, delete), all with the caller's own Proxmox ticket, so Proxmox
decides who may do what (managing users needs User.Modify and Permissions.Modify, i.e. an
admin). Validation and the role/group mapping live in pve_users.py.
"""
import os
from typing import Any, Dict, List, Optional

import requests
import urllib3
from fastapi import HTTPException

from Modules.logger import init_logger
from Modules.services.pve_users import (
    GROUP_OF_ROLE, OPERATOR_ROLE_ID, PVE_ROLE_OF_ROLE, RESERVED_NAMES, SUPERUSER, UserPayloadError,
    check_comment, check_password, check_role, check_username, default_realm, display_name,
    groups_with_role, operator_privileges, role_from_groups, role_from_privileges, split_groups,
    userid_from_ticket,
)

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

PROXMOX_BASE_URL = (
    f"https://{os.getenv('PROXMOX_HOST', 'pve.home.lab')}:{os.getenv('PROXMOX_PORT', '8006')}/api2/json"
)


class UserAdminService:
    def __init__(self, log_file: str):
        self.session = requests.Session()
        self.session.verify = False
        self.logger = init_logger(log_file, __name__)

    # ── HTTP ─────────────────────────────────────────────────────────────────

    def _call(self, method: str, path: str, csrf_token: Optional[str], ticket: str, what: str,
              data: Optional[Dict[str, Any]] = None, params: Optional[Dict[str, Any]] = None) -> Any:
        self.session.cookies.set("PVEAuthCookie", ticket)
        headers = {"CSRFPreventionToken": csrf_token} if csrf_token else {}
        try:
            resp = self.session.request(method, f"{PROXMOX_BASE_URL}{path}", data=data, params=params,
                                        headers=headers, timeout=20)
        except requests.RequestException as e:
            raise HTTPException(status_code=502, detail=f"{what}: Proxmox unreachable ({e})")
        if resp.status_code != 200:
            detail = resp.reason or "error"
            try:
                body = resp.json()
                errors = body.get("errors")
                if isinstance(errors, dict) and errors:
                    detail = "; ".join(f"{k}: {str(v).strip()}" for k, v in errors.items())
                elif body.get("message"):
                    detail = str(body["message"]).strip()
            except ValueError:
                pass
            # Proxmox reports most refusals ("user ... already exists") as 500.
            status = resp.status_code
            if "already exists" in detail:
                status = 409
            elif status >= 500:
                status = 502
            self.logger.warning(f"{what} failed ({resp.status_code}): {detail}")
            raise HTTPException(status_code=status, detail=f"{what}: {detail}")
        return resp.json().get("data")

    @staticmethod
    def _bad(e: UserPayloadError) -> HTTPException:
        return HTTPException(status_code=400, detail=str(e))

    # ── Sign-in ──────────────────────────────────────────────────────────────

    def role_for_ticket(self, ticket: str) -> str:
        """admin / operator / viewer from the ticket owner's own privileges (always readable)."""
        privs: Dict[str, List[str]] = {}
        for path in ("/", "/vms"):
            try:
                data = self._call("GET", "/access/permissions", None, ticket, "Read permissions", params={"path": path}) or {}
            except HTTPException:
                data = {}
            privs[path] = [k for k, v in (data.get(path) or {}).items() if v]
        return role_from_privileges(privs["/"], privs["/vms"])

    # ── Groups, role and ACLs ────────────────────────────────────────────────

    def setup_status(self, csrf_token: str, ticket: str) -> Dict[str, Any]:
        groups = {g.get("groupid") for g in self._call("GET", "/access/groups", csrf_token, ticket, "List groups") or []}
        acl = self._call("GET", "/access/acl", csrf_token, ticket, "Read permissions") or []
        roles = {r.get("roleid") for r in self._call("GET", "/access/roles", csrf_token, ticket, "List roles") or []}
        missing = []
        for role, group in GROUP_OF_ROLE.items():
            if group not in groups:
                missing.append(f"group {group}")
            elif not any(a.get("type") == "group" and a.get("ugid") == group and a.get("path") == "/"
                         and a.get("roleid") == PVE_ROLE_OF_ROLE[role] for a in acl):
                missing.append(f"permission {group} -> {PVE_ROLE_OF_ROLE[role]}")
        if OPERATOR_ROLE_ID not in roles:
            missing.append(f"role {OPERATOR_ROLE_ID}")
        return {"ready": not missing, "missing": missing}

    def ensure_setup(self, csrf_token: str, ticket: str) -> List[str]:
        """Create what's missing: the LocalPVEOperator role, the lpve-* groups, their ACLs on '/'."""
        done: List[str] = []
        roles = self._call("GET", "/access/roles", csrf_token, ticket, "List roles") or []
        known = set()
        for r in roles:
            known |= set(split_groups(r.get("privs")))
        privs = ",".join(operator_privileges(known))
        current = next((r for r in roles if r.get("roleid") == OPERATOR_ROLE_ID), None)
        if current is None:
            self._call("POST", "/access/roles", csrf_token, ticket, "Create role",
                       data={"roleid": OPERATOR_ROLE_ID, "privs": privs})
            done.append(f"role {OPERATOR_ROLE_ID}")
        elif sorted(split_groups(current.get("privs"))) != sorted(privs.split(",")):
            self._call("PUT", f"/access/roles/{OPERATOR_ROLE_ID}", csrf_token, ticket, "Update role", data={"privs": privs})
            done.append(f"role {OPERATOR_ROLE_ID} privileges")

        groups = {g.get("groupid") for g in self._call("GET", "/access/groups", csrf_token, ticket, "List groups") or []}
        acl = self._call("GET", "/access/acl", csrf_token, ticket, "Read permissions") or []
        for role, group in GROUP_OF_ROLE.items():
            if group not in groups:
                self._call("POST", "/access/groups", csrf_token, ticket, "Create group",
                           data={"groupid": group, "comment": f"Local-PVE {role}s"})
                done.append(f"group {group}")
            pve_role = PVE_ROLE_OF_ROLE[role]
            if not any(a.get("type") == "group" and a.get("ugid") == group and a.get("path") == "/"
                       and a.get("roleid") == pve_role for a in acl):
                self._call("PUT", "/access/acl", csrf_token, ticket, "Set permission",
                           data={"path": "/", "groups": group, "roles": pve_role, "propagate": 1})
                done.append(f"permission {group} -> {pve_role}")
        if done:
            self.logger.info(f"User setup created: {', '.join(done)}")
        return done

    # ── Users ────────────────────────────────────────────────────────────────

    def list_users(self, csrf_token: str, ticket: str) -> List[Dict[str, Any]]:
        realm = default_realm()
        service = os.getenv("PROXMOX_USER", "app@pve")
        users = self._call("GET", "/access/users", csrf_token, ticket, "List users", params={"full": 1}) or []
        out = []
        for u in users:
            userid = u.get("userid", "")
            if userid.partition("@")[2] != realm or userid == service:
                continue
            groups = split_groups(u.get("groups"))
            out.append({
                "username": display_name(userid, realm),
                "userid": userid,
                "role": role_from_groups(groups),  # None: in no lpve-* group (no app role)
                "enabled": str(u.get("enable", 1)) != "0",
                "comment": u.get("comment") or "",
                "expire": u.get("expire") or 0,
            })
        return sorted(out, key=lambda x: x["username"].lower())

    def _userid(self, username: str) -> str:
        try:
            return f"{check_username(username)}@{default_realm()}"
        except UserPayloadError as e:
            raise self._bad(e)

    def _not_self(self, ticket: str, userid: str, what: str) -> None:
        if userid_from_ticket(ticket) == userid:
            raise HTTPException(status_code=400, detail=f"{what}: not on your own account (you would lock yourself out).")

    def create_user(self, username: str, password: str, role: str, comment: Optional[str],
                    csrf_token: str, ticket: str) -> Dict[str, Any]:
        try:
            name = check_username(username)
            if name.lower() in RESERVED_NAMES:
                raise UserPayloadError(f"'{name}' is reserved: it signs in as {SUPERUSER}.")
            userid = f"{name}@{default_realm()}"
            check_password(password)
            check_role(role)
            comment = check_comment(comment)
        except UserPayloadError as e:
            raise self._bad(e)
        self.ensure_setup(csrf_token, ticket)
        data: Dict[str, Any] = {"userid": userid, "password": password, "groups": GROUP_OF_ROLE[role], "enable": 1}
        if comment:
            data["comment"] = comment
        self._call("POST", "/access/users", csrf_token, ticket, "Create user", data=data)
        self.logger.info(f"Created Proxmox user {userid} ({role})")
        return {"username": display_name(userid), "userid": userid, "role": role}

    def update_user(self, username: str, role: Optional[str], enabled: Optional[bool], comment: Optional[str],
                    csrf_token: str, ticket: str) -> None:
        userid = self._userid(username)
        data: Dict[str, Any] = {}
        if role is not None:
            try:
                check_role(role)
            except UserPayloadError as e:
                raise self._bad(e)
            if role != "admin":
                self._not_self(ticket, userid, "Change role")
            self.ensure_setup(csrf_token, ticket)
            current = self._call("GET", f"/access/users/{userid}", csrf_token, ticket, "Read user") or {}
            data["groups"] = ",".join(groups_with_role(split_groups(current.get("groups")), role))
        if enabled is not None:
            if not enabled:
                self._not_self(ticket, userid, "Disable")
            data["enable"] = int(bool(enabled))
        if comment is not None:
            try:
                data["comment"] = check_comment(comment) or ""
            except UserPayloadError as e:
                raise self._bad(e)
        if not data:
            raise HTTPException(status_code=400, detail="Nothing to change.")
        self._call("PUT", f"/access/users/{userid}", csrf_token, ticket, "Update user", data=data)

    def set_password(self, username: str, password: str, confirmation: str, csrf_token: str, ticket: str) -> None:
        userid = self._userid(username)
        try:
            check_password(password)
        except UserPayloadError as e:
            raise self._bad(e)
        if not confirmation:
            raise HTTPException(status_code=400, detail="Enter your own password to confirm.")
        # Proxmox asks for the acting user's current password ("confirmation-password").
        self._call("PUT", "/access/password", csrf_token, ticket, "Set password",
                   data={"userid": userid, "password": password, "confirmation-password": confirmation})

    def delete_user(self, username: str, csrf_token: str, ticket: str) -> None:
        userid = self._userid(username)
        self._not_self(ticket, userid, "Delete")
        self._call("DELETE", f"/access/users/{userid}", csrf_token, ticket, "Delete user")
