"""
Pure helpers that turn a VMCreateRequest into the form data for Proxmox `POST /nodes/{node}/qemu`.

Nothing here talks to Proxmox or the filesystem, so it can be checked offline
(see .claude/scripts/check_create_payload.py). Invalid input raises PayloadError, which the
service turns into HTTP 400.
"""
from dataclasses import dataclass
from typing import Any, Dict, Optional, Tuple
from urllib.parse import quote
import os
import re

from Modules.models import VMCreateRequest
from .os_catalog import match_file


class PayloadError(ValueError):
    """The request cannot be turned into a valid Proxmox payload (maps to HTTP 400)."""


# ── Disk buses ───────────────────────────────────────────────────────────────

# Accepts both the form's display labels and plain Proxmox bus names.
_BUS_ALIASES = {
    "virtio scsi": "scsi", "virtio-scsi": "scsi", "scsi": "scsi",
    "virtio block": "virtio", "virtio-blk": "virtio", "virtio": "virtio",
    "sata": "sata",
    "ide": "ide",
}
# Highest device index per bus (Proxmox limits).
_BUS_MAX_INDEX = {"scsi": 30, "virtio": 15, "sata": 5, "ide": 3}
# ide2 holds the CD-ROM (ISO mode) or the Cloud-Init drive (cloud-image mode).
_RESERVED_SLOTS = {"ide2"}

DEFAULT_STORAGE = "local-lvm"


def normalize_bus(label: str) -> str:
    """'VirtIO SCSI' -> 'scsi', 'VirtIO Block' -> 'virtio', 'SATA' -> 'sata', ... Unknown -> PayloadError."""
    key = (label or "").strip().lower() or "scsi"
    if key not in _BUS_ALIASES:
        raise PayloadError(f"Unknown disk controller '{label}'. Use one of: VirtIO SCSI, VirtIO Block, SATA, IDE.")
    return _BUS_ALIASES[key]


class _SlotAllocator:
    """Hands out scsi0, scsi1, ... per bus, skipping reserved slots."""

    def __init__(self, reserved: Optional[set] = None) -> None:
        self._next: Dict[str, int] = {}
        self._reserved = set(_RESERVED_SLOTS) | set(reserved or ())

    def take(self, bus: str) -> str:
        idx = self._next.get(bus, 0)
        while f"{bus}{idx}" in self._reserved:
            idx += 1
        if idx > _BUS_MAX_INDEX[bus]:
            raise PayloadError(f"Too many disks on the {bus.upper()} controller (max {_BUS_MAX_INDEX[bus] + 1}).")
        self._next[bus] = idx + 1
        return f"{bus}{idx}"


# Proxmox property values are comma-separated key=value lists, so ids must not contain , ; = or spaces.
_SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")


def _safe_id(value: str, what: str) -> str:
    value = (value or "").strip()
    if not _SAFE_ID.match(value):
        raise PayloadError(f"Invalid {what}: '{value}'.")
    return value


def _disk_opts(bus: str) -> str:
    # iothread works with virtio-scsi-single and virtio-blk (same as reference VM 103).
    return ",iothread=1" if bus in ("scsi", "virtio") else ""


# ── Cloud images ─────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class CloudImage:
    id: str
    default_user: str
    ostype: str = "l26"


CLOUD_IMAGES: Dict[str, CloudImage] = {
    "ubuntu-22.04": CloudImage("ubuntu-22.04", "ubuntu"),
    "ubuntu-24.04": CloudImage("ubuntu-24.04", "ubuntu"),
    "debian-12": CloudImage("debian-12", "debian"),
    "rocky-9": CloudImage("rocky-9", "rocky"),
}
# OS ids that exist in the form but have no public cloud image.
ISO_ONLY_IMAGES = {"win-2022": "Windows Server 2022"}

_IMPORT_EXTENSIONS = (".qcow2", ".img", ".raw", ".vmdk")


def cloud_image_storage() -> str:
    return _safe_id(os.getenv("CLOUD_IMAGE_STORAGE", "local"), "CLOUD_IMAGE_STORAGE")


def cloud_image_env_var(image_id: str) -> str:
    """'ubuntu-24.04' -> 'CLOUD_IMAGE_UBUNTU_24_04'."""
    return "CLOUD_IMAGE_" + re.sub(r"[^A-Z0-9]", "_", image_id.upper())


