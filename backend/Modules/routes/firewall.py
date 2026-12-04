"""
Firewall routes.
- VM firewall: /vm/{node}/qemu/{vmid}/firewall/* (frontend: ExpandedRow/Firewall/FirewallView.tsx).
- Datacenter, node and security-group firewalls: /firewall/* (frontend: the admin-only
  Firewall page, Components/Firewall/FirewallAdminView.tsx). The page is hidden from other
  roles in the UI only; Proxmox itself enforces Sys.Audit / Sys.Modify on the caller's ticket.

Same auth convention as the rest of the API: csrf_token and ticket as query params, forwarded
to Proxmox. Sync Proxmox calls run in the threadpool so they don't block the event loop.
Every write is audit-logged (never failing the request).
"""
from typing import Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from Modules.database.connection import get_db
from Modules.models import (
    FirewallLevelOptionsRequest, FirewallOptionsRequest, FirewallRulePatch, FirewallRuleRequest,
    NicFirewallRequest, SecurityGroupRequest,
)
from Modules.services.db_service import log_action
from Modules.services.firewall_service import FirewallService

router = APIRouter()


def get_firewall_service() -> FirewallService:
    from main import log_file
    return FirewallService(log_file=log_file)


async def _audit(db: AsyncSession, action: str, node: Optional[str], vmid: Optional[int], details: dict) -> None:
    try:
        await log_action(db, action=action, node=node, vmid=vmid, details=details)
    except Exception as e:  # audit logging never fails a request
        from main import logger
        logger.warning(f"Audit log failed for {action}: {e}")


@router.get("/vm/{node}/qemu/{vmid}/firewall")
async def firewall_overview(
    node: str, vmid: int, csrf_token: str, ticket: str,
    svc: FirewallService = Depends(get_firewall_service),
):
    """Options, rules, per-NIC flags, datacenter/node firewall state and the digests to write with."""
    return await run_in_threadpool(svc.get_overview, node, vmid, csrf_token, ticket)


@router.get("/vm/{node}/qemu/{vmid}/firewall/references")
async def firewall_references(
    node: str, vmid: int, csrf_token: str, ticket: str,
    svc: FirewallService = Depends(get_firewall_service),
):
    """Macros, security groups and the aliases/ipsets a rule can use as source or destination."""
    return await run_in_threadpool(svc.get_references, node, vmid, csrf_token, ticket)


@router.put("/vm/{node}/qemu/{vmid}/firewall/options")
async def firewall_update_options(
    node: str, vmid: int, req: FirewallOptionsRequest, csrf_token: str, ticket: str,
    svc: FirewallService = Depends(get_firewall_service),
    db: AsyncSession = Depends(get_db),
):
    opts = req.model_dump(exclude={"digest"}, exclude_none=True)
    await run_in_threadpool(svc.update_options, node, vmid, opts, req.digest, csrf_token, ticket)
    await _audit(db, "firewall_options", node, vmid, opts)
    return {"ok": True}


@router.post("/vm/{node}/qemu/{vmid}/firewall/rules")
async def firewall_add_rule(
    node: str, vmid: int, req: FirewallRuleRequest, csrf_token: str, ticket: str,
    svc: FirewallService = Depends(get_firewall_service),
    db: AsyncSession = Depends(get_db),
):
    rule = req.to_rule()
    await run_in_threadpool(svc.add_rule, node, vmid, rule, req.pos, req.digest, csrf_token, ticket)
    await _audit(db, "firewall_rule_add", node, vmid, {k: v for k, v in rule.items() if v not in (None, "")})
    return {"ok": True}


@router.put("/vm/{node}/qemu/{vmid}/firewall/rules/{pos}")
async def firewall_update_rule(
    node: str, vmid: int, pos: int, req: FirewallRuleRequest, csrf_token: str, ticket: str,
    svc: FirewallService = Depends(get_firewall_service),
    db: AsyncSession = Depends(get_db),
):
    rule = req.to_rule()
    await run_in_threadpool(svc.update_rule, node, vmid, pos, rule, req.digest, csrf_token, ticket)
    await _audit(db, "firewall_rule_update", node, vmid,
                 {"pos": pos, **{k: v for k, v in rule.items() if v not in (None, "")}})
    return {"ok": True}


