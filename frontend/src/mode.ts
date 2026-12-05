// Login mode: what the session is for, picked on the login page.
//   pve   - Proxmox VE management: VMs, firewall, Create VM... Agent features are hidden.
//   agent - Agent management: the agents only. Nothing fetches Proxmox data (VM list, nodes...).
//   admin - everything (needs the admin role; the backend refuses it for anyone else).
// The mode only decides what the UI shows and fetches. Roles still decide what a user may do.
import { useSyncExternalStore } from 'react';

export type LoginMode = 'pve' | 'agent' | 'admin';
export type ModeRole = 'admin' | 'operator' | 'viewer';

/** The session's mode, and the login page's preselected choice (kept after logout). */
export const MODE_KEY = 'lpve-mode';

export const LOGIN_MODES: { id: LoginMode; label: string; short: string; description: string }[] = [
  { id: 'pve', label: 'PVE management', short: 'PVE', description: 'Virtual machines, firewall and Proxmox settings.' },
  { id: 'agent', label: 'Agent management', short: 'Agents', description: 'Machine agents only. Proxmox data isn’t loaded.' },
  { id: 'admin', label: 'Admin', short: 'Admin', description: 'Sees everything. Needs an administrator account.' },
];

export const isLoginMode = (v: unknown): v is LoginMode => v === 'pve' || v === 'agent' || v === 'admin';

/** Admin mode needs the admin role; anyone else falls back to PVE management. */
export const modeFor = (mode: LoginMode | null | undefined, role: ModeRole | undefined): LoginMode => {
  if (mode === 'admin') return role === 'admin' ? 'admin' : 'pve';
  if (mode === 'pve' || mode === 'agent') return mode;
  return role === 'admin' ? 'admin' : 'pve'; // no mode stored (a session from before modes)
};

export const showsPve = (mode: LoginMode) => mode !== 'agent';
export const showsAgents = (mode: LoginMode) => mode !== 'pve';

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
  return modeFor(stored, role);
};
