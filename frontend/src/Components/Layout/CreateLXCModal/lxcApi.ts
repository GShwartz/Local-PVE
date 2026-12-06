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

export const createContainer = async (node: string, body: LxcCreateBody): Promise<{ upid: string; vmid: number; deploy_id?: string }> =>
  (await api.post<{ upid: string; vmid: number; deploy_id?: string }>(`/lxc/${encodeURIComponent(node)}`, body)).data;

/** A Dockerfile deploy (GET /lxc/{node}/{vmid}/docker; services/lxc_docker_runner.py). */
export interface DockerDeploy {
  id: string;
  node: string;
  vmid: number;
  hostname: string;
  status: 'running' | 'ok' | 'failed' | 'cancelled';
  step: string;
  step_label: string;
  error: string | null;
  ip: string | null;
  runtime: 'docker' | 'podman';
  runtime_label: string;
  image: string;
  name: string;
  ports: string[];          // "8080:80/tcp"
  restart: string;
  started_at: string;
  ended_at: string | null;
  requested_by: string | null;
  lines: { seq: number; text: string }[];
  last_seq: number;
}

/** The container's latest deploy and its log lines after `since`; null when there is none (404) or it isn't ours (403). */
export const getDockerDeploy = async (node: string, vmid: number, since = 0): Promise<DockerDeploy | null> => {
  try {
    const { data } = await api.get<DockerDeploy>(`/lxc/${encodeURIComponent(node)}/${vmid}/docker`, { params: { since } });
    // An older backend (no such route) or a proxy page answers something else: treat it as "no deploy".
    return data && typeof data === 'object' && typeof data.id === 'string' && Array.isArray(data.lines) ? data : null;
  } catch (e: any) {
    if (e?.response?.status === 404 || e?.response?.status === 403) return null;
    throw e;
  }
};

/** Follow a deploy until it ends (the log lines are dropped; the expanded row's Docker card shows them). */
export const waitForDeploy = async (node: string, vmid: number, intervalMs = 3000): Promise<DockerDeploy> => {
  let since = 0;
  for (;;) {
    const d = await getDockerDeploy(node, vmid, since);
    if (!d) throw new Error('The backend no longer knows this deploy (was it restarted?).');
    since = d.last_seq;
    if (d.status !== 'running') return d;
    await new Promise((r) => setTimeout(r, intervalMs));
  }
};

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
