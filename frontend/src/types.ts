// types.ts

export interface Auth {
  ticket: string;
  csrf_token: string;
  username?: string;
  role?: 'admin' | 'operator' | 'viewer';
  user_dir?: string;
}

export interface VM {
  vmid: number;
  name: string;
  status: string;
  /** QEMU state: "running", "paused" (suspended), "prelaunch", … (status stays "running" when paused). */
  qmpstatus?: string;
  os: string;
  cpus: number;
  ram: number;
  num_hdd: number;
  hdd_sizes: string;
  ip_address: string;
  hdd_free: string;
  config?: Record<string, string>;
  node: string;
  net0_mac?: string;
  net0_ip?: string;
  net0_bridge?: string;
  net0_model?: string;
  net0_firewall?: boolean;
}

export interface Snapshot {
  name: string;
  description?: string;
  snaptime?: number;
}

export interface TaskStatus {
  status: string;
  exitstatus?: string;
}

export interface VMCreate {
  name: string;
  cpus: number;
  ram: number;
  /** Cloud image id (qcow2 mode) or ISO volid / file name (iso mode). */
  source: string;
  uefi?: boolean;
  serial0?: 'socket';
  create_mode?: 'qcow2' | 'iso';
  disk_size?: number;
  /** Bus name or form label ('VirtIO SCSI', 'VirtIO Block', 'SATA', 'IDE'); the backend normalizes it. */
  disk_controller?: string;
  extra_disks?: { size: number; storage?: string; controller: string }[];
  /** net0, net1, ... — replaces the backend's default net0 when given. */
  nics?: { bridge: string; model: string }[];
  /** Legacy: added after a default virtio/vmbr0 net0. */
  extra_nics?: { bridge: string; model: string }[];
  /** Start the VM once it is created. */
  start?: boolean;
  // Cloud-Init: applied in cloud-image (qcow2) mode only.
  ci_user?: string;
  password?: string;
  ssh_key?: string;
  /** Written as a vendor-data snippet; ignored by the backend unless SNIPPETS_PATH is configured. */
  user_data?: string;
  /** Unattended OS install (ISO mode only). */
  unattended?: UnattendedOptions;
}

export type InstallerId = 'preseed' | 'autoinstall' | 'kickstart' | 'windows';

/** Answers for an unattended install; the backend validates them (services/autoinstall_pure.py). */
export interface UnattendedOptions {
  enabled: boolean;
  /** Default: from each VM's name. */
  hostname?: string;
  username?: string;
  password?: string;
  ssh_key?: string;
  locale?: string;
  timezone?: string;
  keyboard?: string;
  windows_edition?: string;
  product_key?: string;
  rdp?: boolean;
}

export interface WindowsEdition { id: string; label: string; index?: number; name?: string }

/** What the OS catalog (backend/helpers/autoinstall/catalog.json) makes of an ISO file name. */
export interface IsoOsInfo {
  /** Groups files of one OS release: debian-12, ubuntu-24.04, win-2022. */
  key: string;
  family: string;
  family_label: string;
  name: string;
  release: string;
  version: string;
  arch: string | null;
  edition: string | null;
  ostype: string;
  role: 'os' | 'drivers' | 'tools';
  installer: InstallerId | null;
  unattended: boolean;
  /** Why there is no unattended install, or a caveat. */
  note: string | null;
  windows_editions: WindowsEdition[];
}

/** GET /node/{node}/isos */
export interface NodeIso {
  volid: string;
  name: string;
  storage: string;
  size?: number;
  os?: IsoOsInfo;
}

export interface InstallerInfo {
  label: string;
  delivery: 'http' | 'seed_iso';
  summary: string;
  requirements: string;
  fallback: string;
  seed_label?: string;
  boot_wait_s?: number;
}

/** GET /autoinstall/installers */
export interface InstallersInfo {
  installers: Record<InstallerId, InstallerInfo>;
  /** How a new VM reaches this server (Debian downloads its preseed from it). */
  http_base_url: string | null;
  /** False when the backend lacks pycdlib (seed CDs can't be built). */
  seed_iso_available: boolean;
}

/** GET /node/{node}/cloud-images */
export interface CloudImagesInfo {
  storage: string;
  images: { id: string; file?: string; volid?: string; available: boolean; default_user?: string; error?: string }[];
  iso_only: string[];
  user_data_enabled: boolean;
  /** Why custom scripts are unavailable (null when they work). */
  user_data_note?: string | null;
}

export interface VMUpdate {
  vmid: number;
  name?: string;
  cpus?: number;
  ram?: string;
  source?: string;
}

export interface VMCloneRequest {
  name: string;
  full: boolean;
  target: string;
  storage?: string;
}

export interface Node {
  node: string;
  status: 'online' | 'offline';
  cpu: number;
  maxcpu: number;
  mem: number;
  maxmem: number;
  disk: number;
  maxdisk: number;
  uptime: number;
}

export interface Storage {
  storage: string;
  type: string;
  content: string;
  used: number;
  avail: number;
  total: number;
  enabled: boolean;
}

export interface Container {
  vmid: number;
  name: string;
  status: string;
  cpus: number;
  maxmem: number;
  disk: number;
  maxdisk: number;
  uptime?: number;
}