@router.patch("/vm/{node}/qemu/{vmid}/firewall/rules/{pos}")
async def firewall_patch_rule(
    node: str, vmid: int, pos: int, req: FirewallRulePatch, csrf_token: str, ticket: str,
    svc: FirewallService = Depends(get_firewall_service),
    db: AsyncSession = Depends(get_db),
):
    if (req.moveto is None) == (req.enable is None):
        raise HTTPException(status_code=400, detail="Send exactly one of moveto or enable.")
    if req.moveto is not None:
        await run_in_threadpool(svc.move_rule, node, vmid, pos, req.moveto, req.digest, csrf_token, ticket)
        await _audit(db, "firewall_rule_move", node, vmid, {"pos": pos, "moveto": req.moveto})
    else:
        await run_in_threadpool(svc.set_rule_enabled, node, vmid, pos, bool(req.enable), req.digest, csrf_token, ticket)
        await _audit(db, "firewall_rule_enable" if req.enable else "firewall_rule_disable", node, vmid, {"pos": pos})
    return {"ok": True}


@router.delete("/vm/{node}/qemu/{vmid}/firewall/rules/{pos}")
async def firewall_delete_rule(
    node: str, vmid: int, pos: int, csrf_token: str, ticket: str,
    digest: Optional[str] = Query(None),
    svc: FirewallService = Depends(get_firewall_service),
    db: AsyncSession = Depends(get_db),
):
    await run_in_threadpool(svc.delete_rule, node, vmid, pos, digest, csrf_token, ticket)
    await _audit(db, "firewall_rule_delete", node, vmid, {"pos": pos})
    return {"ok": True}


@router.put("/vm/{node}/qemu/{vmid}/firewall/nic/{net}")
async def firewall_set_nic(
    node: str, vmid: int, net: str, csrf_token: str, ticket: str,
    req: NicFirewallRequest = Body(...),
    svc: FirewallService = Depends(get_firewall_service),
    db: AsyncSession = Depends(get_db),
):
    result = await run_in_threadpool(svc.set_nic_firewall, node, vmid, net, req.firewall, req.digest, csrf_token, ticket)
    await _audit(db, "firewall_nic", node, vmid, {"nic": net, "firewall": req.firewall})
    return result


# ── Datacenter / node / security group (admin page) ─────────────────────────
# scope: cluster | node | group; `name` is the node or group name (not used for cluster).

def _scope_node(scope: str, name: Optional[str]) -> Optional[str]:
    return name if scope == "node" else None


def _scope_details(scope: str, name: Optional[str], extra: dict) -> dict:
    return {"scope": scope, **({"name": name} if name else {}), **extra}


@router.get("/firewall/nodes")
async def firewall_nodes(csrf_token: str, ticket: str, svc: FirewallService = Depends(get_firewall_service)):
    return await run_in_threadpool(svc.list_nodes, csrf_token, ticket)


@router.get("/firewall/references")
async def firewall_cluster_references(csrf_token: str, ticket: str,
                                      svc: FirewallService = Depends(get_firewall_service)):
    """Macros, security groups and datacenter aliases/ipsets, for the rule form."""
    return await run_in_threadpool(svc.get_cluster_references, csrf_token, ticket)


@router.post("/firewall/groups")
async def firewall_create_group(
    req: SecurityGroupRequest, csrf_token: str, ticket: str,
    svc: FirewallService = Depends(get_firewall_service), db: AsyncSession = Depends(get_db),
):
    await run_in_threadpool(svc.create_group, req.group, req.comment, csrf_token, ticket)
    await _audit(db, "firewall_group_create", None, None, {"group": req.group, "comment": req.comment})
    return {"ok": True}


@router.delete("/firewall/groups/{group}")
async def firewall_delete_group(
    group: str, csrf_token: str, ticket: str, digest: Optional[str] = Query(None),
    svc: FirewallService = Depends(get_firewall_service), db: AsyncSession = Depends(get_db),
):
    await run_in_threadpool(svc.delete_group, group, digest, csrf_token, ticket)
    await _audit(db, "firewall_group_delete", None, None, {"group": group})
    return {"ok": True}


