// Role-based access (2026-12-05). What the signed-in user may do comes from the role, never from a choice at sign-in:
//   admin    - everything.
//   operator - the permissions an admin ticked for them in User Management (else the default operator set).
//   viewer   - read-only: may open every page but User Management and the Audit log, and press nothing that acts.
// The backend enforces the same rules (services/permissions_pure.py); this only decides what the UI offers.
// /login and /auth/me answer `permissions`; App refreshes them at start so an admin's change shows on reload.
import { useSyncExternalStore } from 'react';
import api from './api';

export type Role = 'admin' | 'operator' | 'viewer';

export type Permission =
  | 'vm.power' | 'vm.console' | 'vm.create' | 'vm.clone' | 'vm.delete' | 'vm.snapshots' | 'vm.disks'
  | 'vm.network' | 'vm.config' | 'vm.firewall' | 'vm.ssh' | 'vm.desktop'
  | 'ct.power' | 'ct.console' | 'ct.create' | 'ct.delete' | 'ct.snapshots'
  | 'agent.shell' | 'agent.files' | 'agent.screenshot' | 'agent.processes' | 'agent.power' | 'agent.updates'
  | 'agent.system' | 'agent.apps' | 'agent.message' | 'agent.network' | 'agent.desktop';

/** The catalog entry the backend sends (GET /permissions). */
export interface PermissionInfo {
  key: Permission;
  group: string;
  label: string;
  description: string;
}

export const ROLE_KEY = 'role';
export const PERMISSIONS_KEY = 'lpve-permissions';

/** Pages only admins open. Every other page is open to every role (read-only where the role can't act). */
export const ADMIN_PAGES = ['users', 'audit'] as const;

export const isRole = (v: unknown): v is Role => v === 'admin' || v === 'operator' || v === 'viewer';

interface Access {
  role: Role;
  permissions: readonly string[];
}

const read = (): Access => {
  let role: Role = 'viewer';
  let permissions: string[] = [];
  try {
    const r = localStorage.getItem(ROLE_KEY);
    if (isRole(r)) role = r;
    const p = JSON.parse(localStorage.getItem(PERMISSIONS_KEY) ?? '[]');
    if (Array.isArray(p)) permissions = p.filter((x): x is string => typeof x === 'string');
  } catch { /* private mode or bad JSON: read-only */ }
  return { role, permissions };
};

let current: Access = read();
const listeners = new Set<() => void>();
const emit = () => listeners.forEach(l => l());

export const access = (): Access => current;

/** Store what /login or /auth/me answered. */
export const setAccess = (role: unknown, permissions: unknown) => {
  const next: Access = {
    role: isRole(role) ? role : 'viewer',
    permissions: Array.isArray(permissions) ? permissions.filter((x): x is string => typeof x === 'string') : [],
  };
  try {
    localStorage.setItem(ROLE_KEY, next.role);
    localStorage.setItem(PERMISSIONS_KEY, JSON.stringify(next.permissions));
  } catch { /* not persisted */ }
  if (next.role !== current.role || next.permissions.join() !== current.permissions.join()) {
    current = next;
    emit();
  }
};

export const clearAccess = () => {
  try { localStorage.removeItem(PERMISSIONS_KEY); } catch { /* ignore */ }
  current = { role: 'viewer', permissions: [] };
  emit();
};

/** Ask the backend again (an admin may have changed this user's permissions or role). */
export const refreshAccess = async (): Promise<Access | null> => {
  try {
    const { data } = await api.get<{ role?: string; permissions?: string[] }>('/auth/me');
    if (!isRole(data?.role)) return null; // not an answer we understand: keep what sign-in stored
    setAccess(data.role, data.permissions);
    return current;
  } catch {
    return null;
  }
};

/** May the current user do this? Admins: always; viewers: never; operators: if an admin gave them the permission. */
export const can = (key: Permission, a: Access = current): boolean =>
  a.role === 'admin' || (a.role === 'operator' && a.permissions.includes(key));

export const isAdmin = (a: Access = current) => a.role === 'admin';

// Another tab signed in, out, or refreshed.
if (typeof window !== 'undefined') {
  window.addEventListener('storage', e => {
    if (e.key === ROLE_KEY || e.key === PERMISSIONS_KEY || e.key === null) {
      current = read();
      emit();
    }
  });
}

const subscribe = (l: () => void) => { listeners.add(l); return () => { listeners.delete(l); }; };

/**
 * The current user's access as React state:
 *   const { can, isAdmin } = useAccess();
 *   <button disabled={!can('vm.power')}>
 */
export const useAccess = () => {
  const a = useSyncExternalStore(subscribe, access, access);
  return {
    role: a.role,
    permissions: a.permissions,
    isAdmin: a.role === 'admin',
    isViewer: a.role === 'viewer',
    can: (key: Permission) => can(key, a),
  };
};

/** The tooltip for a control the user may not press. */
export const noPermissionTitle = (what?: string) =>
  what ? `${what}: you don't have permission. Ask an administrator.` : "You don't have permission. Ask an administrator.";
