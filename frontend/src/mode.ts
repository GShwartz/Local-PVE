// Session kind. Login modes ("Sign in for: PVE / Agents / Admin") were removed on 2026-12-05: what a user may do
// comes from the role and permissions (src/access.ts). What is left here is the one thing that still limits the UI
// without being a permission: an agents-only session (signed in without a Proxmox ticket: a local agent account, or a
// remembered Proxmox login while Proxmox is unreachable) can't show anything that needs Proxmox.
export type SessionKind = 'proxmox' | 'local' | 'offline';

/** Kind of the current session: 'proxmox' (a real ticket), 'local' or 'offline' (agents only). */
export const SESSION_KEY = 'lpve-session';

/** localStorage keys of the removed login modes; cleared at sign-in so nothing reads stale values. */
export const LEGACY_MODE_KEYS = ['lpve-mode', 'lpve-mode-by-user'];

export const sessionKind = (): SessionKind | null => {
  try {
    const v = localStorage.getItem(SESSION_KEY);
    return v === 'proxmox' || v === 'local' || v === 'offline' ? v : null;
  } catch {
    return null;
  }
};

export const isAgentsOnly = (kind: SessionKind | null = sessionKind()) => kind === 'local' || kind === 'offline';

/** What the session can show: Proxmox data only with a Proxmox ticket; agents always. */
export const showsPve = (agentsOnly: boolean = isAgentsOnly()) => !agentsOnly;
