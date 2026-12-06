/*
 * Client-side checks for the Disks dialogs, mirroring backend/Modules/services/pve_disks_pure.py (the backend
 * checks again and has the last word). Each returns the message for setCustomValidity, or '' when fine.
 */

export const RAID_LEVELS = ['single', 'mirror', 'raid10', 'raidz', 'raidz2', 'raidz3', 'draid', 'draid2', 'draid3'] as const;
export type RaidLevel = (typeof RAID_LEVELS)[number];

export const RAID_LABELS: Record<RaidLevel, string> = {
  single: 'Single disk',
  mirror: 'Mirror',
  raid10: 'RAID10',
  raidz: 'RAIDZ',
  raidz2: 'RAIDZ2',
  raidz3: 'RAIDZ3',
  draid: 'dRAID',
  draid2: 'dRAID2',
  draid3: 'dRAID3',
};

export const RAID_MIN: Record<RaidLevel, number> = {
  single: 1, mirror: 2, raid10: 4, raidz: 3, raidz2: 4, raidz3: 5, draid: 3, draid2: 4, draid3: 5,
};

const DRAID_PARITY: Partial<Record<RaidLevel, number>> = { draid: 1, draid2: 2, draid3: 3 };

export const isDraid = (l: string) => l in DRAID_PARITY;

export const COMPRESSION = ['on', 'off', 'gzip', 'lz4', 'lzjb', 'zle', 'zstd'] as const;

const STORAGE_ID = /^[a-z][a-z0-9_.-]*[a-z0-9]$/i;
const ZFS_RESERVED = ['mirror', 'raidz', 'raidz1', 'raidz2', 'raidz3', 'draid', 'draid1', 'draid2', 'draid3',
  'spare', 'log', 'cache', 'special', 'dedup'];

export const nameProblem = (name: string, o: { zfs?: boolean; taken?: string[]; what?: string } = {}): string => {
  const n = name.trim();
  if (!n) return 'Enter a name.';
  if (n.length > 64) return 'The name is too long (at most 64 characters).';
  if (!STORAGE_ID.test(n)) {
    return "Use letters, digits, '-', '_' and '.', starting with a letter and ending with a letter or digit (at least 2 characters).";
  }
  if (o.zfs && (ZFS_RESERVED.includes(n.toLowerCase()) || /^c[0-9]/i.test(n))) return `ZFS reserves the name '${n}'. Pick another one.`;
  if (o.taken?.some((t) => t.toLowerCase() === n.toLowerCase())) return `${o.what ?? 'Something'} named '${n}' already exists.`;
  return '';
};

export const raidProblem = (level: string, count: number, draidData?: number | null, draidSpares?: number | null): string => {
  if (!(RAID_LEVELS as readonly string[]).includes(level)) return 'Pick a RAID level.';
  const l = level as RaidLevel;
  if (count < 1) return 'Pick at least one disk.';
  if (l === 'single' && count !== 1) return 'Single disk mode takes exactly one disk.';
  if (l === 'raid10' && count % 2) return 'RAID10 needs an even number of disks.';
  const parity = DRAID_PARITY[l];
  if (parity && (draidData != null || draidSpares != null)) {
    const data = draidData ?? 1;
    const spares = draidSpares ?? 0;
    if (data < 1) return 'dRAID needs at least 1 data device per group.';
    if (spares < 0) return "dRAID spares can't be negative.";
    const need = data + parity + spares;
    if (count < need) return `${RAID_LABELS[l]} with ${data} data, ${parity} parity and ${spares} spare(s) needs at least ${need} disks.`;
  }
  if (count < RAID_MIN[l]) return `${RAID_LABELS[l]} needs at least ${RAID_MIN[l]} disks.`;
  return '';
};

export const ashiftProblem = (v: string): string => {
  if (!/^\d+$/.test(v.trim())) return 'ashift must be a whole number from 9 to 16.';
  const n = Number(v);
  return n >= 9 && n <= 16 ? '' : 'ashift must be from 9 to 16 (12 = 4 KiB sectors).';
};

/** Proxmox's `used` → readable usage. */
export const usageLabel = (used: string, free?: boolean): string => {
  if (free) return 'Unused';
  if (!used) return 'No';
  if (used === 'partitions') return 'Partitions';
  return used;
};

export const healthTone = (h: string): 'green' | 'red' | 'gray' => {
  const u = (h || '').toUpperCase();
  if (u === 'OK' || u === 'PASSED') return 'green';
  if (!u || u === 'UNKNOWN') return 'gray';
  return 'red';
};

export const wearoutLabel = (w: number | string): string => {
  const n = typeof w === 'number' ? w : Number(w);
  return typeof w === 'number' || (w !== '' && Number.isFinite(n)) ? `${n}%` : 'N/A';
};

export const typeLabel = (t: string, rpm: number | null): string => {
  if (t === 'hdd' && rpm && rpm > 0) return `HDD (${rpm} rpm)`;
  const map: Record<string, string> = { hdd: 'HDD', ssd: 'SSD', nvme: 'NVMe', usb: 'USB', partition: 'Partition', unknown: 'Unknown' };
  return map[t] ?? t;
};
