from Modules.models import VMCreateRequest, VMUpdateRequest, VMCloneRequest
from typing import Dict, List, Any, Optional, BinaryIO
from urllib.parse import quote
from .agent_service import AgentService
from .vm_create_payload import (
    PayloadError, build_create_payload, redact, parse_size_gb, resolve_cloud_image,
    cloud_image_volid, cloud_image_file, cloud_image_storage, cloud_image_env_var,
    snippet_settings, CLOUD_IMAGES, ISO_ONLY_IMAGES, normalize_bus, resolve_iso_volid,
)
from .os_catalog import describe_iso, match_file, pick_cloud_file, pick_best_iso, installers_info
from .autoinstall_pure import UnattendedError, validate_input, plan_unattended, new_token
from . import seed_iso
from .autoinstall_service import (
    AutoinstallProxmox, autoinstall_base_url, cleanup_after_delete, drop_http_seeds, is_seed_volid,
    register_http_seed, seed_file_name, seed_storage, start_install_driver,
)
import hashlib
import threading
from Modules.logger import init_logger
from fastapi import HTTPException
import requests
import urllib3
import asyncio
import httpx
import time
import os
import re

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
PROXMOX_BASE_URL = "https://pve.home.lab:8006/api2/json"

# ISO listings per (node, caller), so the Create VM form stays quick with hundreds of ISOs on many storages.
_ISO_CACHE_TTL_S = 15.0
_iso_cache: Dict[tuple, tuple] = {}
_iso_cache_lock = threading.Lock()


def _forget_isos(node: str) -> None:
    with _iso_cache_lock:
        for k in [k for k in _iso_cache if k[0] == node]:
            _iso_cache.pop(k, None)