@router.get("/firewall/scope/{scope}")
async def firewall_scope(
    scope: str, csrf_token: str, ticket: str, name: Optional[str] = Query(None),
    svc: FirewallService = Depends(get_firewall_service),
):
    """Options (cluster, node), rules and digests; the datacenter also lists the security groups."""
    return await run_in_threadpool(svc.get_scope, scope, name, csrf_token, ticket)


@router.put("/firewall/scope/{scope}/options")
async def firewall_scope_options(
    scope: str, req: FirewallLevelOptionsRequest, csrf_token: str, ticket: str, name: Optional[str] = Query(None),
    svc: FirewallService = Depends(get_firewall_service), db: AsyncSession = Depends(get_db),
):
    await run_in_threadpool(svc.update_scope_options, scope, name, req.options, req.digest, csrf_token, ticket)
    await _audit(db, f"firewall_{scope}_options", _scope_node(scope, name), None,
                 _scope_details(scope, name, {k: v for k, v in req.options.items() if v is not None}))
    return {"ok": True}


@router.post("/firewall/scope/{scope}/rules")
async def firewall_scope_add_rule(
    scope: str, req: FirewallRuleRequest, csrf_token: str, ticket: str, name: Optional[str] = Query(None),
    svc: FirewallService = Depends(get_firewall_service), db: AsyncSession = Depends(get_db),
):
    rule = req.to_rule()
    await run_in_threadpool(svc.scope_add_rule, scope, name, rule, req.pos, req.digest, csrf_token, ticket)
    await _audit(db, f"firewall_{scope}_rule_add", _scope_node(scope, name), None,
                 _scope_details(scope, name, {k: v for k, v in rule.items() if v not in (None, "")}))
    return {"ok": True}


@router.put("/firewall/scope/{scope}/rules/{pos}")
async def firewall_scope_update_rule(
    scope: str, pos: int, req: FirewallRuleRequest, csrf_token: str, ticket: str, name: Optional[str] = Query(None),
    svc: FirewallService = Depends(get_firewall_service), db: AsyncSession = Depends(get_db),
):
    rule = req.to_rule()
    await run_in_threadpool(svc.scope_update_rule, scope, name, pos, rule, req.digest, csrf_token, ticket)
    await _audit(db, f"firewall_{scope}_rule_update", _scope_node(scope, name), None,
                 _scope_details(scope, name, {"pos": pos, **{k: v for k, v in rule.items() if v not in (None, "")}}))
    return {"ok": True}


@router.patch("/firewall/scope/{scope}/rules/{pos}")
async def firewall_scope_patch_rule(
    scope: str, pos: int, req: FirewallRulePatch, csrf_token: str, ticket: str, name: Optional[str] = Query(None),
    svc: FirewallService = Depends(get_firewall_service), db: AsyncSession = Depends(get_db),
):
    if (req.moveto is None) == (req.enable is None):
        raise HTTPException(status_code=400, detail="Send exactly one of moveto or enable.")
    if req.moveto is not None:
        await run_in_threadpool(svc.scope_move_rule, scope, name, pos, req.moveto, req.digest, csrf_token, ticket)
        await _audit(db, f"firewall_{scope}_rule_move", _scope_node(scope, name), None,
                     _scope_details(scope, name, {"pos": pos, "moveto": req.moveto}))
    else:
        await run_in_threadpool(svc.scope_enable_rule, scope, name, pos, bool(req.enable), req.digest, csrf_token, ticket)
        await _audit(db, f"firewall_{scope}_rule_{'enable' if req.enable else 'disable'}", _scope_node(scope, name),
                     None, _scope_details(scope, name, {"pos": pos}))
    return {"ok": True}


@router.delete("/firewall/scope/{scope}/rules/{pos}")
async def firewall_scope_delete_rule(
    scope: str, pos: int, csrf_token: str, ticket: str, name: Optional[str] = Query(None),
    digest: Optional[str] = Query(None),
    svc: FirewallService = Depends(get_firewall_service), db: AsyncSession = Depends(get_db),
):
    await run_in_threadpool(svc.scope_delete_rule, scope, name, pos, digest, csrf_token, ticket)
    await _audit(db, f"firewall_{scope}_rule_delete", _scope_node(scope, name), None,
                 _scope_details(scope, name, {"pos": pos}))
    return {"ok": True}
