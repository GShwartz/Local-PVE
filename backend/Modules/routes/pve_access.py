"""
Datacenter Management → Permissions (2026-12-06): Proxmox's own users, API tokens, groups, pools, roles and ACL.
(User Management is the app's simplified view of the same users with Local-PVE roles; this is the full one.)

  GET    /pve/datacenter/access                              → {users, groups, pools, roles, acl, realms, privileges, me, service_user}
  POST   /pve/datacenter/access/users                        → create {userid, password?, email, firstname, lastname, comment, groups, enable, expire}
  PUT    /pve/datacenter/access/users/{userid}               → change (same fields, no password)
  DELETE /pve/datacenter/access/users/{userid}
  GET    /pve/datacenter/access/users/{userid}/tokens        → the user's API tokens
  POST   /pve/datacenter/access/users/{userid}/tokens/{tid}  → create → {full_tokenid, value} (the secret is shown ONCE)
  PUT    /pve/datacenter/access/users/{userid}/tokens/{tid}  → comment, expire, privsep
  DELETE /pve/datacenter/access/users/{userid}/tokens/{tid}
  POST/PUT/DELETE /pve/datacenter/access/groups[/{groupid}]  → {groupid, comment}
  POST/PUT/DELETE /pve/datacenter/access/pools[/{poolid}]    → {poolid, comment}; PUT also {vms:[ids], storage:[ids], remove}
  POST/PUT/DELETE /pve/datacenter/access/roles[/{roleid}]    → {roleid, privs:[...]}
  PUT    /pve/datacenter/access/acl                          → add {path, kind user|group|token, ugid, role, propagate}
  DELETE /pve/datacenter/access/acl                          → remove the same entry (body)

Guards on top of Proxmox: root@pam and the app's own service account (PROXMOX_USER) can't be changed or removed
here, built-in roles and the Local-PVE groups/roles (lpve-*, LocalPVE*) are read-only, and you can't delete yourself.
Token secrets and passwords are never audited.
"""
import asyncio
import os
from typing import Any, Dict

from fastapi import APIRouter, Body, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from Modules.database.connection import get_db
from Modules.services import pve_dc_pure as P
from Modules.services.pve_api import PveApi, audit, seg

router = APIRouter()
BASE = "/pve/datacenter/access"


def _bad(e: P.DcPayloadError) -> HTTPException:
    return HTTPException(400, str(e))


def _service_user() -> str:
    return os.getenv("PROXMOX_USER", "app@pve")


def _me(ticket: str) -> str:
    """The caller's userid from the ticket ('PVE:gil@pve:…'), '' when unknown."""
    parts = (ticket or "").split(":")
    return parts[1] if len(parts) > 2 and parts[0] == "PVE" else ""


def _guard_user(uid: str, ticket: str, removing: bool = False) -> None:
    why = P.protected_user(uid, _service_user())
    if why:
        raise HTTPException(409, why)
    if removing and uid == _me(ticket):
        raise HTTPException(409, "You can't remove your own account.")