class VMService:
    def __init__(self, log_file: str):
        self.log_file = log_file
        self.logger = init_logger(log_file, __name__)
        self.agent_service = AgentService(self.log_file)
        self.session = requests.Session()
        self.session.verify = False

    def set_auth_headers(self, csrf_token: str, ticket: str) -> Dict[str, str]:
        self.logger.info("Setting authentication headers")
        self.session.cookies.set("PVEAuthCookie", ticket)
        return {"CSRFPreventionToken": csrf_token}

    def get_vm_config(self, node: str, vmid: int, ticket: str) -> Dict[str, Any]:
        self.logger.info(f"Fetching VM config for VM {vmid} on node {node}")
        self.session.cookies.set("PVEAuthCookie", ticket)
        response = self.session.get(f"{PROXMOX_BASE_URL}/nodes/{node}/qemu/{vmid}/config")
        self.logger.info(f"VM config response status code: {response.status_code}")

        if response.status_code != 200:
            self.logger.error(f"Failed to fetch VM config: {response.text}")
            raise HTTPException(status_code=response.status_code, detail="Failed to fetch VM config")
        
        return response.json().get("data", {})

    def get_vm_status(self, node: str, vmid: int, csrf_token: str, ticket: str) -> str:
        return self.get_vm_status_current(node, vmid, csrf_token, ticket).get("status", "")

    def get_vm_status_current(self, node: str, vmid: int, csrf_token: str, ticket: str) -> Dict[str, Any]:
        """Proxmox `status/current` data. A paused VM has status "running", qmpstatus "paused"."""
        self.logger.info(f"Getting status for VM {vmid} on node {node}")
        headers = self.set_auth_headers(csrf_token, ticket)
        self.session.cookies.set("PVEAuthCookie", ticket)

        response = self.session.get(
            f"{PROXMOX_BASE_URL}/nodes/{node}/qemu/{vmid}/status/current",
            headers=headers
        )
        self.logger.info(f"VM status response status code: {response.status_code}")

        if response.status_code != 200:
            self.logger.error(f"Failed to get VM status: {response.text}")
            raise HTTPException(status_code=response.status_code, detail="Failed to get VM status")
        
        return response.json().get("data", {})

    async def get_vms(self, node: str, csrf_token: str, ticket: str) -> List[Dict[str, Any]]:
        self.logger.info(f"Fetching VMs on node {node}")
        base_url = f"{PROXMOX_BASE_URL}/nodes/{node}/qemu"
        headers = {"CSRFPreventionToken": csrf_token}
        cookies = {"PVEAuthCookie": ticket}

        async with httpx.AsyncClient(verify=False, timeout=10.0) as client:
            try:
                r = await client.get(base_url, headers=headers, cookies=cookies)
                if r.status_code == 401:
                    self.logger.warning("Proxmox ticket expired or invalid (401)")
                    raise HTTPException(status_code=401, detail="Proxmox ticket expired")
                r.raise_for_status()
                vms = r.json().get("data", [])
            except HTTPException:
                raise
            except Exception as e:
                self.logger.error(f"Failed to fetch base VM list: {str(e)}")
                return []

            async def fetch_vm_data(vm):
                vmid = vm["vmid"]
                config_url = f"{base_url}/{vmid}/config"
                status_url = f"{base_url}/{vmid}/status/current"

                try:
                    config_res, status_res = await asyncio.gather(
                        client.get(config_url, headers=headers, cookies=cookies),
                        client.get(status_url, headers=headers, cookies=cookies)
                    )

                    config = config_res.json().get("data", {})
                    status_data = status_res.json().get("data", {})
                    status = status_data.get("status", "stopped")
                    lock = status_data.get("lock") or config.get("lock")

                    disks = []
                    for k, v in config.items():
                        if any(k.startswith(p) for p in ("ide", "sata", "scsi", "virtio")) and "cdrom" not in v:
                            match = re.search(r"size=(\d+[KMGT]?)", v)
                            if match:
                                disks.append(match.group(1))

                    vm.update({
                        "cpus": int(config.get("cores", 0)),
                        "ram": int(config.get("memory", 0)),
                        "name": config.get("name", f"VM {vmid}"),
                        "status": status,
                        # A paused (suspended) VM still has status "running"; the pause
                        # shows only here ("running" | "paused" | "prelaunch" | ...).
                        "qmpstatus": status_data.get("qmpstatus"),
                        "lock": lock,
                        "os": "Windows" if "win" in config.get("ostype", "").lower() else "Linux",
                        "num_hdd": len(disks),
                        "hdd_sizes": ", ".join(disks) if disks else "N/A",
                        "ip_address": "N/A",
                        "hdd_free": "N/A",
                        "node": node,
                    })

                    if status == "running":
                        ip_task = self.agent_service.get_ip_addresses(client, node, vmid, csrf_token, ticket)
                        fs_task = self.agent_service.get_fsinfo(client, node, vmid, csrf_token, ticket)
                        ip_address, hdd_free = await asyncio.gather(ip_task, fs_task)
                        vm["ip_address"] = ip_address
                        vm["hdd_free"] = hdd_free

                except Exception as e:
                    self.logger.warning(f"Error enriching VM {vmid}: {str(e)}")

                return vm

            enriched_vms = await asyncio.gather(*(fetch_vm_data(vm) for vm in vms))
            return enriched_vms

    def vm_action(self, node: str, vmid: int, action: str, csrf_token: str, ticket: str) -> Any:
        self.logger.info(f"Performing action '{action}' on VM {vmid} on node {node}")

        if action == "hibernate":
            action = "suspend"

        valid_actions = ["start", "stop", "shutdown", "reboot", "reset", "suspend", "resume"]

        if action not in valid_actions:
            self.logger.error(f"Invalid action: {action}")
            raise HTTPException(status_code=400, detail="Invalid action")

        headers = self.set_auth_headers(csrf_token, ticket)
        response = self.session.post(
            f"{PROXMOX_BASE_URL}/nodes/{node}/qemu/{vmid}/status/{action}",
            headers=headers,
            data={}
        )
        self.logger.info(f"VM action response status code: {response.status_code}")

        if response.status_code != 200:
            self.logger.error(f"Failed to perform action '{action}' on VM {vmid}: {response.text}")
            raise HTTPException(status_code=response.status_code, detail=response.text)

        return response.json().get("data")

    # ── Create VM ────────────────────────────────────────────────────────────

    @staticmethod
    def _proxmox_error(response: requests.Response) -> str:
        """Readable error text from a failed Proxmox response."""
        try:
            body = response.json()
            errors = body.get("errors")
            if isinstance(errors, dict) and errors:
                return "; ".join(f"{k}: {str(v).strip()}" for k, v in errors.items())
            return body.get("message") or response.reason or response.text
        except ValueError:
            return response.text or response.reason

    def _wait_task(self, node: str, upid: str, headers: Dict[str, str], timeout: float = 900) -> None:
        """Block until a Proxmox task stops; raise HTTPException if it fails or takes too long."""
        deadline = time.monotonic() + timeout
        url = f"{PROXMOX_BASE_URL}/nodes/{node}/tasks/{quote(upid, safe='')}/status"
        while time.monotonic() < deadline:
            resp = self.session.get(url, headers=headers)
            if resp.ok:
                status = resp.json().get("data", {})
                if status.get("status") == "stopped":
                    if status.get("exitstatus") != "OK":
                        raise HTTPException(status_code=502, detail=f"Proxmox task failed: {status.get('exitstatus')}")
                    return
            time.sleep(2)
        raise HTTPException(status_code=504, detail=f"Proxmox task did not finish within {int(timeout)} s: {upid}")

    def _storage_volids(self, node: str, storage: str, content: str, headers: Dict[str, str]) -> List[Dict[str, Any]]:
        resp = self.session.get(
            f"{PROXMOX_BASE_URL}/nodes/{node}/storage/{storage}/content",
            params={"content": content}, headers=headers,
        )
        if not resp.ok:
            raise HTTPException(status_code=resp.status_code, detail=f"Cannot list {content} on storage '{storage}': {self._proxmox_error(resp)}")
        return resp.json().get("data", []) or []

    def _write_snippet(self, folder: str, vmid: int, user_data: str) -> str:
        """Write the custom Cloud-Init script into the shared snippets folder; return the file name."""
        file_name = f"lpve-{vmid}-vendor.yaml"
        path = os.path.join(folder, file_name)
        try:
            with open(path, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(user_data.replace("\r\n", "\n"))
        except OSError as e:
            raise HTTPException(status_code=500, detail=f"Cannot write the Cloud-Init script to SNIPPETS_PATH: {e}")
        return file_name

    def check_create(self, node: str, vm_create: VMCreateRequest, csrf_token: str, ticket: str) -> Dict[str, Any]:
        """
        Every check `create_vm` makes before it touches Proxmox, without creating anything: the node exists, the
        payload is valid (name, disks, slots), the cloud image is staged, the unattended answers are complete.
        Raises HTTPException(400/503) with the reason. The Create VM form calls it (POST /vm/{node}/check) before
        it closes, so a refusal shows in the form instead of after the form was cleared.
        """
        self.session.cookies.set("PVEAuthCookie", ticket)
        headers = {"CSRFPreventionToken": csrf_token}

        resp = self.session.get(f"{PROXMOX_BASE_URL}/nodes", headers=headers)
        if resp.ok:
            names = {n.get("node") for n in resp.json().get("data", []) or []}
            if names and node not in names:
                raise HTTPException(status_code=400, detail=(
                    f"Node '{node}' is not part of this Proxmox cluster (nodes: {', '.join(sorted(names))})."))
        else:
            self.logger.warning(f"Cannot list nodes to check '{node}': {self._proxmox_error(resp)}")

        try:
            build_create_payload(vm_create, 0)  # validate before touching Proxmox
        except PayloadError as e:
            raise HTTPException(status_code=400, detail=str(e))

        is_cloud = (vm_create.create_mode or "qcow2").strip().lower() == "qcow2"
        cloud_volid = None
        if is_cloud:
            image = resolve_cloud_image(vm_create.source)
            storage = cloud_image_storage()
            present = {c.get("volid") for c in self._storage_volids(node, storage, "import", headers)}
            volid = self._cloud_volid(image.id, present, storage)
            cloud_volid = volid
            if volid not in present:
                raise HTTPException(
                    status_code=400,
                    detail=(f"Cloud image {volid} is not on node {node}. Copy {cloud_image_file(image.id)} into "
                            f"the import folder of storage '{storage}' (for 'local': /var/lib/vz/import/), "
                            f"or set {cloud_image_env_var(image.id)} in backend/.env."),
                )

        ua = self._prepare_unattended(node, vm_create, is_cloud, csrf_token, ticket)
        if ua:
            # The seed CD (ide3) and virtio-win (sata5) take slots: check the disks still fit around them.
            try:
                seeded = bool(self._plan(ua, new_token()).seed_files)
                build_create_payload(vm_create, 0, seed_volid="local:iso/lpve-seed-check.iso" if seeded else None,
                                     virtio_volid=ua["virtio_volid"], ostype=ua["os"].ostype, force_start=True)
            except (PayloadError, UnattendedError) as e:
                raise HTTPException(status_code=400, detail=str(e))
        return {"is_cloud": is_cloud, "cloud_volid": cloud_volid, "ua": ua}

    def create_vm(self, node: str, vm_create: VMCreateRequest, csrf_token: str, ticket: str) -> Any:
        """
        Create a VM and return a Proxmox task UPID for the frontend to poll.

        ISO mode returns the create task at once. Cloud-image mode waits for the import, grows the disk
        to `disk_size`, optionally starts the VM, and returns the last task (already finished).
        Runs blocking HTTP calls, so call it from a worker thread.
        """
        self.logger.info(f"Creating VM on node {node}: {vm_create!r}")
        headers = {"CSRFPreventionToken": csrf_token}
        prep = self.check_create(node, vm_create, csrf_token, ticket)
        is_cloud, cloud_volid, ua = prep["is_cloud"], prep["cloud_volid"], prep["ua"]

        snippet_dir, snippet_storage = snippet_settings()
        user_data = (vm_create.user_data or "").strip()
        if user_data and not is_cloud:
            self.logger.info("user_data ignored: Cloud-Init only applies in cloud-image mode")
            user_data = ""
        if user_data and not snippet_dir:
            self.logger.warning("user_data ignored: SNIPPETS_PATH is not set, so custom Cloud-Init scripts are disabled")
            user_data = ""

        # nextid can race when several instances are created at once; retry on "already exists".
        response = None
        plan = None
        for attempt in range(3):
            resp_id = self.session.get(f"{PROXMOX_BASE_URL}/cluster/nextid", headers=headers)
            if not resp_id.ok:
                raise HTTPException(status_code=resp_id.status_code, detail=f"Cannot get a free VMID: {self._proxmox_error(resp_id)}")
            vmid = int(resp_id.json().get("data"))

            snippet_file = self._write_snippet(snippet_dir, vmid, user_data) if user_data else None
            snippet_volid = f"{snippet_storage}:snippets/{snippet_file}" if snippet_file else None
            if snippet_volid:
                # The folder only works if the node sees it as <storage>:snippets/; check before relying on it.
                visible = {c.get("volid") for c in self._storage_volids(node, snippet_storage, "snippets", headers)}
                if snippet_volid not in visible:
                    try:
                        os.remove(os.path.join(snippet_dir, snippet_file))
                    except OSError:
                        pass
                    raise HTTPException(
                        status_code=400,
                        detail=(f"The Cloud-Init script was written to SNIPPETS_PATH ({snippet_dir}), but node {node} "
                                f"does not see it as {snippet_volid}. SNIPPETS_PATH must be the same folder as the "
                                f"snippets folder of storage '{snippet_storage}' on the node."),
                    )
            seed_volid = None
            ua_plan = None
            if ua:
                ua_plan, seed_volid = self._stage_unattended(node, vmid, ua, csrf_token, ticket)
            try:
                plan = build_create_payload(
                    vm_create, vmid, snippet_volid, cloud_volid=cloud_volid,
                    seed_volid=seed_volid, virtio_volid=ua["virtio_volid"] if ua else None,
                    ostype=ua["os"].ostype if ua else None, force_start=bool(ua),
                    description=self._unattended_note(ua, ua_plan, seed_volid) if ua else None,
                )
            except PayloadError as e:
                self._unstage_unattended(node, vmid, seed_volid, csrf_token, ticket)
                raise HTTPException(status_code=400, detail=str(e))
            self.logger.info(f"Proxmox create payload: {redact(plan.data)}")

            response = self.session.post(f"{PROXMOX_BASE_URL}/nodes/{node}/qemu", data=plan.data, headers=headers)
            self.logger.info(f"VM creation response status code: {response.status_code}")
            if response.ok:
                break
            if ua:
                self._unstage_unattended(node, vmid, seed_volid, csrf_token, ticket)
            if snippet_file:
                try:
                    os.remove(os.path.join(snippet_dir, snippet_file))
                except OSError:
                    pass
            err = self._proxmox_error(response)
            if "already exists" in err and attempt < 2:
                self.logger.warning(f"VMID {vmid} was taken meanwhile, retrying")
                continue
            self.logger.error(f"VM creation failed: {err}")
            raise HTTPException(status_code=response.status_code, detail=err)

        upid = response.json().get("data")
        if plan.mode == "iso":
            if ua and ua_plan is not None:
                start_install_driver(node, plan.data["vmid"], upid, ua_plan.boot_keys, ua_plan.boot_wait_s,
                                     ticket, csrf_token, self.logger.info)
            return upid

        # Cloud image: wait for the import, grow the disk, then start if asked.
        self._wait_task(node, upid, headers)
        config = self.get_vm_config(node, plan.data["vmid"], ticket)
        current_gb = parse_size_gb(config.get(plan.boot_disk, ""))
        if current_gb is None or current_gb < plan.disk_size_gb:
            resp = self.session.put(
                f"{PROXMOX_BASE_URL}/nodes/{node}/qemu/{plan.data['vmid']}/resize",
                data={"disk": plan.boot_disk, "size": f"{plan.disk_size_gb}G"}, headers=headers,
            )
            if not resp.ok:
                raise HTTPException(status_code=resp.status_code, detail=f"VM {plan.data['vmid']} created, but resizing {plan.boot_disk} failed: {self._proxmox_error(resp)}")
            resize_upid = resp.json().get("data")
            if resize_upid:
                self._wait_task(node, resize_upid, headers, timeout=300)
                upid = resize_upid
        else:
            self.logger.info(f"Image disk is already {current_gb:.1f} GB (>= {plan.disk_size_gb} GB); not resizing")

        if plan.start_after:
            resp = self.session.post(f"{PROXMOX_BASE_URL}/nodes/{node}/qemu/{plan.data['vmid']}/status/start", data={}, headers=headers)
            if not resp.ok:
                raise HTTPException(status_code=resp.status_code, detail=f"VM {plan.data['vmid']} created, but starting it failed: {self._proxmox_error(resp)}")
            upid = resp.json().get("data") or upid
        return upid

    # ── Unattended install (ISO mode) ────────────────────────────────────────

    @staticmethod
    def _cloud_volid(image_id: str, present: set, storage: str) -> str:
        """The staged file for a cloud image: the .env override if set, else the best catalog match in
        <storage>:import/ (debian-12-genericcloud-amd64.qcow2, noble-server-cloudimg-amd64.img, ...), else the
        default '<id>.qcow2' name (reported as missing)."""
        if os.getenv(cloud_image_env_var(image_id), "").strip():
            return cloud_image_volid(image_id)
        prefix = f"{storage}:import/"
        names = [v[len(prefix):] for v in present if isinstance(v, str) and v.startswith(prefix)]
        picked = pick_cloud_file(image_id, names)
        return f"{prefix}{picked}" if picked else cloud_image_volid(image_id)

    def _prepare_unattended(self, node: str, vm_create: VMCreateRequest, is_cloud: bool,
                            csrf_token: str, ticket: str) -> Optional[Dict[str, Any]]:
        """Validate the unattended options before anything touches Proxmox; None when not requested."""
        opts = vm_create.unattended
        if is_cloud or opts is None or not opts.enabled:
            return None
        try:
            iso = resolve_iso_volid(vm_create.source)
            bus = normalize_bus(vm_create.disk_controller)
        except PayloadError as e:
            raise HTTPException(status_code=400, detail=str(e))
        os_match = match_file(iso.split("/", 1)[-1], "iso")
        if not os_match or not os_match.unattended:
            note = (os_match.note if os_match else None) or "Local-PVE doesn't recognise this ISO."
            raise HTTPException(status_code=400, detail=f"No unattended install for {iso.split('/', 1)[-1]}: {note}")
        try:
            inp = validate_input(opts, vm_create.name, os_match)
        except UnattendedError as e:
            raise HTTPException(status_code=400, detail=str(e))
        delivery = (installers_info().get(os_match.installer) or {}).get("delivery")
        if delivery == "seed_iso" and not seed_iso.available():
            raise HTTPException(status_code=503, detail="The server can't build the seed CD: the Python package "
                                "'pycdlib' is missing (pip install -r backend/requirements.txt, then restart the backend).")
        virtio_volid = None
        if os_match.installer == "windows":
            drivers = [i for i in self.list_isos(node, csrf_token, ticket) if (i.get("os") or {}).get("role") == "drivers"]
            best = pick_best_iso(drivers)
            virtio_volid = best["volid"] if best else None
        base_url = autoinstall_base_url() if delivery == "http" else None
        ua = {"os": os_match, "input": inp, "bus": bus, "virtio_volid": virtio_volid, "base_url": base_url,
              "uefi": bool(vm_create.uefi), "nics": [n.model for n in (vm_create.nics or [])] or ["virtio"]}
        try:
            self._plan(ua, new_token())   # dry run: template, URL and key errors surface as 400 now
        except UnattendedError as e:
            raise HTTPException(status_code=400, detail=str(e))
        self.logger.info(f"Unattended install requested: {os_match.name} via {os_match.installer}, {inp!r}")
        return ua

    @staticmethod
    def _plan(ua: Dict[str, Any], token: str):
        return plan_unattended(ua["input"], ua["os"], uefi=ua["uefi"], disk_bus=ua["bus"],
                               http_base_url=ua["base_url"], token=token,
                               has_virtio=bool(ua["virtio_volid"]), nic_models=ua["nics"])

    def _stage_unattended(self, node: str, vmid: int, ua: Dict[str, Any], csrf_token: str, ticket: str):
        """Render this VM's answer file and put it where the installer will look: upload the seed CD and/or
        register the HTTP answer file. Returns (plan, seed volid or None)."""
        token = new_token()
        try:
            ua_plan = self._plan(ua, token)
        except UnattendedError as e:
            raise HTTPException(status_code=400, detail=str(e))
        self.logger.info(f"Unattended plan for VM {vmid}: {ua_plan.summary()}")
        seed_volid = None
        if ua_plan.seed_files:
            try:
                data = seed_iso.build_seed_iso(ua_plan.seed_files, ua_plan.seed_label or "LPVESEED")
                px = AutoinstallProxmox(ticket, csrf_token, self.logger.warning)
                seed_volid = px.upload_seed(node, seed_storage(), seed_file_name(vmid, token), data)
            except (seed_iso.SeedIsoError, RuntimeError, httpx.HTTPError) as e:
                raise HTTPException(status_code=502, detail=f"Could not prepare the unattended install: {e}")
            _forget_isos(node)
        if ua_plan.http_files:
            register_http_seed(token, ua_plan.http_files, node, vmid)
        return ua_plan, seed_volid

    def _unstage_unattended(self, node: str, vmid: int, seed_volid: Optional[str], csrf_token: str, ticket: str) -> None:
        drop_http_seeds(node, vmid)
        if seed_volid:
            AutoinstallProxmox(ticket, csrf_token, self.logger.warning).delete_volume(node, seed_volid)
            _forget_isos(node)

    @staticmethod
    def _unattended_note(ua: Dict[str, Any], ua_plan, seed_volid: Optional[str]) -> str:
        label = (installers_info().get(ua["os"].installer) or {}).get("label", ua["os"].installer)
        where = f"seed CD {seed_volid} (ide3; removed when the VM is deleted)" if seed_volid else "answer file served over HTTP by Local-PVE"
        return (f"Unattended install by Local-PVE: {ua['os'].name} ({label}), host {ua_plan.hostname}, "
                f"user {ua['input'].username}; {where}.")

    def list_isos(self, node: str, csrf_token: str, ticket: str) -> List[Dict[str, Any]]:
        """
        ISO images on every enabled storage of the node that holds ISO content, each with `os`: what the OS
        catalog makes of the file name (backend/helpers/autoinstall/catalog.json), including whether Local-PVE can
        install it unattended. Cached for a few seconds per node and caller.
        """
        key = (node, hashlib.sha256((ticket or "").encode()).hexdigest()[:16])
        now = time.monotonic()
        with _iso_cache_lock:
            hit = _iso_cache.get(key)
            if hit and now - hit[0] < _ISO_CACHE_TTL_S:
                return hit[1]
        isos = self._list_isos_uncached(node, csrf_token, ticket)
        with _iso_cache_lock:
            if len(_iso_cache) > 256:
                _iso_cache.clear()
            _iso_cache[key] = (now, isos)
        return isos

    def _list_isos_uncached(self, node: str, csrf_token: str, ticket: str) -> List[Dict[str, Any]]:
        headers = self.set_auth_headers(csrf_token, ticket)
        resp = self.session.get(f"{PROXMOX_BASE_URL}/nodes/{node}/storage", params={"content": "iso", "enabled": 1}, headers=headers)
        if not resp.ok:
            raise HTTPException(status_code=resp.status_code, detail=self._proxmox_error(resp))
        isos: List[Dict[str, Any]] = []
        for st in resp.json().get("data", []) or []:
            for item in self._storage_volids(node, st["storage"], "iso", headers):
                volid = item.get("volid", "")
                name = volid.split("/", 1)[-1]
                if is_seed_volid(volid):
                    continue   # Local-PVE's own seed CDs are not install media
                isos.append({
                    "volid": volid,
                    "name": name,
                    "storage": st["storage"],
                    "size": item.get("size"),
                    "os": describe_iso(name),
                })
        return sorted(isos, key=lambda i: (i["name"].lower(), i["storage"]))

    def list_cloud_images(self, node: str, csrf_token: str, ticket: str) -> Dict[str, Any]:
        """The cloud images the form offers, whether each is staged on the node, and whether scripts work."""
        headers = self.set_auth_headers(csrf_token, ticket)
        storage = cloud_image_storage()
        try:
            present = {c.get("volid") for c in self._storage_volids(node, storage, "import", headers)}
        except HTTPException as e:
            self.logger.warning(f"Cannot list cloud images on {storage}: {e.detail}")
            present = set()
        images = []
        for image in CLOUD_IMAGES.values():
            try:
                volid = self._cloud_volid(image.id, present, storage)
            except PayloadError as e:
                images.append({"id": image.id, "available": False, "error": str(e)})
                continue
            images.append({
                "id": image.id,
                "file": volid.split("/", 1)[-1],
                "volid": volid,
                "available": volid in present,
                "default_user": image.default_user,
            })
        enabled, note = self._check_snippets(node, headers)
        return {
            "storage": storage,
            "images": images,
            "iso_only": list(ISO_ONLY_IMAGES),
            "user_data_enabled": enabled,
            "user_data_note": note,
        }

    def _check_snippets(self, node: str, headers: Dict[str, str]) -> "tuple[bool, Optional[str]]":
        """
        Can custom scripts be delivered? Writes a probe file into SNIPPETS_PATH, asks the node whether it
        sees it as <storage>:snippets/<file>, and removes it again.
        """
        snippet_dir, storage = snippet_settings()
        if not snippet_dir:
            return False, "Custom scripts are not configured on the server (SNIPPETS_PATH is not set)."
        probe = f"lpve-probe-{os.getpid()}-{int(time.time() * 1000)}.yaml"
        path = os.path.join(snippet_dir, probe)
        try:
            with open(path, "w", encoding="utf-8", newline="\n") as fh:
                fh.write("#cloud-config\n")
        except OSError as e:
            return False, f"The server cannot write to SNIPPETS_PATH ({snippet_dir}): {e.strerror or e}."
        try:
            try:
                visible = {c.get("volid") for c in self._storage_volids(node, storage, "snippets", headers)}
            except HTTPException as e:
                return False, f"Cannot list snippets on storage '{storage}': {e.detail}"
            if f"{storage}:snippets/{probe}" not in visible:
                return False, (f"SNIPPETS_PATH ({snippet_dir}) is not the snippets folder of storage "
                               f"'{storage}' on node {node}, so scripts cannot be delivered.")
            return True, None
        finally:
            try:
                os.remove(path)
            except OSError:
                pass

    def update_vm_config(self, node: str, vmid: int, updates: VMUpdateRequest, csrf_token: str, ticket: str) -> str:
        self.logger.info(f"Updating VM {vmid} on node {node} with updates: {updates}")
        headers = self.set_auth_headers(csrf_token, ticket)

        if (updates.cpus is not None or updates.ram is not None) and \
           self.get_vm_status(node, vmid, csrf_token, ticket) == "running":
            self.logger.error("Cannot update CPU or RAM while VM is running")
            raise HTTPException(status_code=400, detail="Cannot update CPU or RAM while VM is running")

        data: Dict[str, Any] = {}
        if updates.name is not None:
            data["name"] = updates.name
        if updates.cpus is not None:
            data["cores"] = updates.cpus
        if updates.ram is not None:
            data["memory"] = updates.ram

        if not data:
            raise HTTPException(status_code=400, detail="No valid updates provided")

        response = self.session.post(
            f"{PROXMOX_BASE_URL}/nodes/{node}/qemu/{vmid}/config",
            data=data,
            headers=headers
        )
        self.logger.info(f"VM update response status code: {response.status_code}")

        if response.status_code != 200:
            err = response.text
            try:
                err = response.json().get("errors", {}).get("data", err)
            except ValueError:
                pass
            raise HTTPException(status_code=response.status_code, detail=err)
        
        return response.json().get("data")

    def clone_vm(self, node: str, vmid: int, clone_req: VMCloneRequest, csrf_token: str, ticket: str) -> Optional[str]:
        self.logger.info(f"Cloning VM {vmid} on node {node} with request: {clone_req}")
        self.session.cookies.set("PVEAuthCookie", ticket)

        resp_id = self.session.get(f"{PROXMOX_BASE_URL}/cluster/nextid")
        resp_id.raise_for_status()
        new_id = resp_id.json().get("data")

        payload: Dict[str, Any] = {
            "newid": new_id,
            "name": clone_req.name,
            "full": int(clone_req.full),
            "target": clone_req.target
        }
        if clone_req.storage:
            payload["storage"] = clone_req.storage

        response = self.session.post(
            f"{PROXMOX_BASE_URL}/nodes/{node}/qemu/{vmid}/clone",
            data=payload,
            headers={"CSRFPreventionToken": csrf_token}
        )
        if not response.ok:
            err = response.text
            try:
                body = response.json()
                err = body.get("errors", {}).get("name") or body.get("message") or err
            except ValueError:
                pass
            self.logger.error(f"Failed to clone VM {vmid}: {err}")
            raise HTTPException(status_code=response.status_code, detail=err)
        return response.json().get("data")

    def delete_vm(self, node: str, vmid: int, csrf_token: str, ticket: str) -> str:
        self.logger.info(f"Deleting VM {vmid} on node {node}")
        headers = self.set_auth_headers(csrf_token, ticket)
        # Seed CDs of an unattended install (ide3 = lpve-seed-*.iso) go with the VM; read them before it's gone.
        seeds: List[str] = []
        try:
            cfg = self.session.get(f"{PROXMOX_BASE_URL}/nodes/{node}/qemu/{vmid}/config", headers=headers)
            if cfg.ok:
                for v in (cfg.json().get("data") or {}).values():
                    vol = v.split(",", 1)[0] if isinstance(v, str) else ""
                    if is_seed_volid(vol) and vol not in seeds:
                        seeds.append(vol)
        except (requests.RequestException, ValueError) as e:
            self.logger.warning(f"Could not read VM {vmid}'s config before deleting it: {e}")

        response = self.session.delete(
            f"{PROXMOX_BASE_URL}/nodes/{node}/qemu/{vmid}",
            params={"purge": 1, "destroy-unreferenced-disks": 1},
            headers=headers
        )
        if response.status_code != 200:
            raise HTTPException(status_code=response.status_code, detail=response.text)

        upid = response.json().get("data")
        cleanup_after_delete(node, vmid, seeds, upid if isinstance(upid, str) else None,
                             ticket, csrf_token, self.logger.info)
        if seeds:
            _forget_isos(node)
        return upid

    def upload_iso(self, node: str, filename: str, file_obj: BinaryIO, csrf_token: str, ticket: str) -> Any:
        """
        Upload an ISO to Proxmox `local` storage, streaming from `file_obj` (the spooled upload) instead of
        holding the whole image in memory. Returns the Proxmox task UPID that moves the file into place.
        Blocking: call it from a worker thread.
        """
        self.logger.info(f"Uploading ISO '{filename}' to node {node}")
        file_obj.seek(0)
        timeout = httpx.Timeout(connect=10.0, read=None, write=None, pool=10.0)
        with httpx.Client(verify=False, timeout=timeout) as client:
            response = client.post(
                f"{PROXMOX_BASE_URL}/nodes/{node}/storage/local/upload",
                headers={"CSRFPreventionToken": csrf_token},
                cookies={"PVEAuthCookie": ticket},
                data={"content": "iso"},
                files={"filename": (filename, file_obj, "application/octet-stream")},
            )
        self.logger.info(f"ISO upload response: {response.status_code}")
        _forget_isos(node)
        if response.status_code != 200:
            err = response.text
            try:
                body = response.json()
                errors = body.get("errors")
                err = "; ".join(f"{k}: {v}" for k, v in errors.items()) if isinstance(errors, dict) and errors else (body.get("message") or err)
            except ValueError:
                pass
            self.logger.error(f"ISO upload failed: {err}")
            raise HTTPException(status_code=response.status_code, detail=err)
        return response.json().get("data", filename)

    def modify_vm_network(self, node: str, vmid: int, net: Optional[dict], delete: Optional[str], csrf_token: str, ticket: str) -> str:
        self.logger.info(f"Modifying network for VM {vmid} on node {node} with net={net}, delete={delete}")
        headers = self.set_auth_headers(csrf_token, ticket)

        params = {}
        if delete:
            params["delete"] = delete
        if net:
            params.update(net)

        response = self.session.put(
            f"{PROXMOX_BASE_URL}/nodes/{node}/qemu/{vmid}/config",
            data=params,
            headers=headers
        )

        if response.status_code != 200:
            raise HTTPException(status_code=response.status_code, detail=response.text)
        return response.json().get("data")
    