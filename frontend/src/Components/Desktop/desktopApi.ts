/*
 * Remote Desktop REST client and vocabulary (docs/REMOTE_DESKTOP_DESIGN.md §16.2, §16.5.2).
 * Every call goes through the shared axios `api`, which adds the current ticket + csrf_token.
 */
import api from '../../api';

// ── Targets ──

export type DesktopTarget =
  | { kind: 'agent'; agentId: string; name?: string }
  | { kind: 'vm'; node: string; vmid: number; name?: string };

/** The REST body form of a target. */
export const targetBody = (t: DesktopTarget) =>
  t.kind === 'agent' ? { kind: 'agent' as const, agent_id: t.agentId } : { kind: 'vm' as const, node: t.node, vmid: t.vmid };

// ── Shapes ──

export interface RdpSessionInfo {
  id: number;
  user: string;
  state: 'active' | 'disconnected' | 'other';
  protocol: 'console' | 'rdp' | 'other';
  client_name: string | null;
  client_addr: string | null;
  locked: boolean | null;
  ours: boolean;
}

/** `rdp.status` (agent 2.6.0, §16.4.3). */
export interface RdpStatusFull {
  enabled: boolean;
  nla: boolean | null;
  port: number;
  firewall_enabled: boolean | null;
  rdp_users: string[];
  current_user: string | null;
  current_user_allowed: boolean | null;
  edition: string | null;
  installation_type: string | null;
  build: string | null;
  can_host: boolean;
  listening: boolean;
  sessions: RdpSessionInfo[];
}

export type DesktopRoute = 'agent' | 'direct' | 'console';
export type ConsoleReason = 'vm_not_running' | 'no_rdp' | 'home_edition';
export type Verdict =
  | 'ok' | 'rdp_disabled' | 'session_active' | 'in_use' | 'confirm_needed' | 'home_edition' | 'not_supported'
  | 'agent_offline' | 'rdp_not_listening' | 'no_route'
  // Direct path (VM without an agent): someone is signed in, or the list can't be read. Replaces §16's
  // `confirm_needed` / "Connect anyway" (the user's decision 2026-12-05): refused, no override.
  | 'users_signed_in';

export interface InUse { session_id: string; by: string; since: string; state: string }
export interface SignedInUser { user: string; domain?: string | null; login_time?: number | string | null }
export interface CertPin { sha256: string; subject: string | null; first_seen: string; trusted_by: string | null }

export interface Preflight {
  route: DesktopRoute;
  console_reason: ConsoleReason | null;
  target: { kind: 'agent' | 'vm'; key: string; name: string; agent_id?: string; node?: string; vmid?: number; hostname?: string };
  agent: { id: string; name: string; online: boolean; version: string; os_name: string; capable: boolean } | null;
  rdp: RdpStatusFull | null;
  blocking: RdpSessionInfo[];
  in_use: InUse | null;
  direct: { ips: string[]; host: string | null; port: number; signed_in: SignedInUser[] | null } | null;
  cert: CertPin | null;
  can_enable_rdp: boolean;
  verdict: Verdict;
}

export interface CreatedSession {
  session_id: string;
  token: string;
  ws_url: string;
  expires_in: number;
  route: DesktopRoute;
  target: Preflight['target'];
  preflight: Preflight;
}

export type SessionState = 'created' | 'connecting' | 'live' | 'closed';

export interface SessionRecord {
  session_id: string;
  state: SessionState;
  reason: CloseReason | null;
  message: string | null;
  route: DesktopRoute;
  target: Preflight['target'];
  created_by: string;
  created_at: string;
  connected_at: string | null;
  ended_at: string | null;
  bytes_to_target: number;
  bytes_from_target: number;
  rdp_user: string | null;
  cert: { pinned_sha256: string | null; presented_sha256: string | null } | null;
  sessions: RdpSessionInfo[] | null;
}

// ── Close reasons (§16.2): one text each ──

export type CloseReason =
  | 'viewer_closed' | 'target_closed' | 'taken_over' | 'idle' | 'max_duration' | 'agent_offline' | 'revoked'
  | 'expired' | 'token_rejected' | 'cert_mismatch' | 'session_active' | 'unreachable' | 'tunnel_failed'
  | 'tls_failed' | 'negotiation_failed' | 'failed';

const REASON_TEXT: Record<CloseReason, string> = {
  viewer_closed: 'Disconnected.',
  target_closed: 'The remote session ended.',
  taken_over: 'Another admin took over this session.',
  idle: 'Closed after 30 minutes without input.',
  max_duration: 'Closed after 8 hours.',
  agent_offline: 'The agent went offline.',
  revoked: 'Your sign-in ended or is no longer an admin.',
  expired: 'The connection attempt expired. Try again.',
  token_rejected: 'The connection attempt expired. Try again.',
  cert_mismatch: "The machine's certificate has changed.",
  session_active: 'Someone is using the machine.',
  unreachable: "Remote Desktop isn't reachable on the machine.",
  tunnel_failed: "The agent couldn't open the tunnel",
  tls_failed: 'The secure connection to the machine failed.',
  negotiation_failed: 'The machine refused the security settings (NLA/TLS).',
  failed: 'The connection failed',
};

export const isCloseReason = (v: unknown): v is CloseReason => typeof v === 'string' && v in REASON_TEXT;

