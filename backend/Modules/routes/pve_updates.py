"""
PVE Management → Updates (2026-12-06), and the node terminal the Upgrade button (and Ceph's install) uses.

  GET  /pve/nodes/{node}/updates                     → {packages, versions (key PVE packages), last_refresh, subscription}
  POST /pve/nodes/{node}/updates/refresh             → apt-get update as a task → {upid}
  GET  /pve/nodes/{node}/updates/changelog?name=     → {changelog} for one package
  GET  /pve/nodes/{node}/updates/repositories        → {files, errors, infos, standard, digest} (shaped)
  PUT  /pve/nodes/{node}/updates/repositories        → enable/disable one entry {path, index, enabled, digest}
  POST /pve/nodes/{node}/updates/repositories        → add a standard repository {handle}
  POST /pve/nodes/{node}/shell                       → open a termproxy {cmd: upgrade|ceph_install|login, opts} → {port, vncticket, user, upid}
  WS   /ws/pve-shell/{node}?port&vncticket&user&ticket → relay to Proxmox's vncwebsocket (termproxy protocol)

The terminal relay speaks Proxmox's termproxy protocol to the node and a simpler one to the browser:
browser → relay: text JSON {"t":"d","d":"<input>"} or {"t":"r","c":cols,"r":rows}; relay → browser: raw output bytes.
The relay sends the `user:vncticket` line itself, drops the first "OK", and pings every 25 s.
Proxmox lets only root@pam run `upgrade` and `ceph_install` (Sys.Console otherwise for `login`); the page says so.
Everything here is admin-only for writes (permissions_pure: /pve/* writes and WS /ws/pve-shell/*).
"""
import asyncio
import json
import os
import ssl
from typing import Any, Dict

import websockets
from fastapi import APIRouter, Body, Depends, HTTPException, WebSocket, WebSocketDisconnect
from sqlalchemy.ext.asyncio import AsyncSession

from Modules.database.connection import get_db
from Modules.services import pve_dc_pure as P
from Modules.services.pve_api import PveApi, _log, audit, seg

router = APIRouter()

# Packages whose versions the page shows first (Proxmox's "Package versions" list, the important part).
KEY_PACKAGES = ("proxmox-ve", "pve-manager", "proxmox-kernel-helper", "pve-qemu-kvm", "qemu-server", "lxc-pve",
                "pve-container", "proxmox-backup-client", "ceph", "ceph-common", "zfsutils-linux", "corosync")


def _node(node: str) -> str:
    try:
        return P.node_name(node)
    except P.DcPayloadError as e:
        raise HTTPException(400, str(e))


@router.get("/pve/nodes/{node}/updates")
async def updates(node: str, csrf_token: str, ticket: str):
    n = _node(node)
    api = PveApi(ticket, csrf_token)
    pkgs, versions, sub, tasks = await asyncio.gather(
        api.get(f"/nodes/{seg(n)}/apt/update", what="Read available updates"),
        api.try_get(f"/nodes/{seg(n)}/apt/versions"),
        api.try_get(f"/nodes/{seg(n)}/subscription"),
        api.try_get(f"/nodes/{seg(n)}/tasks", {"typefilter": "aptupdate", "limit": 1}),
    )
    packages = sorted(({
        "package": p.get("Package"), "title": p.get("Title"), "old": p.get("OldVersion"), "new": p.get("Version"),
        "origin": p.get("Origin"), "section": p.get("Section"), "priority": p.get("Priority"),
        "description": p.get("Description"),
    } for p in pkgs or [] if isinstance(p, dict)), key=lambda p: (str(p["origin"]) != "Proxmox", str(p["package"])))
    vers = [{"package": v.get("Package"), "version": v.get("OldVersion") or v.get("Version"),
             "running": v.get("RunningKernel") or v.get("ManagerVersion")}
            for v in versions or [] if isinstance(v, dict) and v.get("Package") in KEY_PACKAGES]
    last = (tasks or [None])[0] if tasks else None
    return {
        "packages": packages,
        "versions": sorted(vers, key=lambda v: KEY_PACKAGES.index(v["package"])),
        "last_refresh": {"time": last.get("endtime") or last.get("starttime"), "status": last.get("status"),
                         "upid": last.get("upid")} if isinstance(last, dict) else None,
        "subscription": {"status": (sub or {}).get("status"), "level": (sub or {}).get("level"),
                         "message": (sub or {}).get("message")} if sub else None,
    }