def cloud_image_file(image_id: str) -> str:
    """File name expected in <storage>:import/. Defaults to '<id>.qcow2'; overridable per image in .env."""
    name = os.getenv(cloud_image_env_var(image_id), "").strip() or f"{image_id}.qcow2"
    if "/" in name or "\\" in name or not _SAFE_ID.match(name) or not name.lower().endswith(_IMPORT_EXTENSIONS):
        raise PayloadError(f"Invalid cloud image file name for {image_id}: '{name}'.")
    return name


def cloud_image_volid(image_id: str) -> str:
    return f"{cloud_image_storage()}:import/{cloud_image_file(image_id)}"


def resolve_cloud_image(source: str) -> CloudImage:
    """
    Map the request's `source` to a known cloud image. Accepts the form ids ('ubuntu-24.04') and the
    labels the Deploy App form sends ('Ubuntu Server 24.04', 'Debian 12').
    """
    key = (source or "").strip().lower()
    key = re.sub(r"\b(server|linux)\b", " ", key)
    key = re.sub(r"\s+", "-", key.strip())
    if key in ISO_ONLY_IMAGES:
        raise PayloadError(f"{ISO_ONLY_IMAGES[key]} has no cloud image. Use ISO mode instead.")
    if key not in CLOUD_IMAGES:
        raise PayloadError(
            f"No cloud image is configured for '{source}'. Supported: {', '.join(sorted(CLOUD_IMAGES))}."
        )
    return CLOUD_IMAGES[key]


# ── ISO ──────────────────────────────────────────────────────────────────────

_IMPORT_VOLID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*:import/[A-Za-z0-9][A-Za-z0-9_.-]*$")
_OSTYPES = {"other", "wxp", "w2k", "w2k3", "w2k8", "wvista", "win7", "win8", "win10", "win11", "l24", "l26", "solaris"}

_ISO_VOLID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*:iso/[^,;=\s/\\]+\.iso$", re.IGNORECASE)
_ISO_NAME = re.compile(r"^[^,;=\s/\\:]+\.iso$", re.IGNORECASE)


def resolve_iso_volid(source: str) -> str:
    """'local:iso/x.iso' is used as is; a bare 'x.iso' (or a path ending in it) becomes 'local:iso/x.iso'."""
    src = (source or "").strip()
    if ":" in src:
        if not _ISO_VOLID.match(src):
            raise PayloadError(f"Invalid ISO volume '{src}'. Expected <storage>:iso/<file>.iso.")
        return src
    name = re.split(r"[\\/]", src)[-1]
    if not _ISO_NAME.match(name):
        raise PayloadError(f"Invalid ISO file name '{src}'.")
    return f"local:iso/{name}"


def iso_ostype(volid: str) -> str:
    """Proxmox ostype from the OS catalog (backend/helpers/autoinstall/catalog.json); unknown files keep the old
    guess ('win11' covers Windows 11 / Server 2022 / 2025 in Proxmox)."""
    name = volid.split("/", 1)[-1]
    hit = match_file(name, "iso")
    if hit and hit.role == "os" and hit.family not in ("other",):
        return hit.ostype
    return "win11" if "win" in name.lower() else "l26"


# Second CD drives for an unattended install (ide2 stays the install ISO).
SEED_SLOT = "ide3"          # the generated seed CD (cidata / OEMDRV / autounattend)
VIRTIO_SLOT = "sata5"       # the virtio-win driver ISO for Windows


# ── Payload ──────────────────────────────────────────────────────────────────

_NIC_MODELS = {"virtio", "e1000", "e1000e", "rtl8139", "vmxnet3"}

# Proxmox's `dns-name` format for a VM name: labels of letters, digits and '-' (not first or last), joined by dots.
_DNS_LABEL = r"[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?"
_VM_NAME = re.compile(rf"^(?:{_DNS_LABEL}\.)*{_DNS_LABEL}$")


def check_vm_name(name: str) -> str:
    """The VM name as Proxmox accepts it; PayloadError otherwise (Proxmox would refuse it at create time)."""
    if not name or len(name) > 63 or not _VM_NAME.match(name):
        raise PayloadError(f"Invalid VM name '{name}': use letters, digits and '-' (not first or last), max 63.")
    return name


