import api from '../../api';

/*
 * Agents API (docs/AGENTS_DESIGN.md §3.3 and §4.3). Every UI route takes the usual ticket and
 * csrf_token query params, which the shared axios instance adds.
 *
 * Reads (the list, one agent, job status) are open to every role; actions, renames, tokens and
 * removal are admin-only on the backend too.
 */

// ── Types ─────────────────────────────────────────────────────────────────────

export type AgentOs = 'windows' | 'linux' | 'macos'; // macos: agent 2.7.0

export interface AgentVmLink {
  node: string;
  vmid: number;
  name: string;
  /** How the backend linked it: a NIC MAC, or (fallback) the guest agent's IPv4s. */
  match?: 'mac' | 'ip';
}

/** The agent's last `hello` frame (§3.1), returned by GET /agents/{id} as `info`. */
export interface AgentHello {
  agent_version?: string;
  os?: AgentOs;
  os_name?: string;
  os_version?: string;
  hostname?: string;
  fqdn?: string;
  current_user?: string | null;
  users?: string[];
  boot_time?: string | null;
  macs?: string[];
  ips?: string[];
  capabilities?: string[];
}

export interface Agent {
  id: string;
  name: string;
  hostname: string;
  os: AgentOs;
  os_name: string;
  os_version: string;
  agent_version: string;
  online: boolean;
  last_seen: string | null;
  connected_since: string | null;
  current_user: string | null;
  boot_time: string | null;
  ips: string[];
  macs: string[];
  capabilities: string[];
  enabled: boolean;
  /** How the agent is installed: the single exe, or the Python package (installer scripts). */
  packaging?: 'exe' | 'source';
  vm: AgentVmLink | null;
  /** Hypervisor judged from the MAC vendor prefix ('VMware', 'Proxmox', 'Hyper-V', …), null for none. */
  virt?: string | null;
}

export interface AgentDetail extends Agent {
  info?: AgentHello | null;
}

export type JobStatus = 'running' | 'ok' | 'error' | 'cancelled' | 'timeout';

export interface JobError {
  code: string;
  message: string;
}

export interface JobOutput {
  seq: number;
  stream: 'stdout' | 'stderr' | 'progress';
  data: string;
}

export interface ActionStart<R = unknown> {
  job_id: string;
  status: JobStatus;
  result?: R;
  error?: JobError;
}

export interface AgentJob<R = unknown> {
  job_id: string;
  action: string;
  status: JobStatus;
  output: JobOutput[];
  result?: R;
  error?: JobError;
  started_at: string;
  ended_at?: string | null;
  truncated?: boolean;
}

// Action results (§3.3)

export interface SysinfoResult {
  hostname: string;
  os_name: string;
  os_version: string;
  kernel?: string;
  arch?: string;
  cpu?: { model?: string; cores?: number; threads?: number; percent?: number };
  memory?: { total: number; used: number; percent: number };
  disks?: { mount: string; fs?: string; total: number; used: number; percent: number }[];
  boot_time?: string;
  uptime_s?: number;
  users?: { name: string; terminal?: string | null; host?: string | null; started?: string | null }[];
  ips?: string[];
  macs?: string[];
  /** Windows: the raw `systeminfo` text. */
  raw?: string;
}

export interface ProcessInfo {
  pid: number;
  name: string;
  user: string | null;
  cpu_percent: number | null;
  memory_rss: number | null;
  status: string | null;
  cmdline: string | null;
}

export interface ShellResult {
  exit_code: number | null;
  timed_out: boolean;
  duration_s: number;
}

export interface WinUpdate {
  id: string;
  title: string;
  kb: string | null;
  severity: string | null;
  size: number | null;
  is_downloaded: boolean;
  reboot_required: boolean;
}

export interface WinUpdateStatus {
  pending: WinUpdate[];
  reboot_pending: boolean;
  last_search: string | null;
  last_install: string | null;
}

export interface WinUpdateRunResult {
  installed: string[];
  failed: string[];
  reboot_required: boolean;
}

/** A signed-in Windows session from `rdp.status` (agent 2.6.0; design §16.4.3). */
export interface RdpSession {
  id: number;
  user: string;
  state: 'active' | 'disconnected' | 'other';
  protocol: 'console' | 'rdp' | 'other';
  client_name: string | null;
  client_addr: string | null;
  locked: boolean | null;
  ours: boolean;
}

