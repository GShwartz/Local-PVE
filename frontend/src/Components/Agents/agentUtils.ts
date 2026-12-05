import type { Agent } from './agentsApi';

/** UI role check (localStorage `role`, like the console's power controls). The backend checks too. */
export const isAdminRole = () => (localStorage.getItem('role') ?? 'admin') === 'admin';

export const hasCap = (agent: Pick<Agent, 'capabilities'>, action: string) =>
  Array.isArray(agent.capabilities) && agent.capabilities.includes(action);

export const osLabel = (agent: Pick<Agent, 'os' | 'os_name'>) =>
  agent.os_name || ({ windows: 'Windows', linux: 'Linux', macos: 'macOS' } as Record<string, string>)[agent.os ?? ''] || '—';

const UNITS = ['B', 'KB', 'MB', 'GB', 'TB'];
export const formatBytes = (n: number | null | undefined, digits = 1) => {
  if (n == null || !Number.isFinite(n)) return '—';
  let v = n;
  let u = 0;
  while (v >= 1024 && u < UNITS.length - 1) { v /= 1024; u += 1; }
  return `${v.toFixed(u === 0 ? 0 : digits)} ${UNITS[u]}`;
};

export const formatDuration = (seconds: number | null | undefined) => {
  if (seconds == null || !Number.isFinite(seconds) || seconds < 0) return '—';
  const s = Math.floor(seconds);
  const d = Math.floor(s / 86400);
  const h = Math.floor((s % 86400) / 3600);
  const m = Math.floor((s % 3600) / 60);
  if (d > 0) return `${d} d ${h} h`;
  if (h > 0) return `${h} h ${m} min`;
  if (m > 0) return `${m} min`;
  return `${s} s`;
};

const parse = (iso: string | null | undefined) => {
  if (!iso) return null;
  const t = Date.parse(iso);
  return Number.isNaN(t) ? null : t;
};

// English like the rest of the UI (the browser's locale would mix languages, e.g. Hebrew).
const rtf = typeof Intl !== 'undefined' ? new Intl.RelativeTimeFormat('en', { numeric: 'auto' }) : null;

/** "5 minutes ago", "yesterday", … */
export const formatRelative = (iso: string | null | undefined, now = Date.now()) => {
  const t = parse(iso);
  if (t == null) return 'never';
  const diff = Math.round((t - now) / 1000);
  const abs = Math.abs(diff);
  if (!rtf) return new Date(t).toLocaleString();
  if (abs < 45) return rtf.format(diff, 'second');
  if (abs < 45 * 60) return rtf.format(Math.round(diff / 60), 'minute');
  if (abs < 22 * 3600) return rtf.format(Math.round(diff / 3600), 'hour');
  if (abs < 26 * 86400) return rtf.format(Math.round(diff / 86400), 'day');
  return new Date(t).toLocaleDateString();
};

export const formatDateTime = (iso: string | null | undefined) => {
  const t = parse(iso);
  return t == null ? '—' : new Date(t).toLocaleString();
};

/** Seconds since `iso`, or null. */
export const secondsSince = (iso: string | null | undefined, now = Date.now()) => {
  const t = parse(iso);
  return t == null ? null : Math.max(0, (now - t) / 1000);
};

export const agentLabel = (a: Pick<Agent, 'name' | 'hostname'>) => a.name || a.hostname || 'agent';
