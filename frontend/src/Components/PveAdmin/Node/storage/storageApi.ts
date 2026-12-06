import api from '../../../../api';
import { enc, usePveQuery } from '../../pveAdminApi';

/*
 * Data layer of the per-node storage view (PVE Management → <storage>). Backend: routes/pve_storage.py,
 * every path under /pve/nodes/{node}/storage/{storage}. Query keys: ['pve-admin', 'storage', node, storage, ...].
 */

export type TabId = 'summary' | 'backups' | 'vm-disks' | 'ct-volumes' | 'iso' | 'templates' | 'import' | 'snippets' | 'permissions';
export type ContentType = 'backup' | 'images' | 'rootdir' | 'iso' | 'vztmpl' | 'import' | 'snippets';
export type UploadContent = 'iso' | 'vztmpl' | 'import';

export const TAB_CONTENT: Partial<Record<TabId, ContentType>> = {
  backups: 'backup', 'vm-disks': 'images', 'ct-volumes': 'rootdir', iso: 'iso', templates: 'vztmpl', import: 'import', snippets: 'snippets',
};

export interface StorageSummary {
  storage: string;
  type?: string | null;
  content: string[];
  tabs: TabId[];
  enabled: boolean;
  active: boolean;
  shared: boolean;
  total?: number | null;
  used?: number | null;
  avail?: number | null;
  used_fraction?: number | null;
  config?: Record<string, string | number> | null;
}

export interface DiskUsage {
  owner: { type: 'qemu' | 'lxc'; node?: string; name?: string; status?: string; template?: boolean } | null;
  referenced_by: string[];
  snapshot_refs: string[];
  children: string[];
  state: 'in-use' | 'unused' | 'snapshot' | 'unknown' | 'stray' | 'orphan' | 'base';
  deletable: boolean;
  reason: string;
}

export interface Volume {
  volid: string;
  name: string;
  content: ContentType;
  format?: string | null;
  size?: number | null;
  approximate?: boolean;
  used?: number | null;
  ctime?: number | null;
  vmid?: number | null;
  notes?: string | null;
  protected?: boolean;
  parent?: string | null;
  encrypted?: boolean;
  verification?: string | null;
  guest_type?: 'qemu' | 'lxc' | null;
  usage?: DiskUsage;
}

export interface RrdPoint { time: number; used: number; total: number }

export interface CatalogEntry {
  template: string; package?: string; os?: string; version?: string; section?: string; headline?: string;
  description?: string; source?: string; downloaded: boolean;
}

export interface AclRow { path: string; type: 'user' | 'group' | 'token'; ugid: string; role: string; propagate: boolean }
export interface StoragePermissions {
  path: string;
  direct: AclRow[];
  inherited: AclRow[];
  users: string[];
  tokens: string[];
  groups: string[];
  roles: string[];
}

export const STORAGE_TYPE: Record<string, string> = {
  dir: 'Directory', lvmthin: 'LVM-thin', lvm: 'LVM', zfspool: 'ZFS', nfs: 'NFS', cifs: 'SMB/CIFS', pbs: 'Proxmox Backup Server',
  rbd: 'Ceph RBD', cephfs: 'CephFS', iscsi: 'iSCSI', btrfs: 'Btrfs', esxi: 'ESXi', zfs: 'ZFS over iSCSI',
};

export const base = (node: string, storage: string) => `/pve/nodes/${enc(node)}/storage/${enc(storage)}`;
export const key = (node: string, storage: string, ...rest: unknown[]) => ['storage', node, storage, ...rest];
export const volPath = (node: string, storage: string, volid: string) => `${base(node, storage)}/content/${enc(volid)}`;

export const useSummary = (node: string, storage: string) =>
  usePveQuery<StorageSummary>(key(node, storage, 'summary'), base(node, storage), { refetchInterval: 30_000 });

export const useContent = (node: string, storage: string, content: ContentType | null) =>
  usePveQuery<Volume[]>(key(node, storage, 'content', content), content ? `${base(node, storage)}/content` : null,
    { params: { content }, refetchInterval: 30_000 });

export const useRrd = (node: string, storage: string, timeframe: string) =>
  usePveQuery<RrdPoint[]>(key(node, storage, 'rrd', timeframe), `${base(node, storage)}/rrd`,
    { params: { timeframe }, refetchInterval: 60_000, staleTime: 30_000 });

export const usePermissions = (node: string, storage: string) =>
  usePveQuery<StoragePermissions>(key(node, storage, 'permissions'), `${base(node, storage)}/permissions`);

export const useCatalog = (node: string, storage: string, enabled: boolean) =>
  usePveQuery<{ templates: CatalogEntry[]; note?: string | null }>(key(node, storage, 'catalog'),
    enabled ? `${base(node, storage)}/catalog` : null, { staleTime: 60_000 });

// ── File-name rules (mirror services/pve_storage_pure.py) ────────────────────
export const EXTENSIONS: Record<UploadContent, string[]> = {
  iso: ['.iso', '.img'],
  vztmpl: ['.tar.gz', '.tar.xz', '.tar.zst', '.tar.bz2'],
  import: ['.ova', '.qcow2', '.raw', '.vmdk'],
};
export const CONTENT_NOUN: Record<UploadContent, string> = { iso: 'ISO image', vztmpl: 'container template', import: 'import file' };

/** Like Proxmox: the last path part, anything outside [A-Za-z0-9_.-] becomes '_'. */
export const normalizeName = (name: string) => (name.split(/[\\/]/).pop() ?? '').trim().replace(/[^A-Za-z0-9_.-]/g, '_');

/** An error sentence, or '' when the (normalized) name fits the content type. */
export const nameProblem = (content: UploadContent, raw: string): string => {
  const name = normalizeName(raw);
  if (!name || name.startsWith('.')) return 'Give the file a name.';
  if (name.length > 255) return 'The file name is longer than 255 characters.';
  const ext = EXTENSIONS[content].find((e) => name.toLowerCase().endsWith(e));
  if (!ext) return `A ${CONTENT_NOUN[content]} must end in ${EXTENSIONS[content].join(', ')}.`;
  if (name.length === ext.length) return 'Give the file a name before the extension.';
  return '';
};

export const CHECKSUM_LEN: Record<string, number> = { md5: 32, sha1: 40, sha224: 56, sha256: 64, sha384: 96, sha512: 128 };

export const checksumProblem = (alg: string, sum: string): string => {
  const s = sum.trim();
  if (!alg && !s) return '';
  if (!alg || !s) return 'Give both the checksum and its algorithm, or neither.';
  if (!/^[0-9a-fA-F]+$/.test(s) || s.length !== CHECKSUM_LEN[alg]) return `A ${alg} checksum is ${CHECKSUM_LEN[alg]} hexadecimal characters.`;
  return '';
};

export const urlProblem = (url: string): string => {
  const u = url.trim();
  if (!u) return 'Give the URL to download from.';
  if (/\s/.test(u)) return "The URL can't contain spaces.";
  try {
    const p = new URL(u);
    if (p.protocol !== 'http:' && p.protocol !== 'https:') return 'Only http:// and https:// URLs can be downloaded.';
    if (!p.hostname) return 'The URL has no host name.';
  } catch {
    return "That isn't a valid URL.";
  }
  return '';
};

export const fileNameFromUrl = (url: string) => {
  try { return normalizeName(decodeURIComponent(new URL(url).pathname.split('/').pop() ?? '')); } catch { return ''; }
};

export { api };