export interface RdpStatus {
  enabled: boolean;
  nla: boolean;
  port: number;
  firewall_enabled: boolean;
  rdp_users: string[];
  current_user: string | null;
  current_user_allowed: boolean;
  // Agent 2.6.0 and later (older agents leave these out).
  edition?: string | null;
  installation_type?: string | null;
  build?: string | null;
  can_host?: boolean;
  listening?: boolean;
  sessions?: RdpSession[];
}

export type StartupLocation = 'HKLM_Run' | 'HKCU_Run' | 'HKLM_Run32' | 'Startup_User' | 'Startup_Common';

export interface StartupItem {
  id: string;
  name: string;
  command: string;
  location: StartupLocation | string;
  user?: string | null;
  enabled: boolean;
}

export interface ScreenshotResult {
  mime: string;
  data_b64: string;
  width: number;
  height: number;
}

export interface EnrollmentToken {
  id: string;
  note: string | null;
  created_by: string | null;
  created_at: string;
  expires_at: string | null;
  max_uses: number;
  uses: number;
  revoked: boolean;
  /** Not revoked, not expired, not used up (computed by the backend). */
  active?: boolean;
}

/** The create reply: the token itself is in here once and never again. */
export interface CreatedEnrollmentToken extends EnrollmentToken {
  token: string;
}

export interface InstallInfo {
  server_url_hint: string;
  /** The literal in the commands that stands for the token (backend: "<TOKEN>"). */
  token_placeholder?: string;
  windows_command: string;
  linux_command: string;
  /** install-macos.sh (backend with macOS support; older backends don't send it). */
  macos_command?: string;
  /** The single-exe build (no Python on the machine): download URL, a PowerShell one-liner, and the
   *  arguments for running the downloaded exe by hand. `windows_exe` is null until the server has a build. */
  windows_exe_command?: string;
  windows_exe_url?: string;
  windows_exe_args?: string;
  windows_exe?: { version: string; sha256: string; size: number; built_at?: string | null } | null;
}

// ── Query keys ────────────────────────────────────────────────────────────────

export const agentsKey = ['agents'] as const;
export const agentKey = (id: string) => ['agent', id] as const;
/** Cached result of a read-type action (processes.list, rdp.status, …) for one agent. */
export const agentActionKey = (id: string, action: string) => ['agent-action', id, action] as const;
export const tokensKey = ['agent-enrollment-tokens'] as const;
export const installInfoKey = ['agent-install-info'] as const;

// ── Calls ─────────────────────────────────────────────────────────────────────

export const fetchAgents = async (): Promise<Agent[]> =>
  (await api.get<{ agents: Agent[] }>('/agents')).data.agents ?? [];

export const fetchAgent = async (id: string): Promise<AgentDetail> =>
  (await api.get<AgentDetail>(`/agents/${encodeURIComponent(id)}`)).data;

export const patchAgent = (id: string, changes: { name?: string; enabled?: boolean }) =>
  api.patch<Agent>(`/agents/${encodeURIComponent(id)}`, changes);

export const deleteAgent = (id: string) => api.delete(`/agents/${encodeURIComponent(id)}`);

/** POST /agents/{id}/actions: starts the job and waits up to `wait_s` (0..25) for its end. */
export const startAction = async <R = unknown>(
  id: string, action: string, params: Record<string, unknown> = {}, waitS = 0,
): Promise<ActionStart<R>> =>
  (await api.post<ActionStart<R>>(`/agents/${encodeURIComponent(id)}/actions`, {
    action, params, wait_s: Math.max(0, Math.min(25, Math.round(waitS))),
  })).data;

export const fetchJob = async <R = unknown>(id: string, jobId: string, since: number): Promise<AgentJob<R>> =>
  (await api.get<AgentJob<R>>(`/agents/${encodeURIComponent(id)}/jobs/${encodeURIComponent(jobId)}`, {
    params: { since },
  })).data;

export const cancelJob = (id: string, jobId: string) =>
  api.post(`/agents/${encodeURIComponent(id)}/jobs/${encodeURIComponent(jobId)}/cancel`);