@router.post("/pve/nodes/{node}/updates/refresh")
async def updates_refresh(node: str, csrf_token: str, ticket: str, db: AsyncSession = Depends(get_db)):
    n = _node(node)
    upid = await PveApi(ticket, csrf_token).post(f"/nodes/{seg(n)}/apt/update", {}, what="Refresh the package lists")
    await audit(db, "pve_updates_refresh", {"node": n}, ticket=ticket, node=n)
    return {"upid": upid}


@router.get("/pve/nodes/{node}/updates/changelog")
async def updates_changelog(node: str, name: str, csrf_token: str, ticket: str):
    n = _node(node)
    try:
        pkg = P.package_name(name)
    except P.DcPayloadError as e:
        raise HTTPException(400, str(e))
    text = await PveApi(ticket, csrf_token).get(f"/nodes/{seg(n)}/apt/changelog", {"name": pkg},
                                                what=f"Read the changelog of {pkg}")
    return {"changelog": text if isinstance(text, str) else ""}


@router.get("/pve/nodes/{node}/updates/repositories")
async def repositories(node: str, csrf_token: str, ticket: str):
    n = _node(node)
    data = await PveApi(ticket, csrf_token).get(f"/nodes/{seg(n)}/apt/repositories", what="Read the repositories")
    data = data or {}
    infos = data.get("infos") or []
    files = []
    for f in data.get("files") or []:
        entries = []
        for i, r in enumerate(f.get("repositories") or []):
            notes = [x.get("message") for x in infos
                     if x.get("path") == f.get("path") and x.get("index") == i and x.get("kind") in ("warning", "badge")]
            origin = next((x.get("message") for x in infos
                           if x.get("path") == f.get("path") and x.get("index") == i and x.get("kind") == "origin"), None)
            entries.append({
                "index": i, "enabled": bool(r.get("Enabled")), "types": r.get("Types") or [],
                "uris": r.get("URIs") or [], "suites": r.get("Suites") or [], "components": r.get("Components") or [],
                "comment": r.get("Comment"), "origin": origin, "notes": [x for x in notes if x],
            })
        files.append({"path": f.get("path"), "type": f.get("file-type"), "entries": entries})
    return {
        "files": files,
        "errors": [{"path": e.get("path"), "error": e.get("error")} for e in data.get("errors") or []],
        "standard": [{"handle": s.get("handle"), "name": s.get("name"), "status": s.get("status"),
                      "description": s.get("description")} for s in data.get("standard-repos") or []],
        "digest": data.get("digest"),
    }


@router.put("/pve/nodes/{node}/updates/repositories")
async def repository_toggle(node: str, csrf_token: str, ticket: str, body: Dict[str, Any] = Body(...),
                            db: AsyncSession = Depends(get_db)):
    n = _node(node)
    try:
        data = P.repo_toggle(body)
    except P.DcPayloadError as e:
        raise HTTPException(400, str(e))
    await PveApi(ticket, csrf_token).post(f"/nodes/{seg(n)}/apt/repositories", data,
                                          what=("Enable" if data["enabled"] else "Disable") + " the repository")
    await audit(db, "pve_repo_toggle", {"node": n, **{k: v for k, v in data.items() if k != "digest"}}, ticket=ticket, node=n)
    return {"ok": True}


@router.post("/pve/nodes/{node}/updates/repositories")
async def repository_add(node: str, csrf_token: str, ticket: str, body: Dict[str, Any] = Body(...),
                         db: AsyncSession = Depends(get_db)):
    n = _node(node)
    api = PveApi(ticket, csrf_token)
    current = await api.get(f"/nodes/{seg(n)}/apt/repositories", what="Read the repositories") or {}
    try:
        handle = P.repo_handle(body.get("handle"), [s.get("handle") for s in current.get("standard-repos") or []])
    except P.DcPayloadError as e:
        raise HTTPException(400, str(e))
    data: Dict[str, Any] = {"handle": handle}
    digest = body.get("digest") or current.get("digest")
    if digest:
        data["digest"] = str(digest)[:128]
    await api.put(f"/nodes/{seg(n)}/apt/repositories", data, what=f"Add the {handle} repository")
    await audit(db, "pve_repo_add", {"node": n, "handle": handle}, ticket=ticket, node=n)
    return {"ok": True}


