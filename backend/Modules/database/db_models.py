import uuid
from datetime import datetime
from typing import Optional
from sqlalchemy import (
    Integer, BigInteger, String, Text, Boolean, DateTime,
    ForeignKey, UniqueConstraint, Index, func
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy import Uuid
from Modules.database.connection import Base


# ── 1. app_users ──────────────────────────────────────────────────────────────
class AppUser(Base):
    """
    Application-level users, separate from Proxmox auth.

    Ownership pattern: AppUser is the central hub. Every owned-entity table
    (vm_metadata, disk_metadata, and future tables like user_apps) carries an
    owner_user_id FK pointing back here. To add a new owned feature, create a
    new table with owner_user_id → app_users.id — no changes to this model needed.
    """
    __tablename__ = "app_users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    password_hash: Mapped[str] = mapped_column(String(256), nullable=False)
    role: Mapped[str] = mapped_column(
        String(32), nullable=False, default="viewer",
        comment="viewer | operator | admin"
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    last_login: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    # ── relationships (owned entities point here via owner_user_id FK) ────────
    audit_logs: Mapped[list["AuditLog"]] = relationship("AuditLog", back_populates="user")
    sessions: Mapped[list["UserSession"]] = relationship("UserSession", back_populates="user")
    vms: Mapped[list["VMMetadata"]] = relationship("VMMetadata", back_populates="owner")
    disks: Mapped[list["DiskMetadata"]] = relationship("DiskMetadata", back_populates="owner")
    # Future: apps, containers, networks, etc. follow the same pattern —
    # add the relationship here and owner_user_id FK on the new table.


# ── 2. audit_log ─────────────────────────────────────────────────────────────
class AuditLog(Base):
    """Immutable record of every state-changing action performed via the API."""
    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("app_users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    username_snapshot: Mapped[Optional[str]] = mapped_column(
        String(64), nullable=True,
        comment="Proxmox username at time of action; denormalized for durability"
    )
    action: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    node: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    vmid: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, index=True)
    details: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="success",
        comment="success | failure"
    )
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    timestamp: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), index=True
    )

    user: Mapped[Optional["AppUser"]] = relationship("AppUser", back_populates="audit_logs")

    __table_args__ = (
        Index("ix_audit_log_node_vmid", "node", "vmid"),
    )


# ── 3. vm_metadata ────────────────────────────────────────────────────────────
class VMMetadata(Base):
    """
    Extra metadata (notes + tags) for VMs, keyed by (node, vmid).
    owner_user_id links this VM to an app_users row (nullable — unowned VMs allowed).
    """
    __tablename__ = "vm_metadata"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    owner_user_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("app_users.id", ondelete="SET NULL"), nullable=True, index=True,
        comment="AppUser who owns this VM; NULL = unowned/shared"
    )
    node: Mapped[str] = mapped_column(String(64), nullable=False)
    vmid: Mapped[int] = mapped_column(Integer, nullable=False)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    tags: Mapped[Optional[str]] = mapped_column(
        String(512), nullable=True,
        comment="Comma-separated tag list, e.g. 'production,web,nginx'"
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    owner: Mapped[Optional["AppUser"]] = relationship("AppUser", back_populates="vms")

    __table_args__ = (
        UniqueConstraint("node", "vmid", name="uq_vm_metadata_node_vmid"),
        Index("ix_vm_metadata_node_vmid", "node", "vmid"),
    )


# ── 4. user_sessions ─────────────────────────────────────────────────────────
class UserSession(Base):
    """Server-side session store. Clients hold only an opaque session_id."""
    __tablename__ = "user_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[str] = mapped_column(
        String(64), unique=True, nullable=False, index=True,
        comment="UUID4 issued to the client as an opaque session identifier"
    )
    user_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("app_users.id", ondelete="CASCADE"), nullable=True, index=True
    )
    proxmox_ticket: Mapped[str] = mapped_column(Text, nullable=False)
    proxmox_csrf_token: Mapped[str] = mapped_column(Text, nullable=False)
    proxmox_username: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False,
        comment="created_at + 2 hours (matching Proxmox ticket TTL)"
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    user: Mapped[Optional["AppUser"]] = relationship("AppUser", back_populates="sessions")

    __table_args__ = (
        Index("ix_user_sessions_expires_at", "expires_at"),
    )


