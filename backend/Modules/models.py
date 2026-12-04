from pydantic import BaseModel
from typing import Optional, List

class LoginRequest(BaseModel):
    username: str
    password: str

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

    def __repr__(self) -> str:  # never log the password or the script body (it may hold secrets)
        fields = self.model_dump(exclude={"password", "user_data"})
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
