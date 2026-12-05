// Login mode: what the session is for, picked on the login page.
//   pve   - Proxmox VE management: VMs, firewall, Create VM... Agent features are hidden.
//   agent - Agent management: the agents only. Nothing fetches Proxmox data (VM list, nodes...).
//   admin - everything (needs the admin role; the backend refuses it for anyone else).
// The mode only decides what the UI shows and fetches. Roles still decide what a user may do.
//
// Agents-only sessions (signed in without a Proxmox ticket: a local agent account, or a remembered
// Proxmox login while Proxmox is unreachable) are always in Agent mode; SESSION_KEY says which kind.
// The login page preselects the mode each user last used (MODE_BY_USER_KEY), never another user's.
import { useSyncExternalStore } from 'react';

export type LoginMode = 'pve' | 'agent' | 'admin';
export type ModeRole = 'admin' | 'operator' | 'viewer';

/** The current session's mode. */
export const MODE_KEY = 'lpve-mode';
/** Kind of the current session: 'proxmox' (a real ticket), 'local' or 'offline' (agents only). */
export const SESSION_KEY = 'lpve-session';
/** { [user name, lower case]: last mode } for the login page's preselection. Kept after logout. */
export const MODE_BY_USER_KEY = 'lpve-mode-by-user';

export type SessionKind = 'proxmox' | 'local' | 'offline';

export const LOGIN_MODES: { id: LoginMode; label: string; short: string; description: string }[] = [
  { id: 'pve', label: 'PVE management', short: 'PVE', description: 'Virtual machines, firewall and Proxmox settings.' },
  { id: 'agent', label: 'Agent management', short: 'Agents', description: 'Machine agents only. Proxmox data isn’t loaded.' },
  { id: 'admin', label: 'Admin', short: 'Admin', description: 'Sees everything. Needs an administrator account.' },
];

export const isLoginMode = (v: unknown): v is LoginMode => v === 'pve' || v === 'agent' || v === 'admin';

/** Admin mode needs the admin role; anyone else falls back to PVE management. Agents-only sessions: Agent mode. */
export const modeFor = (mode: LoginMode | null | undefined, role: ModeRole | undefined, agentsOnly = false): LoginMode => {
  if (agentsOnly) return 'agent';
  if (mode === 'admin') return role === 'admin' ? 'admin' : 'pve';
  if (mode === 'pve' || mode === 'agent') return mode;
  return role === 'admin' ? 'admin' : 'pve'; // no mode stored (a session from before modes)
};

export const showsPve = (mode: LoginMode) => mode !== 'agent';
export const showsAgents = (mode: LoginMode) => mode !== 'pve';

export const sessionKind = (): SessionKind | null => {
  try {
    const v = localStorage.getItem(SESSION_KEY);
    return v === 'proxmox' || v === 'local' || v === 'offline' ? v : null;
  } catch {
    return null;
  }
};
export const isAgentsOnly = (kind: SessionKind | null = sessionKind()) => kind === 'local' || kind === 'offline';

// ── per-user mode memory (login page preselection) ──
const userKey = (name: string) => {
  const n = name.trim().toLowerCase();
  return n === 'root' ? 'root@pam' : n; // 'root' signs in as root@pam
};
const readByUser = (): Record<string, LoginMode> => {
  try {
    const v = JSON.parse(localStorage.getItem(MODE_BY_USER_KEY) ?? '{}');
    return v && typeof v === 'object' ? v : {};
  } catch {
    return {};
  }
};
/** The mode this user last used here, or null (then the login page picks PVE management). */
export const modeForUser = (name: string): LoginMode | null => {
  if (!name.trim()) return null;
  const v = readByUser()[userKey(name)];
  return isLoginMode(v) ? v : null;
};
/** Remember `mode` for each of these names (the typed one and the one the backend answered with). */
export const rememberModeFor = (names: (string | undefined)[], mode: LoginMode) => {
  const map = readByUser();
  names.forEach(n => { if (n && n.trim()) map[userKey(n)] = mode; });
  const keys = Object.keys(map);
  if (keys.length > 50) keys.slice(0, keys.length - 50).forEach(k => delete map[k]); // bounded
  try { localStorage.setItem(MODE_BY_USER_KEY, JSON.stringify(map)); } catch { /* not persisted */ }
};

const read = (): LoginMode | null => {
  try {
    const v = localStorage.getItem(MODE_KEY);
    return isLoginMode(v) ? v : null;
  } catch {
    return null;
  }
};

let current: LoginMode | null = read();
const listeners = new Set<() => void>();
const emit = () => listeners.forEach(l => l());

/** The stored mode (null if none was ever chosen). */
export const storedMode = (): LoginMode | null => current;

export const setLoginMode = (mode: LoginMode) => {
  current = mode;
  try { localStorage.setItem(MODE_KEY, mode); } catch { /* private mode: not persisted */ }
  emit();
};

// Another tab switched modes.
if (typeof window !== 'undefined') {
  window.addEventListener('storage', e => {
    if (e.key === MODE_KEY) { current = read(); emit(); }
  });
}

const subscribe = (l: () => void) => { listeners.add(l); return () => { listeners.delete(l); }; };

/** The stored mode as React state (null if none was ever chosen). */
export const useStoredMode = (): LoginMode | null => useSyncExternalStore(subscribe, storedMode, storedMode);

/**
 * The current session's mode, re-rendering on change. For a mount-point check elsewhere:
 *   {showsAgents(useLoginMode()) && <AgentsSection />}   (call the hook at the top of the component)
 */
export const useLoginMode = (): LoginMode => {
  const stored = useStoredMode();
  let role: ModeRole | undefined;
  try { role = (localStorage.getItem('role') as ModeRole | null) ?? undefined; } catch { /* ignore */ }
  return modeFor(stored, role, isAgentsOnly());
};
