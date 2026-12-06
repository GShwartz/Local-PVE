import { enc } from '../../pveAdminApi';

/** Ceph types (backend: Modules/routes/pve_ceph.py, shapes in services/pve_ceph_pure.py). */

export type CephInstallState = 'not_installed' | 'not_initialized' | 'no_monitor' | 'ok' | 'forbidden' | 'error' | 'unauthorized';

export interface CephHealthCheck { name: string; severity: string; message: string; count?: number | null; muted: boolean; detail: string[] }

export interface CephStatus {
  fsid?: string | null;
  health: { status: string; checks: CephHealthCheck[] };
  mon: { total: number; names: string[]; quorum: string[] };
  mgr: { active: string | null; available: boolean; standbys: string[]; num_standbys: number };
  osd: { total: number; up: number; in: number };
  pg: { total: number; states: { state: string; count: number }[]; pools: number; objects: number };
  usage: { used: number | null; total: number | null; avail: number | null; data: number | null };
  io: { read_bps: number; write_bps: number; read_ops: number; write_ops: number };
  mds: { up: number; in: number; standby: number };
}

export interface CephState {
  state: CephInstallState;
  message: string | null;
  packages: Record<string, string>;
  version: string | null;
  status: CephStatus | null;
}

export interface CephRelease { release: string; version: string; default: boolean; available: boolean; unsupported: boolean }
export interface CephInstallOptions {
  releases: CephRelease[];
  releases_source: 'node' | 'default';
  default_release: string;
  repositories: { id: string; label: string; hint: string }[];
  command: { cmd: string; cmd_opts: string; preview: string };
  pve_version?: string | null;
}

export interface CephDaemon {
  name: string;
  host?: string | null;
  addr?: string | null;
  state: string;
  version?: string | null;
  quorum?: boolean;
  rank?: number | string | null;
  fs_name?: string | null;
  standby_replay?: boolean;
}

export interface CephOsd {
  id: number;
  name: string;
  host?: string | null;
  up: boolean;
  status: string;
  in: boolean;
  device_class?: string | null;
  crush_weight?: number | null;
  reweight?: number | null;
  total?: number | null;
  used?: number | null;
  used_fraction?: number | null;
  apply_latency_ms?: number | null;
  commit_latency_ms?: number | null;
  osdtype?: string | null;
  version?: string | null;
}
export interface CephOsdTree { osds: CephOsd[]; hosts: string[]; flags: string[] }
export interface CephDisk { devpath: string; size?: number | null; model?: string | null; type?: string | null; serial?: string | null }

export interface CephPool {
  name: string;
  id?: number | null;
  type: string;
  size?: number | null;
  min_size?: number | null;
  pg_num?: number | null;
  pg_num_final?: number | null;
  pg_num_min?: number | null;
  pg_autoscale_mode?: string | null;
  crush_rule?: string | null;
  used?: number | null;
  used_fraction?: number | null;
  applications: string[];
  target_size?: string | null;
  target_size_ratio?: number | null;
}

export interface CephFs { name: string; metadata_pool?: string | null; data_pools: string[] }

export const cephPath = (node: string, rest = '') => `/pve/nodes/${enc(node)}/ceph${rest}`;

export const CEPH_DOCS = 'https://pve.proxmox.com/pve-docs/chapter-pveceph.html';

/** Health status → pill tone + words. */
export const healthTone = (s?: string | null): 'green' | 'amber' | 'red' | 'gray' =>
  s === 'HEALTH_OK' ? 'green' : s === 'HEALTH_WARN' ? 'amber' : s === 'HEALTH_ERR' ? 'red' : 'gray';
export const healthWord = (s?: string | null) =>
  s === 'HEALTH_OK' ? 'Healthy' : s === 'HEALTH_WARN' ? 'Warning' : s === 'HEALTH_ERR' ? 'Error' : 'Unknown';