@router.get(BASE)
async def access_overview(csrf_token: str, ticket: str):
    api = PveApi(ticket, csrf_token)
    users, groups, pools, roles, acl, realms = await asyncio.gather(
        api.get("/access/users", {"full": 1}, what="Read users"),
        api.get("/access/groups", what="Read groups"),
        api.try_get("/pools"),
        api.get("/access/roles", what="Read roles"),
        api.get("/access/acl", what="Read permissions"),
        api.try_get("/access/domains"),
    )
    privileges = sorted({p for r in roles or [] for p in str(r.get("privs") or "").split(",") if p})
    service = _service_user()
    return {
        "users": [{
            "userid": u.get("userid"), "enable": bool(u.get("enable", 1)), "expire": u.get("expire") or 0,
            "firstname": u.get("firstname"), "lastname": u.get("lastname"), "email": u.get("email"),
            "comment": u.get("comment"), "groups": [g for g in str(u.get("groups") or "").split(",") if g],
            "realm_type": u.get("realm-type"), "tfa": u.get("tfa-locked-until") is not None or bool(u.get("keys")),
            "tokens": [{"tokenid": t.get("tokenid"), "comment": t.get("comment"), "expire": t.get("expire") or 0,
                        "privsep": bool(t.get("privsep", 1))} for t in u.get("tokens") or []],
            "protected": P.protected_user(str(u.get("userid")), service),
        } for u in sorted(users or [], key=lambda u: str(u.get("userid")))],
        "groups": [{"groupid": g.get("groupid"), "comment": g.get("comment"),
                    "users": [x for x in str(g.get("users") or "").split(",") if x],
                    "protected": P.protected_group(str(g.get("groupid")))}
                   for g in sorted(groups or [], key=lambda g: str(g.get("groupid")))],
        "pools": [{"poolid": p.get("poolid"), "comment": p.get("comment")}
                  for p in sorted(pools or [], key=lambda p: str(p.get("poolid")))],
        "roles": [{"roleid": r.get("roleid"), "privs": sorted(p for p in str(r.get("privs") or "").split(",") if p),
                   "special": bool(r.get("special")), "protected": P.protected_role(r)}
                  for r in sorted(roles or [], key=lambda r: (not r.get("special"), str(r.get("roleid"))))],
        "acl": [{"path": a.get("path"), "kind": a.get("type"), "ugid": a.get("ugid"), "role": a.get("roleid"),
                 "propagate": bool(a.get("propagate", 1))}
                for a in sorted(acl or [], key=lambda a: (str(a.get("path")), str(a.get("ugid"))))],
        "realms": [{"realm": d.get("realm"), "type": d.get("type"), "comment": d.get("comment")} for d in realms or []],
        "privileges": privileges,
        "me": _me(ticket),
        "service_user": service,
    }


# ── Users ────────────────────────────────────────────────────────────────────
@router.post(f"{BASE}/users")
async def user_create(csrf_token: str, ticket: str, body: Dict[str, Any] = Body(...), db: AsyncSession = Depends(get_db)):
    try:
        data = P.build_user(body, create=True)
    except P.DcPayloadError as e:
        raise _bad(e)
    _guard_user(data["userid"], ticket)
    await PveApi(ticket, csrf_token).post("/access/users", data, what=f"Create user {data['userid']}")
    await audit(db, "pve_user_create", {k: v for k, v in data.items() if k != "password"}, ticket=ticket)
    return {"ok": True}


@router.put(f"{BASE}/users/{{userid}}")
async def user_update(userid: str, csrf_token: str, ticket: str, body: Dict[str, Any] = Body(...),
                      db: AsyncSession = Depends(get_db)):
    try:
        uid = P.userid(userid)
        data = P.build_user(body, create=False)
    except P.DcPayloadError as e:
        raise _bad(e)
    _guard_user(uid, ticket)
    if uid == _me(ticket) and data.get("enable") == 0:
        raise HTTPException(409, "You can't disable your own account.")
    await PveApi(ticket, csrf_token).put(f"/access/users/{seg(uid)}", data, what=f"Change user {uid}")
    await audit(db, "pve_user_update", {"userid": uid, **data}, ticket=ticket)
    return {"ok": True}


@router.delete(f"{BASE}/users/{{userid}}")
async def user_delete(userid: str, csrf_token: str, ticket: str, db: AsyncSession = Depends(get_db)):
    try:
        uid = P.userid(userid)
    except P.DcPayloadError as e:
        raise _bad(e)
    _guard_user(uid, ticket, removing=True)
    await PveApi(ticket, csrf_token).delete(f"/access/users/{seg(uid)}", what=f"Remove user {uid}")
    await audit(db, "pve_user_delete", {"userid": uid}, ticket=ticket)
    return {"ok": True}


# ── API tokens ───────────────────────────────────────────────────────────────
@router.get(f"{BASE}/users/{{userid}}/tokens")
async def tokens_list(userid: str, csrf_token: str, ticket: str):
    try:
        uid = P.userid(userid)
    except P.DcPayloadError as e:
        raise _bad(e)
    items = await PveApi(ticket, csrf_token).get(f"/access/users/{seg(uid)}/token", what=f"Read {uid}'s tokens")
    return {"tokens": [{"tokenid": t.get("tokenid"), "comment": t.get("comment"), "expire": t.get("expire") or 0,
                        "privsep": bool(t.get("privsep", 1))} for t in items or []]}


