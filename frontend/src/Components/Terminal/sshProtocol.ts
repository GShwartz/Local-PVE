import { API_BASE } from '../../api';

/*
 * Remote SSH relay protocol (docs/AGENTS_DESIGN.md §4.4).
 *
 * Client → server, text frames:
 *   { type: "connect", username, password? | private_key? (+ passphrase?), host?, port?, cols, rows }  (first frame)
 *   { type: "data", data }   { type: "resize", cols, rows }
 * Server → client:
 *   binary frames = terminal bytes (UTF-8)
 *   text frames   = { type: "status", state: "connecting|connected|closed", host, fingerprint? }
 *                   { type: "error", code: "auth_failed|unreachable|host_key|timeout|failed|no_ip", message }
 */

export interface SshTarget {
  node: string;
  vmid: number;
  name: string;
  /** The VM's IPv4 addresses (guest agent), loopback/link-local excluded. */
  ips: string[];
}

/** What the connect form produces. Holds secrets: keep it only until the connect frame is sent. */
export interface ConnectParams {
  host?: string;
  port: number;
  username: string;
  password?: string;
  private_key?: string;
  passphrase?: string;
}

export type ServerFrame =
  | { type: 'status'; state: 'connecting' | 'connected' | 'closed'; host?: string; fingerprint?: string }
  | { type: 'error'; code?: string; message?: string };

const IPV4 = /^(25[0-5]|2[0-4]\d|1?\d?\d)(\.(25[0-5]|2[0-4]\d|1?\d?\d)){3}$/;

/** IPv4s from the row's `ip_address` ("10.0.0.5, fe80::1, …" or "N/A"). */
export const vmIpv4s = (ipAddress: string | undefined): string[] =>
  (ipAddress ?? '')
    .split(',')
    .map(s => s.trim())
    .filter(ip => IPV4.test(ip) && !ip.startsWith('127.') && !ip.startsWith('169.254.'))
    .filter((ip, i, all) => all.indexOf(ip) === i);

export const sshSocketUrl = (node: string, vmid: number): string => {
  const params = new URLSearchParams({
    ticket: localStorage.getItem('ticket') ?? '',
    csrf_token: localStorage.getItem('csrf_token') ?? '',
  });
  return `${API_BASE.replace(/^http/, 'ws')}/ws/ssh/${encodeURIComponent(node)}/${vmid}?${params}`;
};

export const connectFrame = (p: ConnectParams, cols: number, rows: number): string => {
  const frame: Record<string, unknown> = { type: 'connect', username: p.username, port: p.port, cols, rows };
  if (p.host) frame.host = p.host;
  if (p.private_key) {
    frame.private_key = p.private_key;
    if (p.passphrase) frame.passphrase = p.passphrase;
  } else {
    frame.password = p.password ?? '';
  }
  return JSON.stringify(frame);
};

export const parseServerFrame = (text: string): ServerFrame | null => {
  try {
    const f = JSON.parse(text);
    return f && (f.type === 'status' || f.type === 'error') ? f as ServerFrame : null;
  } catch {
    return null;
  }
};

const ERROR_TEXT: Record<string, string> = {
  auth_failed: 'Authentication failed. Check the username and the password or key. Many Linux servers refuse password logins for root (sshd PermitRootLogin): use a regular user or a key.',
  unreachable: "Couldn't reach the VM over SSH. Is the SSH server running, and is the port open?",
  host_key: 'The host key could not be verified.',
  timeout: 'The SSH connection timed out.',
  no_ip: 'The VM reports no IP address. Is the QEMU guest agent running?',
  failed: 'The SSH session failed.',
};

export const errorText = (code?: string, message?: string): string => {
  const base = (code && ERROR_TEXT[code]) || 'The SSH session failed.';
  // The server's message adds detail (e.g. "Connection refused"); skip it when it only repeats the code.
  return message && message !== code && !base.startsWith(message) ? `${base} (${message})` : base;
};

/** Text for a socket close that came without an error frame. */
export const closeText = (code: number, reason: string): string => {
  if (code === 4401) return 'Your session has expired. Sign in again.';
  if (code === 4403) return reason || "That address isn't one of this VM's IP addresses.";
  if (code === 1000) return 'The SSH session ended.';
  if (reason) return `Connection lost: ${reason}`;
  // 1006 with no reason: the handshake itself failed (backend down, or an older backend without /ws/ssh).
  if (code === 1006) return "Couldn't reach the backend's SSH relay. Is the backend running, and was it restarted after the last update?";
  return "The connection to the backend's SSH relay dropped.";
};
