import api from '../../../../api';
import { enc, usePveQuery } from '../../pveAdminApi';

/** Shapes from backend/Modules/routes/pve_disks.py (services/pve_disks_pure.py). */

export interface Partition {
  devpath: string;
  parent?: string | null;
  used: string;
  size: number | null;
  mounted: boolean;
  gpt: boolean;
  blockers: string[];
  wipeable: boolean;
}

export interface Disk {
  devpath: string;
  type: string;
  used: string;
  size: number | null;
  gpt: boolean;
  model: string;
  serial: string;
  vendor: string;
  wwn: string;
  health: string;
  rpm: number | null;
  wearout: number | string;
  transport: string;
  mounted: boolean;
  osd: boolean;
  /** Has a BIOS boot / EFI partition: the Proxmox system disk. */
  system: boolean;
  partitions: Partition[];
  /** Unused whole disk: may be initialized or used for a new LVM / thin pool / directory / ZFS pool. */
  free: boolean;
  /** Why it can't be wiped (mounted, LVM, ZFS, Ceph OSD, boot partition…). */
  blockers: string[];
  wipeable: boolean;
}

export interface DiskList {
  disks: Disk[];
  free: string[];
  summary: { disks: number; unused: number; total_size: number; health_problems: string[] };
}

export interface VolumeGroup {
  name: string;
  size: number | null;
  free: number | null;
  lvcount: number;
  pvs: { name: string; size: number | null; free: number | null }[];
  system: boolean;
}

export interface ThinPool {
  lv: string;
  vg: string;
  size: number | null;
  used: number | null;
  metadata_size: number | null;
  metadata_used: number | null;
  system: boolean;
}

export interface DirStorage {
  name: string;
  path: string;
  device: string;
  type: string;
  options: string;
  unitfile: string;
}

export interface ZfsPool {
  name: string;
  size: number | null;
  alloc: number | null;
  free: number | null;
  frag: number | null;
  dedup: number | string | null;
  health: string;
  system: boolean;
}

export interface ZfsVdev {
  name: string;
  state?: string;
  read?: number;
  write?: number;
  cksum?: number;
  msg?: string;
  children: ZfsVdev[];
}

export interface ZfsDetail {
  name: string;
  state?: string;
  status?: string;
  action?: string;
  scan?: string;
  errors?: string;
  children: ZfsVdev[];
}

export interface SmartData {
  disk: string;
  health: string;
  type: string;
  text: string;
  attributes: Record<string, unknown>[];
}

export type VolumeKind = 'lvm' | 'lvmthin' | 'directory' | 'zfs';

const base = (node: string) => `/pve/nodes/${enc(node)}/disks`;

/** Query keys (prefixed with 'pve-admin' by usePveQuery / usePveAction). */
export const diskKeys = {
  all: (node: string) => ['disks', node] as const,
  list: (node: string) => ['disks', node, 'list'] as const,
  kind: (node: string, kind: VolumeKind) => ['disks', node, kind] as const,
  zfs: (node: string, name: string) => ['disks', node, 'zfs', name] as const,
  smart: (node: string, disk: string) => ['disks', node, 'smart', disk] as const,
};

export const useDiskList = (node: string) => usePveQuery<DiskList>(diskKeys.list(node), base(node), { staleTime: 10_000 });

export const useVolumes = <T,>(node: string, kind: VolumeKind) =>
  usePveQuery<T[]>(diskKeys.kind(node, kind), `${base(node)}/${kind}`, { staleTime: 10_000 });

export const useZfsDetail = (node: string, name: string | null) =>
  usePveQuery<ZfsDetail>(diskKeys.zfs(node, name ?? ''), name ? `${base(node)}/zfs/${enc(name)}` : null);

export const useSmart = (node: string, disk: string | null) =>
  usePveQuery<SmartData>(diskKeys.smart(node, disk ?? ''), disk ? `${base(node)}/smart` : null,
    { params: disk ? { disk } : undefined, staleTime: 0 });

// ── Writes (each answers {upid}) ─────────────────────────────────────────────
export const initGpt = (node: string, disk: string, confirm: string) =>
  api.post(`${base(node)}/initgpt`, { disk, confirm });

export const wipeDisk = (node: string, disk: string, confirm: string) =>
  api.put(`${base(node)}/wipedisk`, { disk, confirm });

export interface CreateOnDeviceBody { device: string; name: string; add_storage: boolean; filesystem?: 'ext4' | 'xfs' }
export const createOnDevice = (node: string, kind: Exclude<VolumeKind, 'zfs'>, body: CreateOnDeviceBody) =>
  api.post(`${base(node)}/${kind}`, body);

export interface CreateZfsBody {
  name: string;
  raidlevel: string;
  devices: string[];
  ashift: number;
  compression: string;
  add_storage: boolean;
  draid_data?: number;
  draid_spares?: number;
}
export const createZfs = (node: string, body: CreateZfsBody) => api.post(`${base(node)}/zfs`, body);

export const removeVolume = (node: string, kind: VolumeKind, name: string,
  o: { confirm: string; cleanup_config: boolean; cleanup_disks: boolean; volume_group?: string }) =>
  api.delete(`${base(node)}/${kind}/${enc(name)}`, { params: o });