@router.post(f"{BASE}/users/{{userid}}/tokens/{{tokenid}}")
async def token_create(userid: str, tokenid: str, csrf_token: str, ticket: str, body: Dict[str, Any] = Body(default={}),
                       db: AsyncSession = Depends(get_db)):
    try:
        uid, tid = P.userid(userid), P.tokenid(tokenid)
        data = P.build_token(body, create=True)
    except P.DcPayloadError as e:
        raise _bad(e)
    if uid == _service_user():
        raise HTTPException(409, P.protected_user(uid, uid))
    res = await PveApi(ticket, csrf_token).post(f"/access/users/{seg(uid)}/token/{seg(tid)}", data,
                                                what=f"Create token {uid}!{tid}")
    await audit(db, "pve_token_create", {"userid": uid, "tokenid": tid, **data}, ticket=ticket)
    # The secret is only in this answer; the page shows it once and never stores it.
    return {"full_tokenid": (res or {}).get("full-tokenid") or f"{uid}!{tid}", "value": (res or {}).get("value")}


@router.put(f"{BASE}/users/{{userid}}/tokens/{{tokenid}}")
async def token_update(userid: str, tokenid: str, csrf_token: str, ticket: str, body: Dict[str, Any] = Body(...),
                       db: AsyncSession = Depends(get_db)):
    try:
        uid, tid = P.userid(userid), P.tokenid(tokenid)
        data = P.build_token(body, create=False)
    except P.DcPayloadError as e:
        raise _bad(e)
    await PveApi(ticket, csrf_token).put(f"/access/users/{seg(uid)}/token/{seg(tid)}", data, what=f"Change token {uid}!{tid}")
    await audit(db, "pve_token_update", {"userid": uid, "tokenid": tid, **data}, ticket=ticket)
    return {"ok": True}


@router.delete(f"{BASE}/users/{{userid}}/tokens/{{tokenid}}")
async def token_delete(userid: str, tokenid: str, csrf_token: str, ticket: str, db: AsyncSession = Depends(get_db)):
    try:
        uid, tid = P.userid(userid), P.tokenid(tokenid)
    except P.DcPayloadError as e:
        raise _bad(e)
    await PveApi(ticket, csrf_token).delete(f"/access/users/{seg(uid)}/token/{seg(tid)}", what=f"Remove token {uid}!{tid}")
    await audit(db, "pve_token_delete", {"userid": uid, "tokenid": tid}, ticket=ticket)
    return {"ok": True}


# ── Groups ───────────────────────────────────────────────────────────────────
@router.post(f"{BASE}/groups")
async def group_create(csrf_token: str, ticket: str, body: Dict[str, Any] = Body(...), db: AsyncSession = Depends(get_db)):
    try:
        gid = P.groupid(body.get("groupid"))
        comment = P.text(body.get("comment"), "Comment", 200)
    except P.DcPayloadError as e:
        raise _bad(e)
    await PveApi(ticket, csrf_token).post("/access/groups", {"groupid": gid, "comment": comment}, what=f"Create group {gid}")
    await audit(db, "pve_group_create", {"groupid": gid, "comment": comment}, ticket=ticket)
    return {"ok": True}


@router.put(f"{BASE}/groups/{{groupid}}")
async def group_update(groupid: str, csrf_token: str, ticket: str, body: Dict[str, Any] = Body(...),
                       db: AsyncSession = Depends(get_db)):
    try:
        gid = P.groupid(groupid)
        comment = P.text(body.get("comment"), "Comment", 200)
    except P.DcPayloadError as e:
        raise _bad(e)
    await PveApi(ticket, csrf_token).put(f"/access/groups/{seg(gid)}", {"comment": comment or ""}, what=f"Change group {gid}")
    await audit(db, "pve_group_update", {"groupid": gid, "comment": comment}, ticket=ticket)
    return {"ok": True}


