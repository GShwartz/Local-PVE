"""
Create LXC Container: the Proxmox calls behind the form (routes/lxc.py). Every call uses the caller's own ticket,
so Proxmox decides what they may see and do. Blocking `requests` calls: run them from a worker thread.

- templates(node)      container templates on every storage with `vztmpl` content (+ the storages that take them)
- storages(node)       storages that hold container root disks (`rootdir` content), with free space
- catalog(node)        the Proxmox appliance catalog (pveam), container templates only
- download(node, ...)  download one catalog template into a storage → task UPID
- create(node, req)    create one container → task UPID (Proxmox starts it in the same task when asked)

The dashboard's Containers table (2026-12-05):
- list_containers(node)          async: /nodes/{n}/lxc + each container's config (+ interfaces when running), in parallel
- status / details(node, vmid)   status/current; config → lxc_pure.config_summary
- power(node, vmid, action)      start | shutdown | stop | reboot → UPID
- delete(node, vmid)             stopped containers only (purge + unreferenced disks) → UPID
- snapshots / snapshot_create / snapshot_rollback / snapshot_delete
- vncproxy(node, vmid)           {port, ticket} for the console relay (main.py /ws/lxc-console/...)
"""
import asyncio
from typing import Any, Dict, List, Optional

import httpx
import requests
import urllib3
from fastapi import HTTPException

from Modules.logger import init_logger
from Modules.models import LxcCreateRequest, LxcTemplateDownload
from . import lxc_pure as P
from .lxc_create_payload import (
    LxcPayloadError, build_lxc_payload, catalog_entries, describe_template, redact, storage_id, template_file,
)

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
PROXMOX_BASE_URL = "https://pve.home.lab:8006/api2/json"   # same as the other services (see CLAUDE.md)


def proxmox_error(response: requests.Response) -> str:
    """Readable error text from a failed Proxmox response."""
    try:
        body = response.json()
        errors = body.get("errors")
        if isinstance(errors, dict) and errors:
            return "; ".join(f"{k}: {str(v).strip()}" for k, v in errors.items())
        return body.get("message") or response.reason or response.text
    except ValueError:
        return response.text or response.reason


