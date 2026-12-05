from pydantic import BaseModel
from typing import Any, Dict, Optional, List, Literal

class LoginRequest(BaseModel):
    username: str
    password: str
    # Login mode (UI scope): PVE management, Agent management, or Admin (sees all; admins only).
    # None (an older client) -> 'admin' for admins, 'pve' for everyone else.
    mode: Optional[Literal['pve', 'agent', 'admin']] = None

class AuthResponse(BaseModel):
    ticket: str
    csrf_token: str

class ExtraDisk(BaseModel):
    size: int = 20          # GB
    storage: str = "local-lvm"
    controller: str = "scsi"   # scsi | virtio | sata | ide

class ExtraNic(BaseModel):
    bridge: str = "vmbr0"
    model: str = "virtio"

class UnattendedOptions(BaseModel):
    """Unattended OS install (ISO mode): answers for the installer. Validated in services/autoinstall_pure.py."""
    enabled: bool = True
    hostname: Optional[str] = None       # default: from the VM name
    username: Optional[str] = None       # Linux: required; Windows: default Administrator
    password: Optional[str] = None
    ssh_key: Optional[str] = None        # one OpenSSH public key per line (Linux)
    locale: Optional[str] = None         # en_US.UTF-8
    timezone: Optional[str] = None       # Etc/UTC
    keyboard: Optional[str] = None       # us
    windows_edition: Optional[str] = None
    product_key: Optional[str] = None
    rdp: Optional[bool] = True           # Windows: turn on Remote Desktop

    def __repr__(self) -> str:
        fields = self.model_dump(exclude={"password", "product_key"})
        return f"UnattendedOptions({fields!r}, password={'***' if self.password else None})"

    __str__ = __repr__

class VMCreateRequest(BaseModel):
    name: str
    cpus: int
    ram: int
    source: str          # cloud image id (qcow2), or ISO file name / volid such as "local:iso/x.iso"
    uefi: bool = False
    create_mode: str = "qcow2"   # "qcow2" | "iso"
    disk_size: int = 32          # GB for the main disk
    disk_controller: str = "scsi"  # bus name or form label: scsi | virtio | sata | ide | "VirtIO SCSI" | ...
    extra_disks: List[ExtraDisk] = []
    nics: List[ExtraNic] = []    # net0, net1, ... (replaces the default net0 when given)
    extra_nics:  List[ExtraNic]  = []  # legacy: net1, net2, ... after a default virtio/vmbr0 net0
    start: bool = False          # start the VM once it is created
    serial0: Optional[str] = None  # only "socket"
    # Cloud-Init (cloud-image mode only)
    ci_user: Optional[str] = None
    password: Optional[str] = None
    ssh_key: Optional[str] = None
    user_data: Optional[str] = None  # written as a vendor-data snippet when SNIPPETS_PATH is set
    # Unattended install (ISO mode only)
    unattended: Optional[UnattendedOptions] = None

    def __repr__(self) -> str:  # never log the password or the script body (it may hold secrets)
        fields = self.model_dump(exclude={"password": True, "user_data": True,
                                          "unattended": {"password": True, "product_key": True}})
        return (f"VMCreateRequest({fields!r}, password={'***' if self.password else None}, "
                f"user_data={f'<{len(self.user_data)} chars>' if self.user_data else None})")

    __str__ = __repr__

class VMUpdateRequest(BaseModel):
    name: Optional[str] = None
    cpus: Optional[int] = None
    ram: Optional[int] = None

class VMCloneRequest(BaseModel):
    """
    Request body for cloning a VM.
    - name: name of the new VM
    - full: whether to perform a full clone (True) or a linked clone (False)
    - target: node to create the clone on
    - storage: (optional) custom storage ID for the clone
    """
    name: str
    full: bool = False
    target: str
    storage: Optional[str] = None

class VMDiskAddRequest(BaseModel):
    controller: str
    bus: int
    size: int
    storage: str
    format: Optional[str] = "qcow2"


# ── VM firewall ──────────────────────────────────────────────────────────────

class FirewallRuleRequest(BaseModel):
    """A VM firewall rule. Blank optional fields are cleared on update (Proxmox `delete=`)."""
    type: str                      # in | out | group
    action: str                    # ACCEPT | DROP | REJECT, or the security-group name for type=group
    enable: bool = True
    macro: Optional[str] = None
    proto: Optional[str] = None
    sport: Optional[str] = None
    dport: Optional[str] = None
    source: Optional[str] = None
    dest: Optional[str] = None
    iface: Optional[str] = None    # net0, net1, ...
    log: Optional[str] = None
    comment: Optional[str] = None
    icmp_type: Optional[str] = None
    pos: Optional[int] = None      # add: insert at this position (default: top)
    digest: Optional[str] = None   # the rules digest the client last read

    def to_rule(self) -> dict:
        d = self.model_dump(exclude={"pos", "digest", "icmp_type"})
        d["icmp-type"] = self.icmp_type
        return d

class FirewallRulePatch(BaseModel):
    """Move a rule (moveto) or switch it on/off (enable) without touching its other fields."""
    moveto: Optional[int] = None
    enable: Optional[bool] = None
    digest: Optional[str] = None

class FirewallOptionsRequest(BaseModel):
    enable: Optional[bool] = None
    policy_in: Optional[str] = None
    policy_out: Optional[str] = None
    log_level_in: Optional[str] = None   # "" clears it
    log_level_out: Optional[str] = None
    dhcp: Optional[bool] = None
    ndp: Optional[bool] = None
    radv: Optional[bool] = None
    macfilter: Optional[bool] = None
    ipfilter: Optional[bool] = None
    digest: Optional[str] = None

class NicFirewallRequest(BaseModel):
    firewall: bool
    digest: Optional[str] = None   # the VM config digest the client last read

class FirewallLevelOptionsRequest(BaseModel):
    """Datacenter or node firewall options: any subset of that level's keys
    (firewall_payload.OPTION_SPECS). A log level of "" clears it."""
    options: Dict[str, Any]
    digest: Optional[str] = None

class SecurityGroupRequest(BaseModel):
    group: str
    comment: Optional[str] = None
