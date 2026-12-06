import api from '../../../../api';
import { enc } from '../../pveAdminApi';

/** Task History types and calls (backend: Modules/routes/pve_tasks.py). */

export type TaskState = 'running' | 'ok' | 'warning' | 'error' | 'unknown';

export interface TaskRow {
  upid: string;
  node: string;
  type: string;
  id: string;
  user: string;
  starttime: number | null;
  endtime: number | null;
  duration: number | null;
  state: TaskState;
  status: string | null;
  description: string;
  vmid: number | null;
  kind: 'vm' | 'ct' | null;
}

export interface TaskPage {
  tasks: TaskRow[];
  start: number;
  limit: number;
  total: number | null;
  has_more: boolean;
  running: number;
}

export interface TaskStatusInfo {
  upid: string;
  node: string;
  type: string;
  id: string;
  user: string;
  starttime: number | null;
  pid: number | null;
  running: boolean;
  state: TaskState;
  exitstatus: string | null;
  description: string;
}

export interface LogLine { n: number; t: string }
export interface LogChunk { lines: LogLine[]; start: number; total: number | null }

export interface TaskFilters {
  type: string;
  user: string;
  vmid: string;
  show: 'all' | 'errors' | 'running';
  limit: number;
}

export const DEFAULT_FILTERS: TaskFilters = { type: '', user: '', vmid: '', show: 'all', limit: 50 };

/** Query params for GET /pve/nodes/{node}/tasks (empty fields left out). */
export const filterParams = (f: TaskFilters, start: number): Record<string, unknown> => {
  const p: Record<string, unknown> = { start, limit: f.limit };
  if (f.type.trim()) p.type = f.type.trim();
  if (f.user.trim()) p.user = f.user.trim();
  if (f.vmid.trim()) p.vmid = f.vmid.trim();
  if (f.show === 'errors') p.errors = true;
  if (f.show === 'running') p.running = true;
  return p;
};

export const taskPath = (node: string, upid: string) => `/pve/nodes/${enc(node)}/tasks/${enc(upid)}`;

export const fetchLog = async (node: string, upid: string, start: number | null, limit: number) =>
  (await api.get<LogChunk>(`${taskPath(node, upid)}/log`, { params: start == null ? { limit } : { start, limit } })).data;

export const stopTask = (node: string, upid: string) => api.delete(taskPath(node, upid));

/** Common Proxmox task types for the Type filter's suggestions. */
export const COMMON_TYPES: [string, string][] = [
  ['qmstart', 'VM start'], ['qmstop', 'VM stop'], ['qmshutdown', 'VM shutdown'], ['qmreboot', 'VM reboot'],
  ['qmcreate', 'VM create'], ['qmclone', 'VM clone'], ['qmdestroy', 'VM destroy'], ['qmsnapshot', 'VM snapshot'],
  ['qmrollback', 'VM rollback'], ['qmmigrate', 'VM migrate'], ['vzstart', 'CT start'], ['vzstop', 'CT stop'],
  ['vzshutdown', 'CT shutdown'], ['vzcreate', 'CT create'], ['vzdestroy', 'CT destroy'], ['vzdump', 'Backup'],
  ['qmrestore', 'VM restore'], ['vzrestore', 'CT restore'], ['aptupdate', 'Update package database'],
  ['vncproxy', 'Console'], ['download', 'Download'], ['imgdel', 'Erase data'], ['imgcopy', 'Copy data'],
  ['srvrestart', 'Restart service'], ['startall', 'Start all'], ['stopall', 'Stop all'],
  ['cephcreateosd', 'Create Ceph OSD'], ['cephcreatepool', 'Create Ceph pool'], ['acmenewcert', 'Order certificate'],
];