def _nic(model: str, bridge: str) -> str:
    model = (model or "virtio").strip().lower()
    if model not in _NIC_MODELS:
        raise PayloadError(f"Unknown NIC model '{model}'.")
    return f"{model},bridge={_safe_id(bridge or 'vmbr0', 'bridge')}"


@dataclass
class CreatePlan:
    """What the service must do: the create payload plus the follow-up steps (cloud-image mode)."""
    data: Dict[str, Any]
    mode: str                         # "iso" | "qcow2"
    boot_disk: str                    # e.g. "scsi0"
    disk_size_gb: int
    image: Optional[CloudImage] = None
    start_after: bool = False         # cloud mode: start after the disk is resized


def build_create_payload(req: VMCreateRequest, vmid: int, snippet_volid: Optional[str] = None, *,
                         seed_volid: Optional[str] = None, virtio_volid: Optional[str] = None,
                         ostype: Optional[str] = None, cloud_volid: Optional[str] = None,
                         force_start: bool = False, description: Optional[str] = None) -> CreatePlan:
    """
    Build the Proxmox create payload. `snippet_volid` (e.g. 'vms:snippets/lpve-123-vendor.yaml') is
    passed only when the custom Cloud-Init script was written to the shared snippets folder.

    Unattended ISO installs add `seed_volid` (the generated seed CD, on ide3), optionally `virtio_volid`
    (virtio-win for Windows, on sata5), the catalog's `ostype` and `force_start` (the installer must boot now).
    `cloud_volid` overrides the default '<storage>:import/<id>.qcow2' with the file actually staged on the node.
    """
    reserved = set()
    if seed_volid:
        reserved.add(SEED_SLOT)
    if virtio_volid:
        reserved.add(VIRTIO_SLOT)
    mode = (req.create_mode or "qcow2").strip().lower()
    if mode not in ("qcow2", "iso"):
        raise PayloadError(f"Unknown create_mode '{req.create_mode}'. Use 'qcow2' or 'iso'.")
    if req.cpus < 1 or req.ram < 16:
        raise PayloadError("cpus must be at least 1 and ram at least 16 MB.")
    disk_gb = max(1, int(req.disk_size))
    if req.serial0 not in (None, "", "socket"):
        raise PayloadError("serial0 only supports 'socket'.")

    slots = _SlotAllocator(reserved)
    main_bus = normalize_bus(req.disk_controller)
    boot_disk = slots.take(main_bus)
    uses_scsi = main_bus == "scsi"

    data: Dict[str, Any] = {
        "vmid": vmid,
        "name": check_vm_name(req.name),
        "cores": req.cpus,
        "memory": req.ram,
        "agent": 1,
    }

    image: Optional[CloudImage] = None
    if mode == "iso":
        iso = resolve_iso_volid(req.source)
        data[boot_disk] = f"{DEFAULT_STORAGE}:{disk_gb}{_disk_opts(main_bus)}"
        data["ide2"] = f"{iso},media=cdrom"
        data["ostype"] = ostype or iso_ostype(iso)
        if ostype and ostype not in _OSTYPES:
            raise PayloadError(f"Unknown ostype '{ostype}'.")
        if seed_volid:
            data[SEED_SLOT] = f"{resolve_iso_volid(seed_volid)},media=cdrom"
        if virtio_volid:
            data[VIRTIO_SLOT] = f"{resolve_iso_volid(virtio_volid)},media=cdrom"
        # Blank disk first: the firmware falls through to the CD-ROM until an OS is installed.
        boot_order = [boot_disk, "ide2"]
    else:
        image = resolve_cloud_image(req.source)
        # Size 0 + import-from copies the image; the service grows it to disk_gb afterwards.
        src = cloud_volid or cloud_image_volid(image.id)
        if not _IMPORT_VOLID.match(src):
            raise PayloadError(f"Invalid cloud image volume '{src}'.")
        data[boot_disk] = f"{DEFAULT_STORAGE}:0,import-from={src}{_disk_opts(main_bus)}"
        data["ostype"] = image.ostype
        data["ide2"] = f"{DEFAULT_STORAGE}:cloudinit"
        data["serial0"] = "socket"   # many cloud images expect a serial console
        boot_order = [boot_disk]

    # Extra disks
    for disk in req.extra_disks:
        bus = normalize_bus(disk.controller)
        uses_scsi = uses_scsi or bus == "scsi"
        if disk.size < 1:
            raise PayloadError("Extra disk size must be at least 1 GB.")
        storage = _safe_id(disk.storage or DEFAULT_STORAGE, "storage")
        data[slots.take(bus)] = f"{storage}:{int(disk.size)}{_disk_opts(bus)}"

    if uses_scsi:
        data["scsihw"] = "virtio-scsi-single"

    # NICs: `nics` (net0 first) replaces the default net0; `extra_nics` is kept for older callers.
    if req.nics:
        nic_list = [_nic(n.model, n.bridge) for n in req.nics]
    else:
        nic_list = [_nic("virtio", "vmbr0")] + [_nic(n.model, n.bridge) for n in req.extra_nics]
    if len(nic_list) > 32:
        raise PayloadError("Too many network interfaces (max 32).")
    for i, nic in enumerate(nic_list):
        data[f"net{i}"] = nic
    boot_order.append("net0")
    data["boot"] = "order=" + ";".join(boot_order)

    if req.uefi:
        data["bios"] = "ovmf"
        data["efidisk0"] = f"{DEFAULT_STORAGE}:1,format=raw,efitype=4m,pre-enrolled-keys=0"

    if req.serial0 == "socket":
        data["serial0"] = "socket"

    if mode == "qcow2":
        assert image is not None
        data["ipconfig0"] = "ip=dhcp"
        data["ciuser"] = _safe_ci_user(req.ci_user or image.default_user)
        if req.password:
            data["cipassword"] = req.password
        if req.ssh_key and req.ssh_key.strip():
            # Proxmox requires the key list URL-encoded (with %20 for spaces, not '+').
            data["sshkeys"] = quote(req.ssh_key.strip() + "\n", safe="")
        if snippet_volid:
            # vendor-data, not user-data: Proxmox keeps generating user-data, so ciuser/cipassword/sshkeys
            # still apply, and the custom script's runcmd/packages/write_files run as well.
            data["cicustom"] = f"vendor={snippet_volid}"
        start_after = bool(req.start)
    else:
        if req.start or force_start:
            data["start"] = 1
        start_after = False

    if description:
        data["description"] = description[:8000]

    return CreatePlan(
        data=data, mode=mode, boot_disk=boot_disk, disk_size_gb=disk_gb,
        image=image, start_after=start_after,
    )


