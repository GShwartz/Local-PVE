import { useSyncExternalStore } from 'react';

/**
 * Which Datacenter / PVE Management view is open (the sidebar's two drop-downs, 2026-12-06).
 * App shows the 'pveadmin' page; this store says which area, node, storage or zone it shows, so
 * App.tsx needs no extra state. The last view and the chosen node survive a reload (localStorage).
 */
export type AdminArea =
  | 'dc-storage' | 'dc-backup' | 'dc-acme' | 'dc-permissions'
  | 'node-updates' | 'node-network' | 'node-storage' | 'node-disks' | 'node-ceph' | 'node-tasks';

export interface AdminView {
  area: AdminArea;
  /** Node areas: the node. */
  node?: string;
  /** node-storage: the storage id (local, local-lvm, vms…). */
  storage?: string;
  /** node-network: the SDN zone ('localnetwork' = the node's own bridges). */
  zone?: string;
  /** The page's sub-tab: dc-permissions (users, tokens, groups, pools, roles, acl), node-disks, node-storage, node-ceph. */
  tab?: string;
}

const VIEW_KEY = 'lpve-pve-admin-view';
const NODE_KEY = 'lpve-pve-node';

const AREAS: AdminArea[] = ['dc-storage', 'dc-backup', 'dc-acme', 'dc-permissions', 'node-updates', 'node-network',
  'node-storage', 'node-disks', 'node-ceph', 'node-tasks'];

const load = (): AdminView => {
  try {
    const v = JSON.parse(localStorage.getItem(VIEW_KEY) || 'null');
    if (v && AREAS.includes(v.area)) return v;
  } catch { /* ignore */ }
  return { area: 'dc-storage' };
};

let view: AdminView = load();
let node: string | null = localStorage.getItem(NODE_KEY);
const listeners = new Set<() => void>();
const emit = () => listeners.forEach((l) => l());
const subscribe = (l: () => void) => { listeners.add(l); return () => { listeners.delete(l); }; };

export const getAdminView = () => view;

export const setAdminView = (next: AdminView) => {
  view = next;
  try { localStorage.setItem(VIEW_KEY, JSON.stringify(next)); } catch { /* ignore */ }
  if (next.node && next.node !== node) setSelectedNode(next.node);
  emit();
};

/** The view's sub-tab, kept in the store so the sidebar and a reload remember it. */
export const setAdminTab = (tab: string) => setAdminView({ ...view, tab });

export const useAdminView = () => useSyncExternalStore(subscribe, () => view);

export const getSelectedNode = () => node;

export const setSelectedNode = (n: string) => {
  node = n;
  try { localStorage.setItem(NODE_KEY, n); } catch { /* ignore */ }
  emit();
};

export const useSelectedNode = () => useSyncExternalStore(subscribe, () => node);

/** Same view (for aria-current in the sidebar). */
export const sameView = (a: AdminView, b: AdminView) =>
  a.area === b.area && (a.node ?? '') === (b.node ?? '') && (a.storage ?? '') === (b.storage ?? '')
  && (a.zone ?? '') === (b.zone ?? '');