# ── 5. disk_metadata ─────────────────────────────────────────────────────────
class DiskMetadata(Base):
    """
    Per-disk metadata: UUID, OS-disk flag, notes. Keyed by (vmid, disk_key).
    owner_user_id links this disk to an app_users row (nullable — unowned disks allowed).
    """
    __tablename__ = "disk_metadata"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    owner_user_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("app_users.id", ondelete="SET NULL"), nullable=True, index=True,
        comment="AppUser who owns this disk; NULL = unowned/shared"
    )
    vmid: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    node: Mapped[str] = mapped_column(String(64), nullable=False)
    disk_key: Mapped[str] = mapped_column(
        String(32), nullable=False,
        comment="Proxmox disk slot, e.g. scsi0, virtio1, ide2"
    )
    disk_uuid: Mapped[Optional[str]] = mapped_column(
        String(64), nullable=True,
        comment="Block device UUID from inside the guest (if known)"
    )
    disk_type: Mapped[Optional[str]] = mapped_column(
        String(16), nullable=True,
        comment="os | data | swap | cdrom"
    )
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    owner: Mapped[Optional["AppUser"]] = relationship("AppUser", back_populates="disks")

    __table_args__ = (
        UniqueConstraint("vmid", "disk_key", name="uq_disk_metadata_vmid_disk_key"),
        Index("ix_disk_metadata_vmid_node", "vmid", "node"),
    )


# ── 6. user_preferences ──────────────────────────────────────────────────────
class UserPreference(Base):
    """
    Small per-user UI settings (e.g. the expanded-row card order), so they follow the user
    across browsers and re-logins. Keyed by the app username (Proxmox users such as root@pam
    have no app_users row, hence no FK). One row per (username, key); value is any JSON.
    """
    __tablename__ = "user_preferences"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    key: Mapped[str] = mapped_column(String(64), nullable=False)
    value: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    __table_args__ = (
        UniqueConstraint("username", "key", name="uq_user_preferences_username_key"),
    )


# ── 7. agents ────────────────────────────────────────────────────────────────
class LpveAgent(Base):
    """
    A Local-PVE agent (agent/lpve_agent) enrolled on a machine; docs/AGENTS_DESIGN.md §4.1.
    Not the QEMU guest agent. Live state (online, jobs) is in memory (services/agent_hub.py);
    this row keeps identity, the hashed secret and the last `hello`.
    """
    __tablename__ = "agents"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(128), nullable=False, comment="defaults to the hostname")
    hostname: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    os: Mapped[Optional[str]] = mapped_column(String(16), nullable=True, comment="windows | linux")
    os_name: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    os_version: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    agent_version: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    secret_hash: Mapped[str] = mapped_column(String(64), nullable=False, comment="sha256 hex of the agent secret")
    macs: Mapped[Optional[list]] = mapped_column(JSONB, nullable=True)
    ips: Mapped[Optional[list]] = mapped_column(JSONB, nullable=True)
    current_user: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    boot_time: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    capabilities: Mapped[Optional[list]] = mapped_column(JSONB, nullable=True)
    info: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True, comment="last hello")
    config: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True, comment="per-agent action config, pushed to the agent")
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    last_seen: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    enrolled_by: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)


# ── 8. agent_enrollment_tokens ───────────────────────────────────────────────
class AgentEnrollmentToken(Base):
    """One-time (or N-use) tokens an installer trades for agent credentials. Stored hashed."""
    __tablename__ = "agent_enrollment_tokens"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    note: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    created_by: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    max_uses: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    uses: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    revoked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


# ── 9. agent_settings ────────────────────────────────────────────────────────
class AgentSetting(Base):
    """Agents settings (Phase 4): action defaults. scope 'global' = every agent; scope '<agent id>' = a sparse
    per-agent override. Validated by services/agent_settings_pure.py. A new table, so create_all adds it."""
    __tablename__ = "agent_settings"

    scope: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )
    updated_by: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)


# ── 10. remembered_logins ────────────────────────────────────────────────────
class RememberedLogin(Base):
    """The last good Proxmox sign-in per Proxmox userid, for agents-only sign-in while Proxmox is unreachable
    (services/app_auth_pure.py). password_hash is salted scrypt, never the plaintext."""
    __tablename__ = "remembered_logins"

    userid: Mapped[str] = mapped_column(String(128), primary_key=True, comment="Proxmox user@realm")
    username: Mapped[str] = mapped_column(String(128), nullable=False, comment="display name (gil, root@pam)")
    password_hash: Mapped[str] = mapped_column(String(256), nullable=False)
    role: Mapped[str] = mapped_column(String(16), nullable=False, comment="last known app role")
    last_success_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


# ── 11. local_accounts ───────────────────────────────────────────────────────
class LocalAccount(Base):
    """Agent-only app accounts created by an admin; they sign in to Agent mode with or without Proxmox.
    Not the legacy app_users (those act through PROXMOX_USER). password_hash is salted scrypt."""
    __tablename__ = "local_accounts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    password_hash: Mapped[str] = mapped_column(String(256), nullable=False)
    role: Mapped[str] = mapped_column(String(16), nullable=False, default="viewer", comment="viewer | operator | admin")
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    created_by: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    last_login: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


# ── 12. app_sessions ─────────────────────────────────────────────────────────
class AppSession(Base):
    """App-issued sessions for sign-ins without a Proxmox ticket (local accounts, remembered logins while
    Proxmox is down). Agents-only. The client holds `LPVE:<random>`; only its sha256 is stored."""
    __tablename__ = "app_sessions"

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    username: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    userid: Mapped[Optional[str]] = mapped_column(String(128), nullable=True, comment="Proxmox user@realm (offline kind)")
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False, comment="local | offline")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_used_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