class LxcService:
    def __init__(self, log_file: str, session: Optional[requests.Session] = None, base_url: str = PROXMOX_BASE_URL,
                 transport: Optional[httpx.AsyncBaseTransport] = None):
        self.logger = init_logger(log_file, __name__)
        self.session = session or requests.Session()
        self.session.verify = False
        self.base = base_url
        self.transport = transport  # tests: httpx.MockTransport for list_containers

    # ── plumbing ──
    def _auth(self, csrf_token: str, ticket: str) -> Dict[str, str]:
        self.session.cookies.set("PVEAuthCookie", ticket)
        return {"CSRFPreventionToken": csrf_token}

    def _get(self, path: str, headers: Dict[str, str], what: str, **params) -> Any:
        resp = self.session.get(f"{self.base}{path}", params=params or None, headers=headers, timeout=30)
        if not resp.ok:
            raise HTTPException(status_code=self._status(resp), detail=f"{what}: {proxmox_error(resp)}")
        return resp.json().get("data")

    @staticmethod
    def _status(resp: requests.Response) -> int:
        # Proxmox reports most refusals as 500: keep 401/403/404/400, the rest is a bad gateway.
        return resp.status_code if resp.status_code in (400, 401, 403, 404) else 502

    def _storages(self, node: str, content: str, headers: Dict[str, str]) -> List[Dict[str, Any]]:
        data = self._get(f"/nodes/{node}/storage", headers, f"Cannot list the storages of {node}",
                         content=content, enabled=1) or []
        return [{
            "storage": s.get("storage"),
            "type": s.get("type"),
            "avail": s.get("avail"),
            "total": s.get("total"),
            "active": bool(s.get("active", 1)),
            "shared": bool(s.get("shared", 0)),
        } for s in data if s.get("storage")]

    # ── reads ──
    def templates(self, node: str, csrf_token: str, ticket: str) -> Dict[str, Any]:
        headers = self._auth(csrf_token, ticket)
        stores = self._storages(node, "vztmpl", headers)
        templates: List[Dict[str, Any]] = []
        errors: List[str] = []
        for st in stores:
            try:
                items = self._get(f"/nodes/{node}/storage/{st['storage']}/content", headers,
                                  f"Cannot list templates on '{st['storage']}'", content="vztmpl") or []
            except HTTPException as e:
                errors.append(str(e.detail))
                continue
            for it in items:
                volid = it.get("volid") or ""
                name = volid.split("/", 1)[-1]
                templates.append({"volid": volid, "name": name, "storage": st["storage"], "size": it.get("size"),
                                  **{k: v for k, v in describe_template(name).items()}})
        templates.sort(key=lambda t: (t["label"].lower(), t["storage"]))
        return {"templates": templates, "storages": stores, "errors": errors}

    def storages(self, node: str, csrf_token: str, ticket: str) -> Dict[str, Any]:
        headers = self._auth(csrf_token, ticket)
        return {"storages": [s for s in self._storages(node, "rootdir", headers) if s["active"]]}

    def catalog(self, node: str, csrf_token: str, ticket: str) -> Dict[str, Any]:
        headers = self._auth(csrf_token, ticket)
        entries = catalog_entries(self._get(f"/nodes/{node}/aplinfo", headers, "Cannot read the template catalog") or [])
        note = None if entries else ("The node's template catalog is empty. Run `pveam update` on the node "
                                     "(Proxmox does it daily when the node has internet access).")
        return {"templates": entries, "note": note}

    # ── writes ──
    def download(self, node: str, req: LxcTemplateDownload, csrf_token: str, ticket: str) -> str:
        try:
            storage = storage_id(req.storage)
            name = template_file(req.template)
        except LxcPayloadError as e:
            raise HTTPException(status_code=400, detail=str(e))
        headers = self._auth(csrf_token, ticket)
        resp = self.session.post(f"{self.base}/nodes/{node}/aplinfo", data={"storage": storage, "template": name},
                                 headers=headers, timeout=60)
        if not resp.ok:
            raise HTTPException(status_code=self._status(resp), detail=f"Download refused: {proxmox_error(resp)}")
        self.logger.info(f"Template download started on {node}: {name} -> {storage}")
        return resp.json().get("data")

    def create(self, node: str, req: LxcCreateRequest, csrf_token: str, ticket: str) -> Dict[str, Any]:
        """Create one container; returns {upid, vmid, summary}. Retries the id when two creates race for it."""
        try:
            build_lxc_payload(req, 0)  # validate before touching Proxmox
        except LxcPayloadError as e:
            raise HTTPException(status_code=400, detail=str(e))
        headers = self._auth(csrf_token, ticket)
        last = None
        for _attempt in range(3):
            vmid = int(self._get("/cluster/nextid", headers, "Cannot get a free container id"))
            plan = build_lxc_payload(req, vmid)
            self.logger.info(f"Proxmox LXC create payload on {node}: {redact(plan.data)}")
            resp = self.session.post(f"{self.base}/nodes/{node}/lxc", data=plan.data, headers=headers, timeout=60)
            if resp.ok:
                return {"upid": resp.json().get("data"), "vmid": vmid, "summary": plan.summary}
            last = resp
            if "already exists" not in proxmox_error(resp):
                break
            self.logger.info(f"CT {vmid} was taken meanwhile; trying the next free id")
        raise HTTPException(status_code=self._status(last), detail=f"Proxmox refused the container: {proxmox_error(last)}")


    # ── dashboard: list ──
    async def list_containers(self, node: str, csrf_token: str, ticket: str) -> List[Dict[str, Any]]:
        """Every container on the node, one row each (lxc_pure.shape_container). A failed config or interfaces
        read only thins that row out; a failed list is an error (401 stays 401)."""
        headers = {"CSRFPreventionToken": csrf_token}
        cookies = {"PVEAuthCookie": ticket}
        base = f"{self.base}/nodes/{node}/lxc"
        async with httpx.AsyncClient(verify=False, timeout=10.0, transport=self.transport,
                                     headers=headers, cookies=cookies) as client:
            try:
                r = await client.get(base)
            except httpx.HTTPError as e:
                raise HTTPException(status_code=502, detail=f"Cannot read the containers: {e}")
            if r.status_code == 401:
                raise HTTPException(status_code=401, detail="Proxmox ticket expired")
            if r.status_code >= 400:
                detail = (r.json().get("message") if r.headers.get("content-type", "").startswith("application/json")
                          else None) or r.reason_phrase
                raise HTTPException(status_code=r.status_code if r.status_code in (400, 403, 404) else 502,
                                    detail=f"Cannot read the containers: {detail}")
            items = r.json().get("data") or []

            async def data(url: str) -> Any:
                try:
                    resp = await client.get(url)
                    return resp.json().get("data") if resp.status_code == 200 else None
                except (httpx.HTTPError, ValueError):
                    return None

            async def one(item: Dict[str, Any]) -> Dict[str, Any]:
                vmid = item.get("vmid")
                running = item.get("status") == "running"
                config, interfaces = await asyncio.gather(
                    data(f"{base}/{vmid}/config"),
                    data(f"{base}/{vmid}/interfaces") if running else asyncio.sleep(0, result=None),
                )
                return P.shape_container(item, config, interfaces, node)

            rows = await asyncio.gather(*(one(i) for i in items if isinstance(i, dict) and i.get("vmid") is not None))
        return P.sort_rows(rows)

    # ── dashboard: one container ──
    def _ct(self, node: str, vmid: int) -> str:
        return f"/nodes/{node}/lxc/{int(vmid)}"

    def _write(self, method: str, path: str, headers: Dict[str, str], what: str, data: Optional[dict] = None,
               params: Optional[dict] = None) -> Any:
        resp = self.session.request(method, f"{self.base}{path}", data=data, params=params, headers=headers, timeout=60)
        if not resp.ok:
            raise HTTPException(status_code=self._status(resp), detail=f"{what}: {proxmox_error(resp)}")
        return resp.json().get("data")

    def status(self, node: str, vmid: int, csrf_token: str, ticket: str) -> Dict[str, Any]:
        headers = self._auth(csrf_token, ticket)
        d = self._get(f"{self._ct(node, vmid)}/status/current", headers, "Cannot read the container's state") or {}
        return {"status": d.get("status", ""), "lock": d.get("lock") or None, "uptime": int(d.get("uptime") or 0),
                "name": d.get("name") or None}

    def details(self, node: str, vmid: int, csrf_token: str, ticket: str) -> Dict[str, Any]:
        headers = self._auth(csrf_token, ticket)
        config = self._get(f"{self._ct(node, vmid)}/config", headers, "Cannot read the container's settings") or {}
        return P.config_summary(config)

    def power(self, node: str, vmid: int, action: str, csrf_token: str, ticket: str) -> str:
        try:
            action = P.power_action(action)
        except P.LxcInputError as e:
            raise HTTPException(status_code=400, detail=str(e))
        headers = self._auth(csrf_token, ticket)
        upid = self._write("POST", f"{self._ct(node, vmid)}/status/{action}", headers, f"Proxmox refused {action}")
        self.logger.info(f"CT {vmid} on {node}: {action} ({upid})")
        return upid

    def delete(self, node: str, vmid: int, csrf_token: str, ticket: str) -> str:
        headers = self._auth(csrf_token, ticket)
        state = self._get(f"{self._ct(node, vmid)}/status/current", headers, "Cannot read the container's state") or {}
        if state.get("status") != "stopped":
            raise HTTPException(status_code=409, detail="Stop the container before removing it.")
        upid = self._write("DELETE", self._ct(node, vmid), headers, "Proxmox refused to remove the container",
                           params={"purge": 1, "destroy-unreferenced-disks": 1})
        self.logger.info(f"CT {vmid} on {node}: remove ({upid})")
        return upid

    def snapshots(self, node: str, vmid: int, csrf_token: str, ticket: str) -> List[Dict[str, Any]]:
        headers = self._auth(csrf_token, ticket)
        return P.snapshots(self._get(f"{self._ct(node, vmid)}/snapshot", headers, "Cannot read the snapshots"))

    def snapshot_create(self, node: str, vmid: int, name: str, description: str, csrf_token: str, ticket: str) -> str:
        try:
            name = P.snapshot_name(name)
            description = P.snapshot_description(description)
        except P.LxcInputError as e:
            raise HTTPException(status_code=400, detail=str(e))
        headers = self._auth(csrf_token, ticket)
        data = {"snapname": name, **({"description": description} if description else {})}
        return self._write("POST", f"{self._ct(node, vmid)}/snapshot", headers, "Proxmox refused the snapshot", data=data)

    def snapshot_rollback(self, node: str, vmid: int, name: str, csrf_token: str, ticket: str) -> str:
        try:
            name = P.snapshot_name(name)
        except P.LxcInputError as e:
            raise HTTPException(status_code=400, detail=str(e))
        headers = self._auth(csrf_token, ticket)
        return self._write("POST", f"{self._ct(node, vmid)}/snapshot/{name}/rollback", headers,
                           "Proxmox refused the rollback")

    def snapshot_delete(self, node: str, vmid: int, name: str, csrf_token: str, ticket: str) -> str:
        try:
            name = P.snapshot_name(name)
        except P.LxcInputError as e:
            raise HTTPException(status_code=400, detail=str(e))
        headers = self._auth(csrf_token, ticket)
        return self._write("DELETE", f"{self._ct(node, vmid)}/snapshot/{name}", headers,
                           "Proxmox refused to delete the snapshot")

    def vncproxy(self, node: str, vmid: int, csrf_token: str, ticket: str) -> Dict[str, str]:
        headers = self._auth(csrf_token, ticket)
        d = self._write("POST", f"{self._ct(node, vmid)}/vncproxy", headers, "Cannot open the console",
                        data={"websocket": 1}) or {}
        return {"port": str(d.get("port", "")), "ticket": d.get("ticket", "")}