export interface BackupJob {
  id: string;
  enabled: boolean;
  node: string;
  schedule: string;
  vmid?: string;
  storage: string;
  compress: string;
  mode: 'snapshot' | 'suspend' | 'stop';
}

export interface NetworkInterface {
  name: string;
  type: string;
  active: boolean;
  autostart: boolean;
  bridge_ports?: string;
  address?: string;
  netmask?: string;
  gateway?: string;
}

export interface ProxmoxUser {
  userid: string;
  enable: boolean;
  expire?: number;
  firstname?: string;
  lastname?: string;
  email?: string;
  groups?: string[];
}

export interface Permission {
  path: string;
  roleid: string;
  type: 'user' | 'group';
  ugid: string;
}

export interface Resource {
  id: string;
  type: 'node' | 'vm' | 'storage' | 'pool';
  node?: string;
  vmid?: number;
  status?: string;
  name?: string;
  pool?: string;
}

export interface VNCInfo {
  cert: string;
  port: number;
  ticket: string;
  upid: string;
  user: string;
}

export interface ApiResponse<T> {
  data: T;
}

export interface ApiError {
  errors: Record<string, string>;
}

export interface LoginForm {
  username: string;
  password: string;
  realm?: string;
}

export interface VMCloneForm {
  newid: number;
  name?: string;
  description?: string;
  target?: string;
  full?: boolean;
}

export type VMStatus = 'running' | 'stopped' | 'suspended' | 'paused';
export type TaskType =
  | 'start'
  | 'stop'
  | 'restart'
  | 'shutdown'
  | 'suspend'
  | 'resume'
  | 'clone'
  | 'migrate';

export const QueryKeys = {
  VMS: 'vms',
  VM_DETAIL: 'vm-detail',
  NODES: 'nodes',
  STORAGE: 'storage',
  TASKS: 'tasks',
  SNAPSHOTS: 'snapshots',
  CONTAINERS: 'containers',
  USERS: 'users',
  PERMISSIONS: 'permissions',
} as const;

export interface ProxmoxVMConfig {
  // NICs: net0, net1, net2, ... unlimited
  [key: `net${number}`]: string | undefined;

  // Common VM hardware settings
  name?: string;
  cores?: number;
  memory?: number;
  ostype?: string;
  agent?: number;

  // Disks
  [key: `scsi${number}`]: string | undefined;
  [key: `virtio${number}`]: string | undefined;
  [key: `sata${number}`]: string | undefined;
  [key: `ide${number}`]: string | undefined;

  // Fallback for any other Proxmox config keys
  [key: string]: any;
}

export interface VMConfigResponse {
  vmid: number;
  name: string;
  cores: number;
  memory: number;
  ostype: string;
  hdd_sizes: string;
  num_hdd: number;
  hdd_free: string;
  ip_address: string;
  status: string;
  config: ProxmoxVMConfig;
}


// ── VM firewall (backend Modules/routes/firewall.py) ─────────────────────────

export type FirewallAction = 'ACCEPT' | 'DROP' | 'REJECT';

/** A rule as Proxmox returns it. For type 'group', `action` is the security-group name. */
export interface FirewallRule {
  pos: number;
  type: 'in' | 'out' | 'group';
  action: string;
  enable?: number;
  macro?: string;
  proto?: string;
  sport?: string;
  dport?: string;
  source?: string;
  dest?: string;
  iface?: string;
  log?: string;
  comment?: string;
  'icmp-type'?: string;
}

/** Absent keys mean the Proxmox default (see FIREWALL_DEFAULTS in Firewall/firewallUtils.ts). */
export interface FirewallOptions {
  enable?: number;
  policy_in?: FirewallAction;
  policy_out?: FirewallAction;
  log_level_in?: string;
  log_level_out?: string;
  dhcp?: number;
  ndp?: number;
  radv?: number;
  macfilter?: number;
  ipfilter?: number;
}

export interface FirewallOverview {
  options: FirewallOptions;
  options_digest?: string;
  rules: FirewallRule[];
  rules_digest?: string;
  nics: { name: string; firewall: boolean }[];
  config_digest?: string;
  /** null: the account can't read it (needs Sys.Audit). */
  datacenter_enabled: boolean | null;
  node_enabled: boolean | null;
}

/** Admin Firewall page: the datacenter, a node or a security group. */
export type FirewallScope = 'cluster' | 'node' | 'group';

export interface FirewallScopeData {
  scope: FirewallScope;
  name: string | null;
  /** Datacenter and node only (a security group has rules only). */
  options?: Record<string, string | number>;
  options_digest?: string;
  rules: FirewallRule[];
  rules_digest?: string;
  /** Datacenter only: the security groups. */
  groups?: { name: string; comment: string }[];
  groups_digest?: string;
}

export interface FirewallReferences {
  macros: { name: string; descr: string }[];
  groups: { name: string; comment: string }[];
  refs: { type: 'alias' | 'ipset' | string; ref: string; comment: string }[];
}

/** What the rule form sends (POST/PUT /firewall/rules). Blank fields are cleared on update. */
export interface FirewallRuleInput {
  type: 'in' | 'out' | 'group';
  action: string;
  enable: boolean;
  macro?: string;
  proto?: string;
  sport?: string;
  dport?: string;
  source?: string;
  dest?: string;
  iface?: string;
  log?: string;
  comment?: string;
  icmp_type?: string;
}