# ── 13. rdp_cert_pins ────────────────────────────────────────────────────────
class RdpCertPin(Base):
    """Remote Desktop certificate pins (docs/REMOTE_DESKTOP_DESIGN.md §16.5.7): the target's RDP leaf certificate
    SHA-256, pinned on first use; a different certificate later is refused until an admin trusts it.
    A new table, so create_all adds it."""
    __tablename__ = "rdp_cert_pins"

    target_key: Mapped[str] = mapped_column(String(160), primary_key=True, comment="agent:<uuid> | vm:<node>/<vmid>")
    sha256: Mapped[str] = mapped_column(String(64), nullable=False, comment="lower-case hex of the leaf DER")
    subject: Mapped[Optional[str]] = mapped_column(String(256), nullable=True, comment="leaf subject CN")
    first_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    last_seen: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    trusted_by: Mapped[Optional[str]] = mapped_column(String(128), nullable=True, comment="null = first use")
    trusted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


# ── 14. legacy_sessions ──────────────────────────────────────────────────────
class LegacySession(Base):
    """Which shared-account (PROXMOX_USER) tickets belong to a legacy `app_users` sign-in. Legacy accounts act
    through the shared Proxmox account, so the ticket alone says nothing about who signed in; this row lets
    the backend's own checks (agents, remote desktop, agent settings) see the account and its role. Only the
    ticket's sha256 is stored. /auth/renew carries a row over to the new ticket; logout deletes it."""
    __tablename__ = "legacy_sessions"

    ticket_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    username: Mapped[str] = mapped_column(String(64), nullable=False, index=True, comment="app_users.username")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)


# ── 15. user_permissions ─────────────────────────────────────────────────────
class UserPermission(Base):
    """Per-user feature permissions an admin gives an operator (services/permissions_pure.py). Keyed by the
    display name in lower case ('gil', 'root@pam'), like user_preferences: no FK, Proxmox users have no row
    elsewhere. No row = the default operator permissions. Admins and viewers ignore it."""
    __tablename__ = "user_permissions"

    username: Mapped[str] = mapped_column(String(128), primary_key=True)
    permissions: Mapped[Optional[list]] = mapped_column(JSONB, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )
    updated_by: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)


# ── 16. tools_hosts ──────────────────────────────────────────────────────────
class ToolsHost(Base):
    """Integrations → Portainer tools host: a host bootstrap.sh set up (services/tools_host_pure.py).
    Never a password: `info` is bootstrap's result line (user names, ports, the CA's public root),
    `access` how the app reached it (SSH host/port/user, or an agent id), `settings` the flags used."""
    __tablename__ = "tools_hosts"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    host: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    state_dir: Mapped[str] = mapped_column(String(255), nullable=False, default="/opt/lpve-tools")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="failed",
                                        comment="deployed | failed | removed")
    info: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    access: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    settings: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    last_run: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )
    updated_by: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)


# ── 17. agent_command_history ─────────────────────────────────────────────────
class AgentCommandHistory(Base):
    """Shell history lines an agent read from a machine and shipped in a `history_batch` frame
    (docs/AGENTS_DESIGN.md §16). Read-only audit data; admins only. A new table, so create_all adds it.
    `batch_id` (the frame's event id) gives persistent dedup of a re-sent batch; retention trims by `created_at`."""
    __tablename__ = "agent_command_history"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    agent_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    os_user: Mapped[Optional[str]] = mapped_column(String(256), nullable=True, comment="the OS account")
    shell: Mapped[str] = mapped_column(String(16), nullable=False, comment="powershell | bash | zsh")
    source: Mapped[Optional[str]] = mapped_column(String(1024), nullable=True, comment="the history file")
    command: Mapped[str] = mapped_column(Text, nullable=False)
    seq: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, comment="line index within the file")
    executed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    batch_id: Mapped[str] = mapped_column(String(32), nullable=False)
    recorded_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True,
                                                            comment="when the agent read it")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())

    __table_args__ = (
        Index("ix_cmd_history_agent_created", "agent_id", "created_at"),
        Index("ix_cmd_history_agent_batch", "agent_id", "batch_id"),
    )


# ── Future owned-entity template ──────────────────────────────────────────────
# To add a new user-owned feature (e.g. apps, containers, networks):
#
#   class UserApp(Base):
#       __tablename__ = "user_apps"
#       id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
#       owner_user_id: Mapped[Optional[int]] = mapped_column(
#           Integer, ForeignKey("app_users.id", ondelete="SET NULL"), nullable=True, index=True
#       )
#       # ... feature-specific columns ...
#       owner: Mapped[Optional["AppUser"]] = relationship("AppUser", back_populates="apps")
#
#   Then add to AppUser:
#       apps: Mapped[list["UserApp"]] = relationship("UserApp", back_populates="owner")
