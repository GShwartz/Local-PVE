// LXC containers on the dashboard: the backend calls (backend/Modules/routes/lxc.py, services/lxc_pure.py).
import { useEffect, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import api from '../../api';
import { errorText as errText, getDockerDeploy, type DockerDeploy } from '../Layout/CreateLXCModal/lxcApi';
export { errorText, waitForTask, type DockerDeploy } from '../Layout/CreateLXCModal/lxcApi';
export { formatBytes } from '../Layout/CreateLXCModal/lxcForm';

export interface Container {
  vmid: number;
  name: string;
  node: string;
  status: 'running' | 'stopped' | string;
  lock: string | null;
  template: boolean;
  cpus: number;
  cpu: number;        // 0..1 of `cpus`
  mem: number;        // bytes
  maxmem: number;
  swap: number;
  maxswap: number;
  disk: number;
  maxdisk: number;
  uptime: number;     // seconds
  ostype: string;
  os: string;
  unprivileged: boolean;
  onboot: boolean;
  tags: string[];
  ips: string[];
  ips6: string[];
}

export interface ContainerNet {
  key: string;
  name: string;
  bridge: string;
  hwaddr: string;
  ip: string;
  gw: string;
  ip6: string;
  gw6: string;
  tag: number | null;
  firewall: boolean;
  rate: string | null;
}

export interface ContainerDisk {
  key: string;
  volume: string;
  storage: string;
  size: number | null;
  mountpoint: string;
}

export interface ContainerDetails {
  hostname: string;
  ostype: string;
  os: string;
  arch: string;
  cores: number | null;
  cpulimit: number | null;
  memory: number;   // MiB
  swap: number;     // MiB
  disks: ContainerDisk[];
  nets: ContainerNet[];
  unprivileged: boolean;
  features: Record<string, boolean>;
  onboot: boolean;
  startup: string | null;
  nameserver: string | null;
  searchdomain: string | null;
  description: string;
  tags: string[];
  lock: string | null;
  template: boolean;
}

export interface ContainerSnapshot {
  name: string;
  description: string;
  snaptime: number | null;
  parent: string | null;
}

export type PowerAction = 'start' | 'shutdown' | 'stop' | 'reboot';

const n = (node: string) => encodeURIComponent(node);

export const containersKey = (node: string) => ['lxc', 'list', node] as const;
export const detailsKey = (node: string, vmid: number) => ['lxc', 'config', node, vmid] as const;
export const snapshotsKey = (node: string, vmid: number) => ['lxc', 'snapshots', node, vmid] as const;

export const useContainers = (node: string, enabled = true) =>
  useQuery({
    queryKey: containersKey(node),
    queryFn: async () => {
      const { data } = await api.get<Container[]>(`/lxc/${n(node)}`);
      // An old backend (no list route yet) or a proxy page: an error box, not a crashed dashboard.
      if (!Array.isArray(data)) throw new Error('The backend did not send a container list (restart it to load the new routes).');
      return data;
    },
    enabled: enabled && !!node,
    refetchInterval: 3000,
  });

export const useContainerDetails = (node: string, vmid: number) =>
  useQuery({
    queryKey: detailsKey(node, vmid),
    queryFn: async () => (await api.get<ContainerDetails>(`/lxc/${n(node)}/${vmid}/config`)).data,
    staleTime: 10_000,
  });

export const useContainerSnapshots = (node: string, vmid: number) =>
  useQuery({
    queryKey: snapshotsKey(node, vmid),
    queryFn: async () => (await api.get<ContainerSnapshot[]>(`/lxc/${n(node)}/${vmid}/snapshots`)).data,
  });

export const powerAction = async (node: string, vmid: number, action: PowerAction): Promise<string> =>
  (await api.post<{ upid: string }>(`/lxc/${n(node)}/${vmid}/${action}`)).data.upid;

export const removeContainer = async (node: string, vmid: number): Promise<string> =>
  (await api.delete<{ upid: string }>(`/lxc/${n(node)}/${vmid}`)).data.upid;

export const createSnapshot = async (node: string, vmid: number, name: string, description: string): Promise<string> =>
  (await api.post<{ upid: string }>(`/lxc/${n(node)}/${vmid}/snapshot`, { name, description })).data.upid;

export const revertSnapshot = async (node: string, vmid: number, name: string): Promise<string> =>
  (await api.post<{ upid: string }>(`/lxc/${n(node)}/${vmid}/snapshot/${encodeURIComponent(name)}/revert`)).data.upid;

export const deleteSnapshot = async (node: string, vmid: number, name: string): Promise<string> =>
  (await api.delete<{ upid: string }>(`/lxc/${n(node)}/${vmid}/snapshot/${encodeURIComponent(name)}`)).data.upid;

/** "3 d 4 h", "2 h 5 min", "45 s". */
export const formatUptime = (s: number): string => {
  if (!s || s < 0) return '—';
  const d = Math.floor(s / 86400);
  const h = Math.floor((s % 86400) / 3600);
  const m = Math.floor((s % 3600) / 60);
  if (d) return `${d} d ${h} h`;
  if (h) return `${h} h ${m} min`;
  if (m) return `${m} min`;
  return `${Math.floor(s)} s`;
};

/** Open the container's console in its own tab (ConsolePage with kind=lxc, see main.tsx). */
export function openContainerConsole(node: string, vmid: number, name?: string) {
  const params = new URLSearchParams({ console: String(vmid), node, kind: 'lxc' });
  if (name) params.set('name', name);
  window.open(`${window.location.origin}/?${params}`, `lpve-ct-console-${node}-${vmid}`);
}

export interface DockerDeployState {
  deploy: DockerDeploy | null | undefined;   // undefined while loading, null when there is none (or not ours)
  lines: { seq: number; text: string }[];
  error: string | null;
}

/** The container's Dockerfile deploy (Create LXC → Docker app), followed while it runs. Lines are fetched
 *  incrementally (?since=) and the last 2000 kept. */
export function useDockerDeploy(node: string, vmid: number): DockerDeployState {
  const [state, setState] = useState<DockerDeployState>({ deploy: undefined, lines: [], error: null });
  useEffect(() => {
    let stopped = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let since = 0;
    let id: string | null = null;
    let lines: DockerDeployState['lines'] = [];
    const tick = async () => {
      try {
        const d = await getDockerDeploy(node, vmid, since);
        if (stopped) return;
        if (!d) {
          setState({ deploy: null, lines: [], error: null });
          return;
        }
        if (d.id !== id) {   // a newer deploy for this container: start its log over
          id = d.id;
          lines = [];
        }
        lines = [...lines, ...d.lines].slice(-2000);
        since = d.last_seq;
        setState({ deploy: d, lines, error: null });
        if (d.status === 'running') timer = setTimeout(tick, 2500);
      } catch (e) {
        if (stopped) return;
        setState((old) => ({ ...old, error: errText(e) }));
        timer = setTimeout(tick, 5000);
      }
    };
    void tick();
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, [node, vmid]);
  return state;
}