@router.delete(f"{BASE}/groups/{{groupid}}")
async def group_delete(groupid: str, csrf_token: str, ticket: str, db: AsyncSession = Depends(get_db)):
    try:
        gid = P.groupid(groupid)
    except P.DcPayloadError as e:
        raise _bad(e)
    why = P.protected_group(gid)
    if why:
        raise HTTPException(409, why)
    await PveApi(ticket, csrf_token).delete(f"/access/groups/{seg(gid)}", what=f"Remove group {gid}")
    await audit(db, "pve_group_delete", {"groupid": gid}, ticket=ticket)
    return {"ok": True}


# ── Pools ────────────────────────────────────────────────────────────────────
@router.get(f"{BASE}/pools/{{poolid:path}}")
async def pool_detail(poolid: str, csrf_token: str, ticket: str):
    try:
        pid = P.poolid(poolid)
    except P.DcPayloadError as e:
        raise _bad(e)
    data = await PveApi(ticket, csrf_token).get("/pools", {"poolid": pid}, what=f"Read pool {pid}")
    pool = (data or [{}])[0] if isinstance(data, list) else (data or {})
    return {"poolid": pid, "comment": pool.get("comment"),
            "members": [{"id": m.get("id"), "type": m.get("type"), "vmid": m.get("vmid"), "storage": m.get("storage"),
                         "name": m.get("name"), "node": m.get("node")} for m in pool.get("members") or []]}


@router.post(f"{BASE}/pools")
async def pool_create(csrf_token: str, ticket: str, body: Dict[str, Any] = Body(...), db: AsyncSession = Depends(get_db)):
    try:
        pid = P.poolid(body.get("poolid"))
        comment = P.text(body.get("comment"), "Comment", 200)
    except P.DcPayloadError as e:
        raise _bad(e)
    await PveApi(ticket, csrf_token).post("/pools", {"poolid": pid, "comment": comment}, what=f"Create pool {pid}")
    await audit(db, "pve_pool_create", {"poolid": pid, "comment": comment}, ticket=ticket)
    return {"ok": True}


@router.put(f"{BASE}/pools/{{poolid:path}}")
async def pool_update(poolid: str, csrf_token: str, ticket: str, body: Dict[str, Any] = Body(...),
                      db: AsyncSession = Depends(get_db)):
    try:
        pid = P.poolid(poolid)
        data: Dict[str, Any] = {"poolid": pid}
        if "comment" in body:
            data["comment"] = P.text(body.get("comment"), "Comment", 200) or ""
        vms = P.vmid_list(body.get("vms") or [])
        storages = [P.storage_id(s) for s in body.get("storage") or []]
        if vms:
            data["vms"] = ",".join(map(str, vms))
        if storages:
            data["storage"] = ",".join(storages)
        if (vms or storages) and P.flag(body.get("remove")):
            data["delete"] = 1
    except P.DcPayloadError as e:
        raise _bad(e)
    await PveApi(ticket, csrf_token).put("/pools", data, what=f"Change pool {pid}")
    await audit(db, "pve_pool_update", data, ticket=ticket)
    return {"ok": True}


@router.delete(f"{BASE}/pools/{{poolid:path}}")
async def pool_delete(poolid: str, csrf_token: str, ticket: str, db: AsyncSession = Depends(get_db)):
    try:
        pid = P.poolid(poolid)
    except P.DcPayloadError as e:
        raise _bad(e)
    await PveApi(ticket, csrf_token).delete("/pools", {"poolid": pid}, what=f"Remove pool {pid}")
    await audit(db, "pve_pool_delete", {"poolid": pid}, ticket=ticket)
    return {"ok": True}


# ── Roles ────────────────────────────────────────────────────────────────────
async def _privileges(api: PveApi):
    roles = await api.get("/access/roles", what="Read roles")
    return sorted({p for r in roles or [] for p in str(r.get("privs") or "").split(",") if p}), roles or []


