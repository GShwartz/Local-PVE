/*
 * Create LXC Container: the form's state, its checks and the request bodies. Pure (no React, no I/O).
 * The rules mirror backend/Modules/services/lxc_create_payload.py, which checks everything again.
 */
import { SSH_KEY } from '../CreateVMModal/UnattendedCard';

export type Ipv4Mode = 'dhcp' | 'static' | 'none';
export type Ipv6Mode = 'auto' | 'dhcp' | 'static' | 'none';

export interface LxcNicState {
  key: number;          // React key only
  bridge: string;
  ipv4: Ipv4Mode;
  ipv4Cidr: string;
  gateway: string;
  ipv6: Ipv6Mode;
  ipv6Cidr: string;
  gateway6: string;
  vlan: string;         // '' = untagged
  firewall: boolean;
}

export interface LxcFormState {
  hostname: string;
  count: number;
  node: string;
  template: string;     // volid
  cores: number;
  memory: number;       // MiB
  swap: number;         // MiB
  storage: string;
  diskSize: number;     // GB
  nics: LxcNicState[];
  unprivileged: boolean;
  nesting: boolean;
  keyctl: boolean;
  password: string;
  sshKeys: string;
  nameserver: string;
  searchdomain: string;
  start: boolean;
  onboot: boolean;
}

/** Same limits as the backend's LIMITS. */
export const LIMITS = {
  cores: [1, 128], memory: [64, 1_048_576], swap: [0, 1_048_576], diskSize: [1, 16_384], nics: [1, 8], count: [1, 20],
  password: [8, 128],
} as const;

