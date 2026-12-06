"""
Agents settings (Phase 4): global action defaults and per-agent overrides. Included by routes/agents.py.

  GET  /agent-settings                     any signed-in role: {settings, builtin, overrides: [agent ids]}
  PUT  /agent-settings                     admin: {settings} -> validated, stored, and pushed to every online agent
                                           whose pushed config changed (the global screenshot watcher for agents
                                           without their own; the tray policy for agents without an override)
  GET  /agent-settings/agents/{agent_id}   any signed-in role: {overrides, effective, watcher: {source, config}}
  PUT  /agent-settings/agents/{agent_id}   admin: {overrides} (sparse; {} clears them); pushed to the agent when
                                           online and its pushed config changed (`pushed` in the reply)

The pushed config (services/agent_settings_pure.pushed_config) = the agent's own config, the global watcher when it
has none, and `tray: {allow_update}` (agent 2.5.1: may a logged-on user update the agent from the tray icon).

Validation: services/agent_settings_pure.py. Every write is audit-logged (`agent_settings`,
`agent_settings_agent`); audit failures never fail a request.
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from Modules.services import agent_settings_pure as S
from Modules.services import agent_settings_store as SS
from Modules.services import pve_lookup
from Modules.services.agent_hub import hub
from Modules.services.agent_store import get_agent_store
from Modules.services.agents_pure import ParamError

router = APIRouter()


async def _caller(ticket: str = Query(...), csrf_token: Optional[str] = Query(None)) -> Dict[str, Any]:
    return await pve_lookup.resolve_caller(ticket)


async def _admin(caller: Dict[str, Any] = Depends(_caller)) -> Dict[str, Any]:
    if caller.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Agents settings: this needs an admin.")
    return caller


async def _audit(store, action: str, who: Optional[str], details: Dict[str, Any]) -> None:
    try:
        await store.audit(action, who, details)
    except Exception:
        pass


class GlobalBody(BaseModel):
    settings: Optional[Dict[str, Any]] = None


class OverridesBody(BaseModel):
    overrides: Optional[Dict[str, Any]] = None


async def _agent_or_404(store, agent_id: str) -> Dict[str, Any]:
    agent = await store.get_agent(agent_id)
    if agent is None:
        raise HTTPException(status_code=404, detail="Agent not found")
    return agent


async def _agent_view(agent: Dict[str, Any]) -> Dict[str, Any]:
    g = await SS.load_global()
    overrides = await SS.load_overrides(agent["id"])
    own = agent.get("config") or {}
    effective_cfg = S.effective_agent_config(own, g)
    return {
        "agent_id": agent["id"],
        "overrides": overrides,
        "effective": S.merge_settings(g, overrides),
        "watcher": {"source": S.watcher_source(own, g), "config": effective_cfg.get(S.WATCHER_KEY)},
        "recorder": {"source": S.recorder_source(own, g), "config": effective_cfg.get(S.RECORDER_KEY)},
    }


@router.get("/agent-settings")
async def get_global(caller=Depends(_caller)):
    g = await SS.load_global()
    try:
        scopes = [s for s in await SS.get_settings_store().scopes() if s != SS.GLOBAL_SCOPE]
    except Exception:
        scopes = []
    return {"settings": g, "builtin": S.builtin_settings(), "overrides": sorted(scopes)}


@router.put("/agent-settings")
async def put_global(body: GlobalBody, caller=Depends(_admin), store=Depends(get_agent_store)):
    try:
        clean = S.validate_global(body.settings)
    except ParamError as e:
        raise HTTPException(status_code=400, detail=str(e))
    before = await SS.load_global()
    try:
        await SS.get_settings_store().put(SS.GLOBAL_SCOPE, clean, caller.get("username"))
    except Exception:
        raise HTTPException(status_code=503, detail="Could not save the agents settings (database unavailable).")
    SS.invalidate(SS.GLOBAL_SCOPE)

    # Online agents get their new config when the save changed it: the global watcher (agents without their own)
    # and the tray policy (agents without an override).
    pushed = 0
    for agent_id in list(hub.connections):
        if not hub.is_online(agent_id):
            continue
        try:
            agent = await store.get_agent(agent_id)
        except Exception:
            agent = None
        if agent is None:
            continue
        own = agent.get("config") or {}
        overrides = await SS.load_overrides(agent_id)
        new = S.pushed_config(own, clean, overrides)
        if new == S.pushed_config(own, before, overrides):
            continue
        if await hub.push_config(agent_id, new):
            pushed += 1
    await _audit(store, "agent_settings", caller.get("username"), {"settings": clean, "pushed": pushed})
    return {"settings": clean, "pushed": pushed}


@router.get("/agent-settings/agents/{agent_id}")
async def get_agent_settings(agent_id: str, caller=Depends(_caller), store=Depends(get_agent_store)):
    return await _agent_view(await _agent_or_404(store, agent_id))


@router.put("/agent-settings/agents/{agent_id}")
async def put_agent_settings(agent_id: str, body: OverridesBody, caller=Depends(_admin),
                             store=Depends(get_agent_store)):
    agent = await _agent_or_404(store, agent_id)
    try:
        clean = S.validate_overrides(body.overrides)
    except ParamError as e:
        raise HTTPException(status_code=400, detail=str(e))
    before = await SS.load_overrides(agent["id"])
    try:
        if clean:
            await SS.get_settings_store().put(agent["id"], clean, caller.get("username"))
        else:
            await SS.get_settings_store().delete(agent["id"])
    except Exception:
        raise HTTPException(status_code=503, detail="Could not save the agent's settings (database unavailable).")
    SS.invalidate(agent["id"])
    # The tray policy may have changed for this agent: push it when it is online.
    g = await SS.load_global()
    own = agent.get("config") or {}
    new = S.pushed_config(own, g, clean)
    pushed = False
    if new != S.pushed_config(own, g, before) and hub.is_online(agent["id"]):
        pushed = await hub.push_config(agent["id"], new)
    await _audit(store, "agent_settings_agent", caller.get("username"),
                 {"agent_id": agent["id"], "overrides": clean, "pushed": pushed})
    return await _agent_view(agent) | {"pushed": pushed}