@router.post(f"{BASE}/roles")
async def role_create(csrf_token: str, ticket: str, body: Dict[str, Any] = Body(...), db: AsyncSession = Depends(get_db)):
    api = PveApi(ticket, csrf_token)
    known, _roles = await _privileges(api)
    try:
        rid = P.roleid(body.get("roleid"))
        privs = P.build_role_privs(body.get("privs"), known)
    except P.DcPayloadError as e:
        raise _bad(e)
    if rid.startswith("LocalPVE") or rid.startswith("PVE") or rid in ("Administrator", "NoAccess"):
        raise HTTPException(409, "That name is reserved (Proxmox's built-in roles start with PVE; LocalPVE* is the app's).")
    await api.post("/access/roles", {"roleid": rid, "privs": privs}, what=f"Create role {rid}")
    await audit(db, "pve_role_create", {"roleid": rid, "privs": privs}, ticket=ticket)
    return {"ok": True}


@router.put(f"{BASE}/roles/{{roleid}}")
async def role_update(roleid: str, csrf_token: str, ticket: str, body: Dict[str, Any] = Body(...),
                      db: AsyncSession = Depends(get_db)):
    api = PveApi(ticket, csrf_token)
    known, roles = await _privileges(api)
    try:
        rid = P.roleid(roleid)
        privs = P.build_role_privs(body.get("privs"), known)
    except P.DcPayloadError as e:
        raise _bad(e)
    role = next((r for r in roles if r.get("roleid") == rid), None)
    if role is None:
        raise HTTPException(404, f"Role {rid} doesn't exist.")
    why = P.protected_role(role)
    if why:
        raise HTTPException(409, why)
    await api.put(f"/access/roles/{seg(rid)}", {"privs": privs}, what=f"Change role {rid}")
    await audit(db, "pve_role_update", {"roleid": rid, "privs": privs}, ticket=ticket)
    return {"ok": True}


@router.delete(f"{BASE}/roles/{{roleid}}")
async def role_delete(roleid: str, csrf_token: str, ticket: str, db: AsyncSession = Depends(get_db)):
    api = PveApi(ticket, csrf_token)
    _known, roles = await _privileges(api)
    try:
        rid = P.roleid(roleid)
    except P.DcPayloadError as e:
        raise _bad(e)
    role = next((r for r in roles if r.get("roleid") == rid), None)
    if role is None:
        raise HTTPException(404, f"Role {rid} doesn't exist.")
    why = P.protected_role(role)
    if why:
        raise HTTPException(409, why)
    await api.delete(f"/access/roles/{seg(rid)}", what=f"Remove role {rid}")
    await audit(db, "pve_role_delete", {"roleid": rid}, ticket=ticket)
    return {"ok": True}


# ── ACL ──────────────────────────────────────────────────────────────────────
async def _acl(body: Dict[str, Any], delete: bool, csrf_token: str, ticket: str, db: AsyncSession):
    try:
        data = P.build_acl(body, delete=delete)
    except P.DcPayloadError as e:
        raise _bad(e)
    who = data.get("users") or data.get("groups") or data.get("tokens")
    if data.get("users") == _service_user() or data.get("users") == "root@pam":
        raise HTTPException(409, f"Permissions of {who} are managed outside this page.")
    if delete and data.get("groups", "").startswith("lpve-") and data["path"] == "/":
        raise HTTPException(409, "Local-PVE's own group permissions on / are managed by User Management.")
    await PveApi(ticket, csrf_token).put("/access/acl", data,
                                         what=("Remove" if delete else "Add") + f" the permission for {who} on {data['path']}")
    await audit(db, "pve_acl_delete" if delete else "pve_acl_add", data, ticket=ticket)
    return {"ok": True}


@router.put(f"{BASE}/acl")
async def acl_add(csrf_token: str, ticket: str, body: Dict[str, Any] = Body(...), db: AsyncSession = Depends(get_db)):
    return await _acl(body, False, csrf_token, ticket, db)


@router.delete(f"{BASE}/acl")
async def acl_delete(csrf_token: str, ticket: str, body: Dict[str, Any] = Body(...), db: AsyncSession = Depends(get_db)):
    return await _acl(body, True, csrf_token, ticket, db)