/** The text for a close reason; `tunnel_failed` and `failed` carry the backend's message. */
export const reasonText = (reason: CloseReason, message?: string | null) => {
  if (reason === 'tunnel_failed' || reason === 'failed') {
    return message ? `${REASON_TEXT[reason]}: ${message}` : `${REASON_TEXT[reason]}.`;
  }
  return REASON_TEXT[reason];
};

/** Error codes from §16.2's REST table that are a pre-flight verdict (the card explains them). */
export const VERDICT_CODES: ReadonlySet<string> = new Set<Verdict>([
  'rdp_disabled', 'session_active', 'in_use', 'confirm_needed', 'home_edition', 'not_supported', 'agent_offline',
  'rdp_not_listening', 'no_route', 'users_signed_in',
]);

// ── Errors ──

export interface DesktopApiError {
  status: number | null;
  code: string | null;
  message: string;
  detail: Record<string, unknown> | null;
}

const CODE_TEXT: Record<string, string> = {
  bad_ticket: 'Your sign-in has ended. Sign in to Local-PVE again, then reload this tab.',
  not_admin: 'Remote Desktop is for admins.',
  needs_proxmox: 'Remote Desktop to a VM needs a Proxmox sign-in (not an agents-only session).',
  bad_host: "That address isn't one of the VM's addresses.",
  plain_http_public: 'Remote Desktop over plain HTTP is only allowed from a private network.',
  too_many_sessions: 'You already have 3 remote desktops open. Close one first.',
  cert_not_observed: "That certificate wasn't just seen by the gateway. Connect again, then trust it.",
};

/** Read the `{detail: {code, message, …}}` body of a /desktop/* error (or a network failure). */
export const desktopError = (err: unknown): DesktopApiError => {
  const e = err as { response?: { status?: number; data?: { detail?: unknown } }; message?: string };
  if (!e?.response) {
    return { status: null, code: null, message: "Can't reach the Local-PVE backend.", detail: null };
  }
  const status = e.response.status ?? null;
  const d = e.response.data?.detail;
  if (d && typeof d === 'object') {
    const detail = d as Record<string, unknown>;
    const code = typeof detail.code === 'string' ? detail.code : null;
    const msg = typeof detail.message === 'string' ? detail.message : '';
    return { status, code, message: (code && CODE_TEXT[code]) || msg || `Request failed (${status}).`, detail };
  }
  return { status, code: null, message: typeof d === 'string' ? d : `Request failed (${status}).`, detail: null };
};

// ── Calls ──

export const getPreflight = async (t: DesktopTarget): Promise<Preflight> => {
  const params = t.kind === 'agent'
    ? { kind: 'agent', agent_id: t.agentId }
    : { kind: 'vm', node: t.node, vmid: t.vmid };
  const { data } = await api.get<Preflight>('/desktop/preflight', { params });
  return data;
};

export const createSession = async (
  t: DesktopTarget, opts: { takeover: boolean; ackUnknownSessions: boolean },
): Promise<CreatedSession> => {
  const { data } = await api.post<CreatedSession>('/desktop/sessions', {
    target: targetBody(t),
    takeover: opts.takeover,
    ack_unknown_sessions: opts.ackUnknownSessions,
  });
  return data;
};

export const getSession = async (id: string): Promise<SessionRecord> => {
  const { data } = await api.get<SessionRecord>(`/desktop/sessions/${encodeURIComponent(id)}`);
  return data;
};

export const heartbeat = async (id: string): Promise<{ state: SessionState; reason: CloseReason | null }> => {
  const { data } = await api.post(`/desktop/sessions/${encodeURIComponent(id)}/heartbeat`);
  return data;
};

export const closeSession = async (id: string, reason: 'viewer_closed' | 'idle') => {
  await api.delete(`/desktop/sessions/${encodeURIComponent(id)}`, { params: { reason } });
};

export const enableRdp = async (agentId: string): Promise<RdpStatusFull> => {
  const { data } = await api.post<RdpStatusFull>('/desktop/enable-rdp', { agent_id: agentId });
  return data;
};

export const trustPin = async (targetKey: string, sha256: string): Promise<CertPin & { target_key: string }> => {
  const { data } = await api.post('/desktop/pins', { target_key: targetKey, sha256 });
  return data;
};

// ── Display helpers ──

/** "<user> is active at the console" / "<user> is connected over RDP from <client> (<addr>)" (+ " (locked)"). */
export const sessionLine = (s: RdpSessionInfo) => {
  const where = s.protocol === 'console'
    ? `${s.user} is active at the console`
    : s.protocol === 'rdp'
      ? `${s.user} is connected over RDP from ${s.client_name ?? 'an unknown client'}${s.client_addr ? ` (${s.client_addr})` : ''}`
      : `${s.user} is active`;
  return s.locked ? `${where} (locked)` : where;
};

/** A SHA-256 hex fingerprint as colon-separated byte pairs. */
export const formatFingerprint = (hex: string) => (hex.toLowerCase().match(/.{1,2}/g) ?? []).join(':');

/** True when `ws_url` is plain `ws:` to a host other than localhost / 127.0.0.1 / [::1]. */
export const isPlainRemote = (wsUrl: string | null | undefined) => {
  if (!wsUrl) return false;
  try {
    const u = new URL(wsUrl);
    return u.protocol === 'ws:' && !['localhost', '127.0.0.1', '[::1]'].includes(u.hostname);
  } catch {
    return false;
  }
};
