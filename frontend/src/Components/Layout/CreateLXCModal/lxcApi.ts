// Create LXC Container: the backend calls (backend/Modules/routes/lxc.py).
import { useQuery } from '@tanstack/react-query';
import api from '../../../api';
import type { TaskStatus } from '../../../types';
import type { LxcCreateBody } from './lxcForm';

export interface LxcTemplate {
  volid: string;
  name: string;
  storage: string;
  size?: number;
  os: string | null;
  version: string | null;
  flavor: string | null;
  arch: string | null;
  label: string;
}

export interface LxcStorage {
  storage: string;
  type?: string;
  avail?: number;
  total?: number;
  active: boolean;
  shared: boolean;
}

export interface CatalogEntry {
  template: string;
  section: string;
  os: string;
  version: string;
  label: string;
  headline: string;
  description: string;
}

const STALE = 30_000;

export const templatesKey = (node: string) => ['lxc-templates', node];

export const useLxcTemplates = (node: string, enabled = true) =>
  useQuery({
    queryKey: templatesKey(node),
    queryFn: async () => (await api.get<{ templates: LxcTemplate[]; storages: LxcStorage[]; errors: string[] }>(
      `/lxc/${encodeURIComponent(node)}/templates`)).data,
    enabled: enabled && !!node,
    staleTime: STALE,
  });

export const useLxcStorages = (node: string, enabled = true) =>
  useQuery({
    queryKey: ['lxc-storages', node],
    queryFn: async () => (await api.get<{ storages: LxcStorage[] }>(`/lxc/${encodeURIComponent(node)}/storages`)).data.storages,
    enabled: enabled && !!node,
    staleTime: STALE,
  });

export const useLxcCatalog = (node: string, enabled: boolean) =>
  useQuery({
    queryKey: ['lxc-catalog', node],
    queryFn: async () => (await api.get<{ templates: CatalogEntry[]; note: string | null }>(
      `/lxc/${encodeURIComponent(node)}/catalog`)).data,
    enabled: enabled && !!node,
    staleTime: 5 * 60_000,
  });

export const downloadTemplate = async (node: string, storage: string, template: string): Promise<string> =>
  (await api.post<{ upid: string }>(`/lxc/${encodeURIComponent(node)}/catalog/download`, { storage, template })).data.upid;

export const createContainer = async (node: string, body: LxcCreateBody): Promise<{ upid: string; vmid: number }> =>
  (await api.post<{ upid: string; vmid: number }>(`/lxc/${encodeURIComponent(node)}`, body)).data;

/** Poll a Proxmox task until it stops; throws with Proxmox's exit status if it failed. */
export const waitForTask = async (node: string, upid: string, intervalMs = 1500): Promise<void> => {
  for (;;) {
    const { data: t } = await api.get<TaskStatus>(`/task/${node}/${upid}`);
    if (t.status === 'stopped') {
      if (t.exitstatus !== 'OK') throw new Error(t.exitstatus || 'task failed');
      return;
    }
    await new Promise((r) => setTimeout(r, intervalMs));
  }
};

export const errorText = (error: any): string => {
  const d = error?.response?.data?.detail;
  if (typeof d === 'string') return d;
  if (Array.isArray(d)) return d.map((x) => x?.msg).filter(Boolean).join('; ') || 'Invalid request';
  return error?.message || 'Unknown error';
};