# ── Node terminal (termproxy) ────────────────────────────────────────────────
@router.post("/pve/nodes/{node}/shell")
async def shell_open(node: str, csrf_token: str, ticket: str, body: Dict[str, Any] = Body(default={}),
                     db: AsyncSession = Depends(get_db)):
    n = _node(node)
    try:
        cmd, opts = P.term_command(body.get("cmd"), body.get("opts"))
    except P.DcPayloadError as e:
        raise HTTPException(400, str(e))
    data: Dict[str, Any] = {"cmd": cmd}
    if opts:
        data["cmd-opts"] = opts
    res = await PveApi(ticket, csrf_token).post(f"/nodes/{seg(n)}/termproxy", data, what="Open the node terminal")
    await audit(db, f"pve_shell_{cmd}", {"node": n, "cmd": cmd, "opts": opts}, ticket=ticket, node=n)
    return {"port": (res or {}).get("port"), "vncticket": (res or {}).get("ticket"), "user": (res or {}).get("user"),
            "upid": (res or {}).get("upid")}


def term_frame(msg: str) -> bytes:
    """Browser JSON → termproxy frame: '0:<bytes>:<data>' (input) or '1:<cols>:<rows>:' (resize). Pure."""
    try:
        m = json.loads(msg)
    except ValueError:
        return b""
    if not isinstance(m, dict):
        return b""
    if m.get("t") == "d" and isinstance(m.get("d"), str):
        raw = m["d"].encode("utf-8")
        return b"0:" + str(len(raw)).encode() + b":" + raw
    if m.get("t") == "r":
        try:
            cols, rows = int(m.get("c")), int(m.get("r"))
        except (TypeError, ValueError):
            return b""
        if 1 <= cols <= 1000 and 1 <= rows <= 1000:
            return f"1:{cols}:{rows}:".encode()
    return b""


@router.websocket("/ws/pve-shell/{node}")
async def shell_relay(websocket: WebSocket, node: str, port: str = "", vncticket: str = "", user: str = "",
                      ticket: str = ""):
    await websocket.accept()
    try:
        n = P.node_name(node)
    except P.DcPayloadError:
        await websocket.close(code=1008, reason="Unknown node")
        return
    if not port.isdigit() or not vncticket or not user or len(user) > 200 or "\n" in user:
        await websocket.close(code=1008, reason="Bad terminal parameters")
        return
    host = os.getenv("PROXMOX_HOST", "pve.home.lab")
    from urllib.parse import quote_plus
    uri = (f"wss://{host}:{os.getenv('PROXMOX_PORT', '8006')}/api2/json/nodes/{quote_plus(n)}/vncwebsocket"
           f"?port={port}&vncticket={quote_plus(vncticket)}")
    ctx = ssl.create_default_context()
    if not os.getenv("VERIFY_SSL", "false").lower().startswith("t"):
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    try:
        async with websockets.connect(uri, extra_headers={"Cookie": f"PVEAuthCookie={ticket}"},
                                      subprotocols=["binary"], ssl=ctx, max_size=None) as remote:
            await remote.send(f"{user}:{vncticket}\n".encode())
            _log().info(f"Node terminal open: node={n}")
            first = True

            async def to_node():
                while True:
                    msg = await websocket.receive()
                    if msg["type"] == "websocket.disconnect":
                        return
                    text = msg.get("text")
                    if text is None and msg.get("bytes") is not None:
                        text = msg["bytes"].decode("utf-8", "replace")
                    frame = term_frame(text or "")
                    if frame:
                        await remote.send(frame)

            async def to_browser():
                nonlocal first
                async for data in remote:
                    b = data if isinstance(data, bytes) else data.encode()
                    if first:
                        first = False
                        if b.startswith(b"OK"):
                            b = b[2:]
                    if b:
                        await websocket.send_bytes(b)

            async def ping():
                while True:
                    await asyncio.sleep(25)
                    await remote.send(b"2")

            tasks = [asyncio.create_task(t()) for t in (to_node, to_browser, ping)]
            done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for t in pending:
                t.cancel()
            for t in done:
                exc = t.exception()
                if exc and not isinstance(exc, (WebSocketDisconnect, websockets.exceptions.ConnectionClosed)):
                    _log().warning(f"Node terminal relay error ({n}): {exc!r}")
            _log().info(f"Node terminal closed: node={n}")
    except Exception as e:
        _log().warning(f"Node terminal could not connect ({n}): {e!r}")
        try:
            await websocket.close(code=1011, reason=f"Proxmox terminal connection failed: {e}"[:120])
        except Exception:
            pass
        return
    try:
        await websocket.close()
    except Exception:
        pass