export const fetchTokens = async (): Promise<EnrollmentToken[]> => {
  const { data } = await api.get<EnrollmentToken[] | { tokens: EnrollmentToken[] }>('/agents/enrollment-tokens');
  return Array.isArray(data) ? data : data.tokens ?? [];
};

export const createToken = async (body: { note?: string; expires_hours?: number; max_uses?: number }) =>
  (await api.post<CreatedEnrollmentToken>('/agents/enrollment-tokens', body)).data;

export const revokeToken = (tokenId: string) =>
  api.delete(`/agents/enrollment-tokens/${encodeURIComponent(tokenId)}`);

export const fetchInstallInfo = async (): Promise<InstallInfo> =>
  (await api.get<InstallInfo>('/agents/install-info')).data;

// ── Phase 1: file transfer, scripts, config ───────────────────────────────────

export interface FsEntry {
  name: string;
  is_dir: boolean;
  size: number;
  mtime: string;
}

export interface UploadedFile {
  transfer_id: string;
  name: string;
  size: number;
  sha256: string;
  url: string;
}

export interface TransferMeta {
  transfer_id: string;
  name: string;
  size: number;
  sha256: string;
}

export type Interpreter = 'powershell' | 'cmd' | 'bash' | 'sh' | 'python';

export interface ScreenshotWatcherConfig {
  enabled: boolean;
  thresholds_s: number[];
  active_delay_s: number;
  min_interval_s: number;
  dir: string;
}

/** Terminal history recorder (§16): read shell history files every interval_s and ship the new lines. */
export interface HistoryRecorderConfig {
  enabled: boolean;
  interval_s: number;
}

export interface AgentConfig {
  screenshot_watcher?: ScreenshotWatcherConfig;
  history_recorder?: HistoryRecorderConfig;
}

export interface HistoryRow {
  id: number;
  user: string | null;
  shell: string;
  source: string | null;
  command: string;
  seq: number | null;
  executed_at: string | null;
  recorded_at: string | null;
  created_at: string | null;
}

export const agentHistoryKey = (id: string) => ['agent-history', id] as const;

/** Admin-only (GET /agents/{id}/history). Newest first; since_id for incremental polling. */
export const getAgentHistory = async (id: string, sinceId = 0, limit = 200): Promise<HistoryRow[]> =>
  (await api.get<{ items: HistoryRow[] }>(`/agents/${encodeURIComponent(id)}/history`,
    { params: { since_id: sinceId, limit } })).data.items ?? [];

/** Upload a file the UI will stage for an fs.write / script.run; returns the url the agent downloads from. */
export const uploadAgentFile = async (id: string, file: File | Blob, filename?: string): Promise<UploadedFile> => {
  const form = new FormData();
  form.append('file', file, filename ?? (file as File).name ?? 'file');
  return (await api.post<UploadedFile>(`/agents/${encodeURIComponent(id)}/files`, form)).data;
};