export const HOSTNAME_PATTERN = '[A-Za-z0-9](?:[A-Za-z0-9\\-]{0,61}[A-Za-z0-9])?';
const HOSTNAME = new RegExp(`^${HOSTNAME_PATTERN}$`);
const DOMAIN = /^(?=.{1,253}$)[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*$/;

let nicKey = 0;
export const newNic = (bridge = 'vmbr0'): LxcNicState => ({
  key: ++nicKey, bridge, ipv4: 'dhcp', ipv4Cidr: '', gateway: '', ipv6: 'auto', ipv6Cidr: '', gateway6: '', vlan: '', firewall: true,
});

export const initialLxcState = (node: string): LxcFormState => ({
  hostname: '', count: 1, node, template: '', cores: 1, memory: 512, swap: 512, storage: '', diskSize: 8,
  nics: [newNic()], unprivileged: true, nesting: true, keyctl: false, password: '', sshKeys: '',
  nameserver: '', searchdomain: '', start: true, onboot: false,
});

/** The hostnames the form will create: base, or base-1 … base-N. */
export const hostnames = (s: Pick<LxcFormState, 'hostname' | 'count'>): string[] =>
  s.count > 1 ? Array.from({ length: s.count }, (_, i) => `${s.hostname}-${i + 1}`) : [s.hostname];

// ── IP helpers (enough for the form; the backend uses Python's ipaddress) ──

const ipv4ToInt = (ip: string): number | null => {
  const m = /^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/.exec(ip.trim());
  if (!m) return null;
  const parts = m.slice(1).map(Number);
  if (parts.some((p, i) => p > 255 || (m[i + 1].length > 1 && m[i + 1].startsWith('0')))) return null;
  return ((parts[0] << 24) >>> 0) + (parts[1] << 16) + (parts[2] << 8) + parts[3];
};

const isIpv6 = (ip: string): boolean => {
  const v = ip.trim();
  if (!/^[0-9A-Fa-f:.]+$/.test(v) || !v.includes(':')) return false;
  try {
    // The URL parser validates IPv6 literals (and normalizes them).
    return new URL(`http://[${v}]/`).hostname.length > 2;
  } catch {
    return false;
  }
};

export const isIp = (ip: string) => ipv4ToInt(ip) !== null || isIpv6(ip);

/** Problem with a static IPv4 address + optional gateway, or null. */
export const ipv4Problem = (cidr: string, gw: string): { cidr?: string; gw?: string } => {
  const [addr, prefixText, extra] = cidr.trim().split('/');
  if (!cidr.trim()) return { cidr: 'Give the address with its prefix, e.g. 10.0.0.50/24.' };
  if (prefixText === undefined || extra !== undefined) return { cidr: 'Add the prefix length, e.g. 10.0.0.50/24.' };
  const ip = ipv4ToInt(addr);
  const prefix = /^\d{1,2}$/.test(prefixText) ? Number(prefixText) : -1;
  if (ip === null || prefix < 0 || prefix > 32) return { cidr: 'Not a valid IPv4 address with a prefix, e.g. 10.0.0.50/24.' };
  const mask = prefix === 0 ? 0 : ((0xffffffff << (32 - prefix)) >>> 0);
  const net = (ip & mask) >>> 0;
  const bcast = (net | (~mask >>> 0)) >>> 0;
  if (prefix < 31 && (ip === net || ip === bcast)) return { cidr: 'That is the network or broadcast address of the subnet.' };
  if (!gw.trim()) return {};
  const g = ipv4ToInt(gw);
  if (g === null) return { gw: 'Not a valid IPv4 address.' };
  if (g === ip) return { gw: "The gateway can't be the container's own address." };
  if (((g & mask) >>> 0) !== net) return { gw: `The gateway is outside ${cidr.trim()}.` };
  return {};
};

export const ipv6Problem = (cidr: string, gw: string): { cidr?: string; gw?: string } => {
  const [addr, prefixText, extra] = cidr.trim().split('/');
  if (!cidr.trim()) return { cidr: 'Give the address with its prefix, e.g. fd00::50/64.' };
  const prefix = /^\d{1,3}$/.test(prefixText ?? '') ? Number(prefixText) : -1;
  if (extra !== undefined || prefix < 0 || prefix > 128 || !isIpv6(addr)) {
    return { cidr: 'Not a valid IPv6 address with a prefix, e.g. fd00::50/64.' };
  }
  if (gw.trim() && !isIpv6(gw)) return { gw: 'Not a valid IPv6 address.' };
  return {};  // the subnet check is left to the backend
};

// ── Problems per field ──

export type NicProblems = Partial<Record<'bridge' | 'ipv4Cidr' | 'gateway' | 'ipv6Cidr' | 'gateway6' | 'vlan', string>>;

export interface LxcProblems {
  hostname?: string;
  count?: string;
  template?: string;
  storage?: string;
  password?: string;
  sshKeys?: string;
  nameserver?: string;
  searchdomain?: string;
  keyctl?: string;
  nics: NicProblems[];
}

export const sshKeyLines = (text: string) => text.split('\n').map((k) => k.trim()).filter(Boolean);

export const lxcProblems = (s: LxcFormState): LxcProblems => {
  const p: LxcProblems = { nics: [] };
  const longest = s.count > 1 ? `${s.hostname}-${s.count}` : s.hostname;
  if (!s.hostname) p.hostname = 'Give the container a hostname.';
  else if (!HOSTNAME.test(s.hostname)) p.hostname = "Letters, digits and '-' (not first or last), no dots.";
  else if (longest.length > 63) p.hostname = `Too long with the number added (${longest.length} of 63 characters).`;
  if (!Number.isInteger(s.count) || s.count < LIMITS.count[0] || s.count > LIMITS.count[1]) p.count = 'From 1 to 20.';
  if (!s.template) p.template = 'Pick a template.';
  if (!s.storage) p.storage = 'Pick a storage for the root disk.';

  const keys = sshKeyLines(s.sshKeys);
  if (keys.some((k) => !SSH_KEY.test(k))) p.sshKeys = 'One OpenSSH public key per line (ssh-ed25519 AAAA… you@host).';
  if (s.password && (s.password.length < LIMITS.password[0] || s.password.length > LIMITS.password[1])) {
    p.password = `${LIMITS.password[0]} to ${LIMITS.password[1]} characters.`;
  } else if (s.password && /[\x00-\x1f\x7f]/.test(s.password)) {
    p.password = 'No line breaks or control characters.';
  } else if (!s.password && keys.length === 0) {
    p.password = 'Set a root password or an SSH key, or nobody can sign in to the container.';
  }
  if (s.keyctl && !s.unprivileged) p.keyctl = 'keyctl is only for unprivileged containers.';

  const dns = s.nameserver.replace(/,/g, ' ').split(/\s+/).filter(Boolean);
  if (dns.length > 3) p.nameserver = 'At most 3 servers.';
  else if (dns.some((d) => !isIp(d))) p.nameserver = 'IP addresses only, separated by spaces.';
  if (s.searchdomain.trim() && !DOMAIN.test(s.searchdomain.trim())) p.searchdomain = 'Not a valid domain, e.g. home.lab.';

  s.nics.forEach((n, i) => {
    const np: NicProblems = {};
    if (!/^[A-Za-z][A-Za-z0-9_.-]{0,14}$/.test(n.bridge)) np.bridge = 'Pick a bridge.';
    if (n.ipv4 === 'static') {
      const v = ipv4Problem(n.ipv4Cidr, n.gateway);
      if (v.cidr) np.ipv4Cidr = v.cidr;
      if (v.gw) np.gateway = v.gw;
      if (!v.cidr && s.count > 1) np.ipv4Cidr = 'A static address fits one container only: set Qty to 1 or use DHCP.';
    }
    if (n.ipv6 === 'static') {
      const v = ipv6Problem(n.ipv6Cidr, n.gateway6);
      if (v.cidr) np.ipv6Cidr = v.cidr;
      if (v.gw) np.gateway6 = v.gw;
      if (!v.cidr && s.count > 1) np.ipv6Cidr = 'A static address fits one container only: set Qty to 1 or use auto/DHCP.';
    }
    if (n.vlan.trim() && !(/^\d+$/.test(n.vlan.trim()) && +n.vlan >= 1 && +n.vlan <= 4094)) np.vlan = 'From 1 to 4094, or empty.';
    p.nics[i] = np;
  });
  return p;
};

export const hasProblems = (p: LxcProblems) =>
  Object.entries(p).some(([k, v]) => (k === 'nics' ? (v as NicProblems[]).some((n) => Object.keys(n).length > 0) : !!v));

// ── Request bodies ──

export interface LxcCreateBody {
  hostname: string;
  template: string;
  cores: number;
  memory: number;
  swap: number;
  storage: string;
  disk_size: number;
  nics: {
    bridge: string; ipv4: Ipv4Mode; ipv4_cidr?: string; gateway?: string;
    ipv6: Ipv6Mode; ipv6_cidr?: string; gateway6?: string; vlan?: number; firewall: boolean;
  }[];
  unprivileged: boolean;
  nesting: boolean;
  keyctl: boolean;
  password?: string;
  ssh_keys?: string;
  nameserver?: string;
  searchdomain?: string;
  start: boolean;
  onboot: boolean;
}

/** One request body per container (the backend creates one per call). */
export const toBodies = (s: LxcFormState): LxcCreateBody[] => {
  const keys = sshKeyLines(s.sshKeys);
  const dns = s.nameserver.replace(/,/g, ' ').split(/\s+/).filter(Boolean).join(' ');
  const common: Omit<LxcCreateBody, 'hostname'> = {
    template: s.template, cores: s.cores, memory: s.memory, swap: s.swap, storage: s.storage, disk_size: s.diskSize,
    nics: s.nics.map((n) => ({
      bridge: n.bridge, firewall: n.firewall,
      ipv4: n.ipv4, ...(n.ipv4 === 'static' ? { ipv4_cidr: n.ipv4Cidr.trim(), ...(n.gateway.trim() ? { gateway: n.gateway.trim() } : {}) } : {}),
      ipv6: n.ipv6, ...(n.ipv6 === 'static' ? { ipv6_cidr: n.ipv6Cidr.trim(), ...(n.gateway6.trim() ? { gateway6: n.gateway6.trim() } : {}) } : {}),
      ...(n.vlan.trim() ? { vlan: Number(n.vlan) } : {}),
    })),
    unprivileged: s.unprivileged, nesting: s.nesting, keyctl: s.unprivileged && s.keyctl,
    ...(s.password ? { password: s.password } : {}),
    ...(keys.length ? { ssh_keys: keys.join('\n') } : {}),
    ...(dns ? { nameserver: dns } : {}),
    ...(s.searchdomain.trim() ? { searchdomain: s.searchdomain.trim() } : {}),
    start: s.start, onboot: s.onboot,
  };
  return hostnames(s).map((hostname) => ({ hostname, ...common }));
};

/** "1.5 GiB" from bytes. */
export const formatBytes = (n?: number | null) => {
  if (n === undefined || n === null || !Number.isFinite(n)) return '';
  const units = ['B', 'KiB', 'MiB', 'GiB', 'TiB'];
  let v = n;
  let u = 0;
  while (v >= 1024 && u < units.length - 1) { v /= 1024; u += 1; }
  return `${v >= 10 || u === 0 ? Math.round(v) : v.toFixed(1)} ${units[u]}`;
};
