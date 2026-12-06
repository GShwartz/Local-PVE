import { useCallback, useRef, useState } from 'react';
import { useQuery, useQueryClient, type QueryKey } from '@tanstack/react-query';
import api from '../../api';

/**
 * Shared data layer for the Datacenter / PVE Management pages. Every backend route is under /pve/*
 * (reads: any role, Proxmox decides; writes: admins only). Query keys start with 'pve-admin'.
 */

export type AddAlert = (message: string, type: string) => void;

export interface PveStorageSummary {
  storage: string;
  type?: string;
  content: string[];
  active: boolean;
  enabled: boolean;
  shared: boolean;
  used_fraction?: number | null;
  total?: number | null;
  used?: number | null;
}

export interface PveOverview {
  datacenter: { name: string; cluster: boolean; quorate: boolean; version?: string | null };
  nodes: { node: string; status?: string; cpu?: number; maxcpu?: number; mem?: number; maxmem?: number; uptime?: number }[];
  storages: Record<string, PveStorageSummary[]>;
  zones: Record<string, { zone: string; type?: string; status?: string }[]>;
  can: { sys_audit: boolean; sys_modify: boolean };
}

export const OVERVIEW_KEY = ['pve-admin', 'overview'] as const;

/** Nodes, storages and zones for the sidebar and the pages (refreshed every minute). */
export const useOverview = (enabled = true) =>
  useQuery({
    queryKey: OVERVIEW_KEY,
    queryFn: async () => (await api.get<PveOverview>('/pve/overview')).data,
    staleTime: 30_000,
    refetchInterval: 60_000,
    enabled,
  });

/** The backend's error text (FastAPI `detail`, a string or {message}), else the HTTP error. */
export const errorText = (err: unknown): string => {
  const e = err as any;
  const d = e?.response?.data?.detail;
  if (typeof d === 'string') return d;
  if (d && typeof d === 'object' && typeof d.message === 'string') return d.message;
  if (Array.isArray(d)) return d.map((x: any) => x?.msg ?? String(x)).join('; ');
  return e?.message || 'Unknown error';
};

export const statusOf = (err: unknown): number | undefined => (err as any)?.response?.status;

/**
 * A read under /pve/*. `path` is relative to the API base ('/pve/nodes/pve/disks'). Doesn't retry a 403
 * (the account's privileges) or a 404.
 */
export function usePveQuery<T>(key: QueryKey, path: string | null, opts: { refetchInterval?: number | false; params?: Record<string, unknown>; staleTime?: number } = {}) {
  return useQuery({
    queryKey: ['pve-admin', ...(key as unknown[])],
    queryFn: async () => (await api.get<T>(path as string, { params: opts.params })).data,
    enabled: !!path,
    refetchInterval: opts.refetchInterval,
    staleTime: opts.staleTime ?? 5_000,
    retry: (n, err) => ![401, 403, 404].includes(statusOf(err) ?? 0) && n < 2,
  });
}

export interface TaskStatus { status?: string; exitstatus?: string; type?: string; upid?: string }

/** Poll a Proxmox task (GET /task/{node}/{upid}) until it stops. Resolves on OK, throws with the exit status otherwise. */
export const waitForTask = async (node: string, upid: string, opts: { intervalMs?: number; timeoutMs?: number; signal?: AbortSignal } = {}) => {
  const interval = opts.intervalMs ?? 1000;
  const deadline = Date.now() + (opts.timeoutMs ?? 30 * 60_000);
  for (;;) {
    if (opts.signal?.aborted) throw new Error('Stopped waiting for the task');
    const { data } = await api.get<TaskStatus>(`/task/${encodeURIComponent(node)}/${encodeURIComponent(upid)}`);
    if (data?.status === 'stopped') {
      if (data.exitstatus === 'OK' || data.exitstatus?.startsWith('WARNINGS')) return data;
      throw new Error(`The task failed: ${data.exitstatus || 'unknown error'}`);
    }
    if (Date.now() > deadline) throw new Error('The task is still running; see Task History');
    await new Promise((r) => setTimeout(r, interval));
  }
};

/** A UPID in a write's answer: a string, or {upid}. */
export const upidOf = (data: unknown): string | null => {
  if (typeof data === 'string' && data.startsWith('UPID:')) return data;
  const u = (data as any)?.upid;
  return typeof u === 'string' && u.startsWith('UPID:') ? u : null;
};

/** The node a task runs on: UPID:<node>:… */
export const upidNode = (upid: string): string | null => {
  const p = upid.split(':');
  return p.length > 2 && p[0] === 'UPID' ? p[1] : null;
};

/**
 * Run admin writes with one busy id at a time per control. `run(id, fn, {success, invalidate, node})`:
 * awaits fn(); if it returns a UPID (or {upid}) it waits for the task (on `node`, else the UPID's node); then invalidates
 * the keys (prefixed with 'pve-admin'), reports success/failure through addAlert, and clears busy.
 * Returns true on success.
 */
export const usePveAction = (addAlert: AddAlert) => {
  const qc = useQueryClient();
  const [busy, setBusy] = useState<Set<string>>(new Set());
  const busyRef = useRef(busy);
  busyRef.current = busy;

  const run = useCallback(async (
    id: string,
    fn: () => Promise<unknown>,
    o: { success?: string; failure?: string; invalidate?: QueryKey[]; node?: string; quiet?: boolean } = {},
  ): Promise<boolean> => {
    if (busyRef.current.has(id)) return false;
    setBusy((s) => new Set(s).add(id));
    try {
      const res = await fn();
      const data = (res as any)?.data ?? res;
      const upid = upidOf(data);
      const node = o.node ?? (upid ? upidNode(upid) : null);
      if (upid && node) await waitForTask(node, upid);
      await Promise.all((o.invalidate ?? []).map((k) => qc.invalidateQueries({ queryKey: ['pve-admin', ...(k as unknown[])] })));
      if (o.success && !o.quiet) addAlert(o.success, 'success');
      return true;
    } catch (err) {
      addAlert(`${o.failure ?? 'Failed'}: ${errorText(err)}`, 'error');
      return false;
    } finally {
      setBusy((s) => { const n = new Set(s); n.delete(id); return n; });
    }
  }, [addAlert, qc]);

  return { run, busy: (id: string) => busy.has(id), anyBusy: busy.size > 0 };
};

export const enc = encodeURIComponent;
