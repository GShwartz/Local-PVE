import { FirewallOptions, FirewallRule, FirewallRuleInput } from '../../../../types';

/** Proxmox's defaults for a VM's firewall options (applied when the key is absent). */
export const FIREWALL_DEFAULTS: Required<Pick<FirewallOptions,
  'enable' | 'policy_in' | 'policy_out' | 'dhcp' | 'ndp' | 'radv' | 'macfilter' | 'ipfilter'>> = {
  enable: 0,
  policy_in: 'DROP',
  policy_out: 'ACCEPT',
  dhcp: 0,
  ndp: 0,
  radv: 0,
  macfilter: 1,
  ipfilter: 0,
};

export const effectiveOptions = (o: FirewallOptions) => ({ ...FIREWALL_DEFAULTS, ...o });

export const ACTIONS = ['ACCEPT', 'DROP', 'REJECT'] as const;
export const LOG_LEVELS = ['nolog', 'emerg', 'alert', 'crit', 'err', 'warning', 'notice', 'info', 'debug'] as const;
export const PROTOCOLS = ['tcp', 'udp', 'icmp', 'ipv6-icmp', 'igmp', 'gre', 'esp', 'ah', 'sctp', 'udplite', 'ospf', 'vrrp', 'l2tp'];
export const PORT_PROTOCOLS = ['tcp', 'udp', 'sctp', 'udplite'];

/*
 * Client checks, mirroring backend/Modules/services/firewall_payload.py so most mistakes show
 * next to the field before a request. The backend repeats every check.
 */
const PORT_RE = /^\d{1,5}(?::\d{1,5})?$/;
const NAME_RE = /^(?:(?:dc|guest)\/)?[A-Za-z][A-Za-z0-9_-]{0,63}$/;
const IPV4 = /^(25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)(\.(25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)){3}$/;
const IPV6 = /^[0-9a-fA-F:.]+$/; // loose: the backend parses it properly

export const checkPorts = (v: string): string | null => {
  const parts = v.replace(/\s+/g, '').split(',');
  for (const p of parts) {
    if (!PORT_RE.test(p)) return `'${p}' is not a port or a range like 8000:8080.`;
    const [a, b] = p.split(':').map(Number);
    if (a < 1 || a > 65535 || (b !== undefined && (b < 1 || b > 65535 || a > b))) return `'${p}' is out of range (1-65535).`;
  }
  return null;
};

const isIp = (s: string) => IPV4.test(s) || (s.includes(':') && IPV6.test(s));

const checkAddressItem = (s: string): boolean => {
  if (/^\+/.test(s)) return NAME_RE.test(s.slice(1));
  if (NAME_RE.test(s)) return true;
  if (s.includes('/')) {
    const [ip, bits] = s.split('/');
    const max = ip.includes(':') ? 128 : 32;
    return isIp(ip) && /^\d{1,3}$/.test(bits) && Number(bits) <= max;
  }
  if (s.includes('-')) {
    const [a, b] = s.split('-');
    return isIp(a) && isIp(b);
  }
  return isIp(s);
};

export const checkAddress = (v: string): string | null => {
  const items = v.replace(/\s+/g, '').split(',');
  if (items.some((i) => !i)) return 'Remove the empty entry.';
  if (items.length > 1 && items.some((i) => i.startsWith('+') || (NAME_RE.test(i) && !isIp(i)))) {
    return 'An alias or +ipset must stand alone.';
  }
  const bad = items.find((i) => !checkAddressItem(i));
  return bad ? `'${bad}' is not an address, CIDR, range, alias or +ipset.` : null;
};

export type RuleErrors = Partial<Record<keyof FirewallRuleInput, string>>;

const HOST_IFACE_RE = /^[A-Za-z][A-Za-z0-9_.-]{0,19}$/;

/** `hostIface`: the interface is typed (datacenter, node, security group), not a VM NIC. */
export const validateRule = (r: FirewallRuleInput, { hostIface = false } = {}): RuleErrors => {
  const e: RuleErrors = {};
  if (hostIface && r.iface && !HOST_IFACE_RE.test(r.iface)) e.iface = 'A name such as vmbr0, eno1 or net0.';
  if (r.type === 'group') {
    if (!r.action) e.action = 'Pick a security group.';
    return e;
  }
  const hasPorts = !!(r.sport?.trim() || r.dport?.trim());
  if (r.macro && (r.proto || hasPorts)) e.macro = 'A macro sets the protocol and ports.';
  if (hasPorts && !PORT_PROTOCOLS.includes(r.proto ?? '')) e.proto = 'Ports need tcp, udp, sctp or udplite.';
  if (r.sport?.trim()) { const m = checkPorts(r.sport); if (m) e.sport = m; }
  if (r.dport?.trim()) { const m = checkPorts(r.dport); if (m) e.dport = m; }
  if (r.source?.trim()) { const m = checkAddress(r.source); if (m) e.source = m; }
  if (r.dest?.trim()) { const m = checkAddress(r.dest); if (m) e.dest = m; }
  if ((r.comment?.length ?? 0) > 256) e.comment = 'At most 256 characters.';
  return e;
};

export const ruleToInput = (r: FirewallRule): FirewallRuleInput => ({
  type: r.type,
  action: r.action,
  enable: !!r.enable,
  macro: r.macro ?? '',
  proto: r.proto ?? '',
  sport: r.sport ?? '',
  dport: r.dport ?? '',
  source: r.source ?? '',
  dest: r.dest ?? '',
  iface: r.iface ?? '',
  log: r.log ?? '',
  comment: r.comment ?? '',
  icmp_type: r['icmp-type'] ?? '',
});

export const emptyRule = (): FirewallRuleInput => ({
  type: 'in', action: 'ACCEPT', enable: true,
  macro: '', proto: '', sport: '', dport: '', source: '', dest: '', iface: '', log: '', comment: '', icmp_type: '',
});

/**
 * Stable React keys for rules. Proxmox rules have no id, only a position that changes on every
 * move, so key by content (plus a counter for identical rules). Moving a rule then moves its
 * <tr> instead of re-creating every row, and focus stays on the Up/Down button that was pressed.
 */
export const ruleKeys = (rules: FirewallRule[]): string[] => {
  const seen = new Map<string, number>();
  return rules.map((r) => {
    const sig = [r.type, r.action, r.macro, r.proto, r.sport, r.dport, r.source, r.dest, r.iface, r.log, r.comment, r['icmp-type']]
      .map((v) => v ?? '').join('|');
    const n = seen.get(sig) ?? 0;
    seen.set(sig, n + 1);
    return `${sig}#${n}`;
  });
};

/** True when an inbound ACCEPT rule (or any security group, which may hold one) exists and is on. */
export const hasInboundAccept = (rules: FirewallRule[]) =>
  rules.some((r) => r.enable && ((r.type === 'in' && r.action === 'ACCEPT') || r.type === 'group'));

export const errorMessage = (err: any, fallback = 'Request failed') =>
  err?.response?.data?.detail || err?.message || fallback;