_CI_USER = re.compile(r"^[a-z_][a-z0-9_-]{0,31}$")


def _safe_ci_user(user: str) -> str:
    user = (user or "").strip()
    if not _CI_USER.match(user):
        raise PayloadError(f"Invalid login user '{user}'. Use lowercase letters, digits, '-' or '_' (max 32).")
    return user


_SECRET_KEYS = {"cipassword", "sshkeys"}


def redact(data: Dict[str, Any]) -> Dict[str, Any]:
    """Copy of a payload that is safe to log."""
    return {k: ("***" if k in _SECRET_KEYS else v) for k, v in data.items()}


def parse_size_gb(disk_value: str) -> Optional[float]:
    """'local-lvm:vm-1-disk-0,size=2252M' -> 2.2 (GB). None if no size is present."""
    m = re.search(r"(?:^|,)size=(\d+(?:\.\d+)?)([KMGT]?)", disk_value or "")
    if not m:
        return None
    num, unit = float(m.group(1)), m.group(2) or "G"
    factor = {"K": 1 / (1024 * 1024), "M": 1 / 1024, "G": 1, "T": 1024}[unit]
    return num * factor


_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))


def snippet_settings() -> Tuple[Optional[str], str]:
    """
    (backend-side folder for snippets or None if not configured, Proxmox storage id holding them).
    A relative SNIPPETS_PATH (e.g. 'shared') is resolved against the repository root.
    """
    path = os.getenv("SNIPPETS_PATH", "").strip() or None
    if path and not os.path.isabs(path):
        path = os.path.join(_REPO_ROOT, path)
    storage = _safe_id(os.getenv("SNIPPETS_STORAGE", "vms"), "SNIPPETS_STORAGE")
    return path, storage
