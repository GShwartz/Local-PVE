import api from '../../api';

/*
 * Integrations → Portainer tools host (backend/Modules/routes/integrations.py).
 * The backend runs backend/helpers/tools-host/bootstrap.sh on a host over SSH or through a Linux agent and keeps
 * the live log; this page starts runs, follows their log and lists the hosts it set up. Logins and SSH secrets
 * go to the backend once per run and are never stored.
 */

export type ToolId = 'dns' | 'acme' | 'silo' | 'ansible' | 'harbor';
export type LoginTool = 'portainer' | 'silo' | 'ansible' | 'harbor';
export type RunMode = 'deploy' | 'dry_run' | 'remove';
export type RunStatus = 'running' | 'ok' | 'failed' | 'cancelled';

export interface ToolsHostSettings {
  host_ip: string;
  domain: string;
  lan: string;
  forwarders: string;
  pve_ip: string;
  records: { ip: string; name: string }[];
  components: ToolId[];
  state_dir: string;
  portainer_port: number;
  portainer_bind_ip: string;
  portainer_tag: string;
  ca_name: string;
  ca_port: number;
  cert_lifetime: string;
  silo_api_port: number;
  silo_console_port: number;
  /** Harbor's Trivy vulnerability scanner (only used when Harbor is deployed). */
  harbor_trivy: boolean;
  install_docker: boolean;
  install_deps: boolean;
}

export interface SshAccess {
  kind: 'ssh';
  host: string;
  port: number;
  username: string;
  password?: string;
  private_key?: string;
  passphrase?: string;
  sudo_password?: string;
}
export interface AgentAccess { kind: 'agent'; agent_id: string }
export type Access = SshAccess | AgentAccess;

export type PublicAccess =
  | { kind: 'ssh'; host: string; port: number; username: string; auth: 'password' | 'key' }
  | { kind: 'agent'; agent_id: string; agent_name: string | null };

export interface HostLink { id: string; label: string; url: string }

export interface ToolsHostInfo {
  host_ip?: string;
  domain?: string;
  lan?: string;
  pve_ip?: string;
  state_dir?: string;
  done?: ToolId[];
  portainer_url?: string;
  ports?: { portainer: number | null; ca: number | null; silo_api: number | null; silo_console: number | null; harbor?: number | null };
  ca_fingerprint?: string;
  users?: Partial<Record<LoginTool, string>>;
  ansible_ssh_pubkey?: string;
  purged?: boolean;
  links: HostLink[];
  has_ca_root: boolean;
}

export interface LastRun {
  run_id: string;
  mode: RunMode;
  status: RunStatus;
  exit_code: number | null;
  error: string | null;
  by: string | null;
  started_at: string;
  ended_at: string | null;
}

export interface Deployment {
  id: string;
  host: string;
  state_dir: string;
  status: 'deployed' | 'failed' | 'removed';
  info: ToolsHostInfo;
  access: PublicAccess | null;
  settings: Partial<ToolsHostSettings> | null;
  last_run: LastRun | null;
  updated_at: string | null;
  updated_by: string | null;
  running_run: string | null;
}

export interface RunSummary {
  id: string;
  mode: RunMode;
  status: RunStatus;
  target: PublicAccess;
  deployment_id: string | null;
  components: ToolId[] | null;
  host_ip: string | null;
  purge: boolean;
  requested_by: string | null;
  started_at: string;
  ended_at: string | null;
  exit_code: number | null;
  error: string | null;
}

export interface RunResult extends Omit<ToolsHostInfo, 'ansible_ssh_pubkey'> {
  kind: RunMode;
  components: ToolId[];
  bootstrapped: boolean;
}

export interface RunDetail extends RunSummary {
  lines: { seq: number; text: string }[];
  seq: number;
  truncated: boolean;
  result: RunResult | null;
  ssh_pubkey: string | null;
}

export interface ToolsHostPage {
  bundle: { ok: true; sha256: string; size: number; files: number } | { ok: false; error: string };
  ssh_available: boolean;
  defaults: ToolsHostSettings;
  components: { id: ToolId; label: string; needs: ToolId[] }[];
  logins: { id: LoginTool; label: string; min_password: number }[];
  gitea_reserved: string[];
  deployments: Deployment[];
  db_error: string | null;
  runs: RunSummary[];
  can_run: boolean;
}

export interface StartRun {
  mode: RunMode;
  access: Access;
  settings?: Partial<ToolsHostSettings>;
  logins?: Partial<Record<LoginTool, { username: string; password: string }>>;
  deployment_id?: string;
  purge?: boolean;
}

export const toolsHostKey = ['tools-host'] as const;
const BASE = '/integrations/tools-host';

export const fetchToolsHost = async (): Promise<ToolsHostPage> => (await api.get<ToolsHostPage>(BASE)).data;

export const startRun = async (body: StartRun): Promise<RunDetail> =>
  (await api.post<RunDetail>(`${BASE}/runs`, body)).data;

export const fetchRun = async (id: string, since: number): Promise<RunDetail> =>
  (await api.get<RunDetail>(`${BASE}/runs/${encodeURIComponent(id)}`, { params: { since } })).data;

export const cancelRun = (id: string) => api.post(`${BASE}/runs/${encodeURIComponent(id)}/cancel`);

export const forgetDeployment = (id: string) => api.delete(`${BASE}/deployments/${encodeURIComponent(id)}`);

/** The CA root as a file download (the request carries the ticket, so it goes through axios, not a link). */
export const downloadRootCa = async (dep: Deployment): Promise<void> => {
  const res = await api.get<Blob>(`${BASE}/deployments/${encodeURIComponent(dep.id)}/root-ca.crt`, { responseType: 'blob' });
  const url = URL.createObjectURL(res.data);
  const a = document.createElement('a');
  a.href = url;
  a.download = `${dep.info.domain || 'tools-host'}-root-ca.crt`;
  document.body.append(a);
  a.click();
  a.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
};

/** {field, message} from a 400, or a plain message. */
export const runError = (e: unknown): { field: string | null; message: string } => {
  const d = (e as { response?: { data?: { detail?: unknown }; status?: number } })?.response?.data?.detail;
  if (d && typeof d === 'object' && 'message' in d) {
    const o = d as { field?: string; message: string };
    return { field: o.field ?? null, message: o.message };
  }
  if (typeof d === 'string') return { field: null, message: d };
  return { field: null, message: (e as Error)?.message || 'The request failed' };
};

export const TOOL_LABEL: Record<ToolId | 'portainer', string> = {
  portainer: 'Portainer',
  dns: 'DNS',
  acme: 'Certificate authority',
  silo: 'Silo (S3)',
  ansible: 'Ansible',
  harbor: 'Harbor',
};

export const MODE_LABEL: Record<RunMode, string> = { deploy: 'Deploy', dry_run: 'Dry run', remove: 'Remove' };