/** Download a file an agent produced (from fs.read) and save it in the browser. */
export const downloadAgentFile = async (id: string, transferId: string, filename: string): Promise<void> => {
  const res = await api.get(`/agents/${encodeURIComponent(id)}/files/${encodeURIComponent(transferId)}`,
    { responseType: 'blob' });
  const url = URL.createObjectURL(res.data as Blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
};

export const getAgentConfig = async (id: string): Promise<AgentConfig> =>
  (await api.get<{ config: AgentConfig }>(`/agents/${encodeURIComponent(id)}/config`)).data.config ?? {};

export const putAgentConfig = async (id: string, config: AgentConfig): Promise<AgentConfig> =>
  (await api.put<{ config: AgentConfig }>(`/agents/${encodeURIComponent(id)}/config`, { config })).data.config ?? {};

export const agentConfigKey = (id: string) => ['agent-config', id] as const;

// ── Running an action to its end ──────────────────────────────────────────────

const POLL_MS = 1000;
const FIRST_POLL_MS = 400;

const sleep = (ms: number, signal?: AbortSignal) =>
  new Promise<void>((resolve, reject) => {
    if (signal?.aborted) { reject(new DOMException('Aborted', 'AbortError')); return; }
    const t = window.setTimeout(() => { signal?.removeEventListener('abort', onAbort); resolve(); }, ms);
    const onAbort = () => { window.clearTimeout(t); reject(new DOMException('Aborted', 'AbortError')); };
    signal?.addEventListener('abort', onAbort, { once: true });
  });

export interface RunOptions {
  /** How long the POST waits for the result (short actions end in one call). Default 10. */
  waitS?: number;
  /** Receives new output lines as they arrive. When set, the job is always polled for its output. */
  onOutput?: (lines: JobOutput[]) => void;
  /** Called once the job id is known (so the caller can cancel it). */
  onStart?: (jobId: string) => void;
  /** Stops polling (it does not cancel the job on the agent). */
  signal?: AbortSignal;
}

export interface FinishedJob<R = unknown> {
  job_id: string;
  status: JobStatus;
  result?: R;
  error?: JobError;
  truncated?: boolean;
}

/**
 * Start an action and poll its job until it ends. Resolves with the final state, whatever it is;
 * rejects only on HTTP errors (offline agent 409, not supported 400, not admin 403, …) or abort.
 */
export const runAction = async <R = unknown>(
  id: string, action: string, params: Record<string, unknown> = {}, opts: RunOptions = {},
): Promise<FinishedJob<R>> => {
  const { waitS = 10, onOutput, onStart, signal } = opts;
  const start = await startAction<R>(id, action, params, onOutput ? 0 : waitS);
  onStart?.(start.job_id);
  if (start.status !== 'running' && !onOutput) return start;

  let since = 0;
  for (let first = true; ; first = false) {
    // Already ended (output wanted): fetch at once. Else a short first wait, then once a second.
    if (!first || start.status === 'running') await sleep(first ? FIRST_POLL_MS : POLL_MS, signal);
    const job = await fetchJob<R>(id, start.job_id, since);
    const fresh = (job.output ?? []).filter((o) => o.seq > since);
    if (fresh.length) {
      since = Math.max(since, ...fresh.map((o) => o.seq));
      onOutput?.(fresh);
    }
    if (job.status !== 'running') {
      return { job_id: job.job_id, status: job.status, result: job.result, error: job.error, truncated: job.truncated };
    }
  }
};

/** An action that ended without `ok`, as an Error (for react-query). */
export class AgentActionError extends Error {
  code: string;
  status: JobStatus;
  constructor(job: FinishedJob) {
    super(jobErrorText(job));
    this.code = job.error?.code ?? job.status;
    this.status = job.status;
  }
}

/** Run an action and return its result, or throw an AgentActionError. */
export const runActionResult = async <R>(
  id: string, action: string, params: Record<string, unknown> = {}, opts: RunOptions = {},
): Promise<R> => {
  const job = await runAction<R>(id, action, params, opts);
  if (job.status !== 'ok') throw new AgentActionError(job);
  return job.result as R;
};

// ── Messages ──────────────────────────────────────────────────────────────────

const CODE_TEXT: Record<string, string> = {
  no_user_session: 'No one is signed in on this machine, so there is no desktop session to use.',
  not_supported: 'This machine does not support that action.',
  not_installed: 'The program is not installed on this machine.',
  timeout: 'The agent did not finish in time.',
  cancelled: 'Cancelled.',
  unknown_action: 'This agent version does not know that action.',
};

export const jobErrorText = (job: { status: JobStatus; error?: JobError }) => {
  if (job.status === 'timeout') return CODE_TEXT.timeout;
  if (job.status === 'cancelled') return CODE_TEXT.cancelled;
  const code = job.error?.code ?? '';
  const known = CODE_TEXT[code];
  const msg = job.error?.message?.trim();
  if (known && msg && !known.includes(msg)) return `${known} (${msg})`;
  return known ?? msg ?? 'The action failed.';
};

/** A readable message for an HTTP error or an AgentActionError. */
export const agentErrorText = (err: unknown): string => {
  if (err instanceof AgentActionError) return err.message;
  const e = err as { response?: { status?: number; data?: { detail?: unknown } }; message?: string };
  const status = e?.response?.status;
  const detail = e?.response?.data?.detail;
  const text = typeof detail === 'string' ? detail : undefined;
  if (status === 409) return text ?? 'The agent is offline.';
  if (status === 403) return text ?? 'Only admins can do that.';
  if (status === 404) return text ?? 'The agent no longer exists.';
  return text ?? e?.message ?? 'Request failed.';
};
