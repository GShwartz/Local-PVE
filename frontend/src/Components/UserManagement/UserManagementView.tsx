import { useEffect, useId, useRef, useState, type FormEvent, type ReactNode } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Users, Plus, Pencil, KeyRound, Trash2, ShieldCheck, Eye, Settings, Check, X, AlertCircle, ArrowRightCircle, UserX, UserCheck, type LucideIcon } from 'lucide-react';
import { FiTrash2, FiUserX } from 'react-icons/fi';
import api from '../../api';
import ConfirmActionDialog from '../TableComponents/ActionButtons/ConfirmActionDialog';

type Role = 'admin' | 'operator' | 'viewer';

interface PveUser {
  username: string;
  userid: string;
  role: Role | null;
  enabled: boolean;
  comment: string;
  last_login: string | null;
}

interface LegacyUser {
  id: number;
  username: string;
  role: Role;
  created_at: string;
  last_login: string | null;
}

interface UsersResponse {
  realm: string;
  users: PveUser[];
  setup: { ready: boolean; missing: string[] };
  me: string;
  legacy: LegacyUser[];
}

const roleConfig: Record<Role, { label: string; icon: LucideIcon; color: string; bg: string; pve: string }> = {
  admin:    { label: 'Admin',    icon: ShieldCheck, color: 'text-purple-700', bg: 'bg-purple-100', pve: 'Administrator: everything, including users, firewalls and host settings' },
  operator: { label: 'Operator', icon: Settings,    color: 'text-blue-700',   bg: 'bg-blue-100',   pve: 'LocalPVEOperator: create, configure, run and snapshot VMs' },
  viewer:   { label: 'Viewer',   icon: Eye,         color: 'text-gray-600',   bg: 'bg-gray-100',   pve: 'PVEAuditor: read only' },
};

const NAME_RE = /^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/;
const errText = (err: any, fallback: string) => err?.response?.data?.detail || err?.message || fallback;
const fmtLogin = (v: string | null) =>
  v ? new Date(v).toLocaleString(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' }) : null;
/** 'worker 1' -> 'worker-1': a legacy name as a valid Proxmox user name. */
const toProxmoxName = (s: string) => s.trim().replace(/\s+/g, '-').replace(/[^A-Za-z0-9._-]/g, '').replace(/^[^A-Za-z0-9]+/, '');

const inputCls = `w-full border border-gray-300 rounded-lg px-3 py-2 text-sm text-gray-800 bg-white
                  focus:outline-none focus:ring-2 focus:ring-blue-500/30 focus:border-blue-500 transition-colors`;
const labelCls = 'block text-xs font-semibold text-gray-500 uppercase tracking-wider mb-1.5';

/*
 * A form in a native modal <dialog>: top layer, inert page, focus kept inside, Esc closes and
 * focus returns to the opener. No light dismiss (closedby="closerequest"), so a stray click
 * outside doesn't throw away what was typed. Mount it only while open.
 */
const FormDialog = ({
  title, icon: Icon, onClose, onSubmit, busy, error, submitLabel, children,
}: {
  title: string;
  icon: LucideIcon;
  onClose: () => void;
  onSubmit: () => void;
  busy: boolean;
  error: string;
  submitLabel: string;
  children: ReactNode;
}) => {
  const ref = useRef<HTMLDialogElement>(null);
  const id = useId();
  const close = useRef(onClose);
  close.current = onClose;
  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    const onCloseEvt = () => close.current();
    d.addEventListener('close', onCloseEvt);
    if (!d.open) d.showModal();
    return () => d.removeEventListener('close', onCloseEvt);
  }, []);

  return (
    <dialog
      ref={ref}
      {...({ closedby: 'closerequest' } as Record<string, string>)}
      aria-labelledby={`${id}-title`}
      className="lp-confirm w-[calc(100%-2rem)] max-w-md p-0 rounded-2xl border border-gray-300 bg-white text-gray-800 shadow-2xl animate-in fade-in zoom-in-95 text-left"
    >
      <div className="flex items-center justify-between px-6 py-4 border-b border-gray-200">
        <div className="flex items-center gap-2">
          <Icon size={18} className="text-blue-600" aria-hidden="true" />
          <h2 id={`${id}-title`} className="text-base font-semibold text-gray-900">{title}</h2>
        </div>
        <button type="button" onClick={() => ref.current?.close()} aria-label="Close" className="text-gray-400 hover:text-gray-600 p-1 rounded-lg hover:bg-gray-100">
          <X size={18} />
        </button>
      </div>
      <form
        noValidate
        onSubmit={(e: FormEvent) => { e.preventDefault(); if (!busy) onSubmit(); }}
        className="px-6 py-5 space-y-4"
      >
        {error && (
          <div role="alert" className="flex items-center gap-2 p-3 bg-red-50 border border-red-200 rounded-lg text-red-600 text-sm">
            <AlertCircle size={15} className="flex-shrink-0" aria-hidden="true" />
            {error}
          </div>
        )}
        {children}
        <div className="flex gap-3 pt-1">
          <button type="button" onClick={() => ref.current?.close()} className="flex-1 px-4 py-2 border border-gray-300 rounded-lg text-sm font-medium text-gray-700 hover:bg-gray-100 transition-colors">
            Cancel
          </button>
          <button type="submit" disabled={busy} className="flex-1 px-4 py-2 bg-blue-600 hover:bg-blue-700 text-white rounded-lg text-sm font-semibold transition-colors disabled:opacity-60 flex items-center justify-center gap-2">
            {busy ? <span className="animate-spin rounded-full h-4 w-4 border-2 border-white/40 border-t-white" aria-hidden="true" /> : <Check size={15} aria-hidden="true" />}
            {busy ? 'Working…' : submitLabel}
          </button>
        </div>
      </form>
    </dialog>
  );
};

/** New Proxmox user, or a legacy app user moved over (`legacy` prefills it). */
const CreateUserDialog = ({
  realm, legacy, onClose, onDone,
}: {
  realm: string;
  legacy?: LegacyUser;
  onClose: () => void;
  onDone: (msg: string) => void;
}) => {
  const id = useId();
  const [form, setForm] = useState({
    username: legacy ? toProxmoxName(legacy.username) : '',
    password: '', confirm: '', role: (legacy?.role ?? 'viewer') as Role,
  });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const name = form.username.trim();

  const submit = async () => {
    if (!NAME_RE.test(name)) { setError('User name: letters, digits, ".", "_" or "-", starting with a letter or digit. No spaces or "@".'); return; }
    if (form.password.length < 8) { setError('Password: at least 8 characters.'); return; }
    if (form.password !== form.confirm) { setError('The passwords don’t match.'); return; }
    setBusy(true); setError('');
    try {
      await api.post('/proxmox-users', { username: name, password: form.password, role: form.role, legacy_id: legacy?.id ?? null });
      onDone(legacy ? `“${legacy.username}” moved to Proxmox user ${name}. They now sign in as ${name}.` : `User ${name} created. They sign in as ${name}.`);
      onClose();
    } catch (err) {
      setError(errText(err, 'Couldn’t create the user.'));
    } finally {
      setBusy(false);
    }
  };

  return (
    <FormDialog title={legacy ? `Move “${legacy.username}” to Proxmox` : 'New user'} icon={Users} onClose={onClose} onSubmit={submit}
      busy={busy} error={error} submitLabel={legacy ? 'Move' : 'Create'}>
      {legacy && (
        <p className="text-sm text-gray-600">
          Creates a Proxmox user with a new password and retires the old app account. Tell them the new name and password.
        </p>
      )}
      <div>
        <label htmlFor={`${id}-name`} className={labelCls}>User name</label>
        <input id={`${id}-name`} className={`${inputCls} font-mono`} value={form.username} autoFocus autoComplete="off" spellCheck={false}
          autoCapitalize="none" maxLength={64} placeholder="e.g. worker-1" aria-describedby={`${id}-name-hint`}
          onChange={(e) => setForm({ ...form, username: e.target.value })} />
        <p id={`${id}-name-hint`} className="mt-1 text-xs text-gray-500">
          They sign in with <span className="font-mono">{name || 'the name'}</span> (Proxmox user <span className="font-mono">{name || 'name'}@{realm}</span>).
        </p>
      </div>
      <div>
        <label htmlFor={`${id}-pw`} className={labelCls}>Password</label>
        <input id={`${id}-pw`} type="password" className={inputCls} value={form.password} autoComplete="new-password" minLength={8}
          onChange={(e) => setForm({ ...form, password: e.target.value })} />
      </div>
      <div>
        <label htmlFor={`${id}-pw2`} className={labelCls}>Confirm password</label>
        <input id={`${id}-pw2`} type="password" className={inputCls} value={form.confirm} autoComplete="new-password"
          onChange={(e) => setForm({ ...form, confirm: e.target.value })} />
      </div>
      <div>
        <label htmlFor={`${id}-role`} className={labelCls}>Role</label>
        <select id={`${id}-role`} className={inputCls} value={form.role} aria-describedby={`${id}-role-hint`}
          onChange={(e) => setForm({ ...form, role: e.target.value as Role })}>
          <option value="viewer">Viewer</option>
          <option value="operator">Operator</option>
          <option value="admin">Admin</option>
        </select>
        <p id={`${id}-role-hint`} className="mt-1 text-xs text-gray-500">{roleConfig[form.role].pve}</p>
      </div>
    </FormDialog>
  );
};

const PasswordDialog = ({ user, me, onClose, onDone }: { user: PveUser; me: string; onClose: () => void; onDone: (m: string) => void }) => {
  const id = useId();
  const [form, setForm] = useState({ password: '', confirm: '', mine: '' });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const submit = async () => {
    if (form.password.length < 8) { setError('Password: at least 8 characters.'); return; }
    if (form.password !== form.confirm) { setError('The passwords don’t match.'); return; }
    if (!form.mine) { setError('Enter your own password to confirm.'); return; }
    setBusy(true); setError('');
    try {
      await api.put(`/proxmox-users/${encodeURIComponent(user.username)}/password`, { password: form.password, confirmation: form.mine });
      onDone(`Password changed for ${user.username}.`);
      onClose();
    } catch (err) {
      setError(errText(err, 'Couldn’t change the password.'));
    } finally {
      setBusy(false);
    }
  };
  return (
    <FormDialog title={`New password for ${user.username}`} icon={KeyRound} onClose={onClose} onSubmit={submit} busy={busy} error={error} submitLabel="Change password">
      <div>
        <label htmlFor={`${id}-pw`} className={labelCls}>New password</label>
        <input id={`${id}-pw`} type="password" className={inputCls} value={form.password} autoFocus autoComplete="new-password"
          onChange={(e) => setForm({ ...form, password: e.target.value })} />
      </div>
      <div>
        <label htmlFor={`${id}-pw2`} className={labelCls}>Confirm new password</label>
        <input id={`${id}-pw2`} type="password" className={inputCls} value={form.confirm} autoComplete="new-password"
          onChange={(e) => setForm({ ...form, confirm: e.target.value })} />
      </div>
      <div>
        <label htmlFor={`${id}-mine`} className={labelCls}>Your password ({me})</label>
        <input id={`${id}-mine`} type="password" className={inputCls} value={form.mine} autoComplete="current-password" aria-describedby={`${id}-mine-hint`}
          onChange={(e) => setForm({ ...form, mine: e.target.value })} />
        <p id={`${id}-mine-hint`} className="mt-1 text-xs text-gray-500">Proxmox asks for it before changing another user’s password.</p>
      </div>
    </FormDialog>
  );
};

const RoleBadge = ({ role }: { role: Role | null }) => {
  if (!role) return <span className="inline-flex px-2.5 py-1 rounded-full text-xs font-semibold bg-amber-100 text-amber-800" title="In no Local-PVE group: set a role">No role</span>;
  const cfg = roleConfig[role];
  const Icon = cfg.icon;
  return (
    <span className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-semibold ${cfg.bg} ${cfg.color}`} title={cfg.pve}>
      <Icon size={12} aria-hidden="true" /> {cfg.label}
    </span>
  );
};

const iconBtn = 'p-1.5 rounded-lg text-gray-400 transition-colors aria-disabled:opacity-30 aria-disabled:cursor-not-allowed';

type Confirm = { title: string; message: string; label: string; tone: 'danger' | 'warning'; icon: typeof FiTrash2; action: () => Promise<unknown>; done: string };

/*
 * Users are real Proxmox users in the app's realm (default "pve"): they sign in with their plain
 * name, and Proxmox enforces their role (each is in one lpve-* group). Only an admin can manage
 * them; every call uses the admin's own ticket. Older app accounts (app_users table, signing in
 * through the shared app account) are listed below until an admin moves them.
 */
const UserManagementView = ({ addAlert }: { addAlert: (message: string, type: string) => void }) => {
  const queryClient = useQueryClient();
  const { data, isLoading, error } = useQuery<UsersResponse>({
    queryKey: ['pve-users'],
    queryFn: async () => (await api.get<UsersResponse>('/proxmox-users')).data,
    retry: (n, err: any) => err?.response?.status !== 403 && n < 1,
  });
  const [create, setCreate] = useState<{ legacy?: LegacyUser } | null>(null);
  const [pwFor, setPwFor] = useState<PveUser | null>(null);
  const [editing, setEditing] = useState<{ username: string; role: Role } | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [confirm, setConfirm] = useState<Confirm | null>(null);

  const refresh = () => queryClient.invalidateQueries({ queryKey: ['pve-users'] });
  const done = (msg: string) => { addAlert(msg, 'success'); refresh(); };

  const act = async (key: string, fn: () => Promise<unknown>, ok: string) => {
    setBusy(key);
    try { await fn(); addAlert(ok, 'success'); await refresh(); }
    catch (err) { addAlert(errText(err, 'Request failed.'), 'error'); }
    finally { setBusy(null); }
  };

  const saveRole = (u: PveUser, role: Role) =>
    act(`role-${u.username}`, () => api.patch(`/proxmox-users/${encodeURIComponent(u.username)}`, { role }), `${u.username} is now ${roleConfig[role].label.toLowerCase()}.`)
      .then(() => setEditing(null));

  const realm = data?.realm ?? 'pve';
  const me = data?.me ?? '';
  const forbidden = (error as any)?.response?.status === 403;

  return (
    <div className="animate-fade-in-up text-left">
      <div className="flex flex-wrap items-center justify-between gap-3 mb-6">
        <div>
          <h2 className="text-xl font-bold text-gray-900">User Management</h2>
          <p className="text-sm text-gray-500 mt-0.5">
            People sign in with their user name, such as <span className="font-mono">gil</span>. Each is a Proxmox user in
            the <span className="font-mono">{realm}</span> realm, and Proxmox enforces their role.
          </p>
        </div>
        <button
          onClick={() => setCreate({})}
          disabled={!data}
          className="flex items-center gap-2 px-4 py-2 bg-blue-600 hover:bg-blue-700 text-white whitespace-nowrap rounded-lg text-sm font-semibold transition-colors shadow-sm disabled:opacity-50"
        >
          <Plus size={16} strokeWidth={2.5} aria-hidden="true" /> Add User
        </button>
      </div>

      {data && !data.setup.ready && (
        <div className="mb-5 flex flex-wrap items-center gap-3 rounded-lg border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900">
          <AlertCircle size={16} aria-hidden="true" />
          <span className="flex-1 min-w-[16rem]">
            The Proxmox groups and permissions behind the app roles aren’t set up yet ({data.setup.missing.join(', ')}). They’re created with the first user, or now.
          </span>
          <button
            type="button"
            onClick={() => act('setup', () => api.post('/proxmox-users/setup'), 'Proxmox groups and permissions set up.')}
            disabled={busy === 'setup'}
            className="px-3 py-1.5 rounded-lg bg-amber-600 hover:bg-amber-700 text-white text-xs font-semibold disabled:opacity-60"
          >
            {busy === 'setup' ? 'Setting up…' : 'Set up now'}
          </button>
        </div>
      )}

      <div className="lp-fit-table bg-white rounded-xl border border-gray-200 shadow-sm overflow-hidden">
        {isLoading && (
          <div className="flex justify-center items-center py-16" role="status" aria-label="Loading users">
            <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-blue-500" />
          </div>
        )}
        {error && (
          <div role="alert" className="flex flex-col items-center justify-center py-14 px-6 gap-2 text-center">
            <AlertCircle size={30} className="text-red-300" aria-hidden="true" />
            <p className="text-sm font-medium text-gray-700">{forbidden ? 'Only admins can manage users.' : 'Couldn’t load the users.'}</p>
            <p className="text-xs text-gray-500 max-w-md">
              {forbidden
                ? 'Sign in as a Proxmox user with the Administrator role (for example root@pam, or an admin created here).'
                : errText(error, '')}
            </p>
          </div>
        )}
        {data && (
          <table className="w-full text-sm border-collapse [&_td]:text-left">
            <caption className="sr-only">Proxmox users</caption>
            <thead className="bg-gray-50 border-b border-gray-200">
              <tr>
                {['User name', 'Role', 'Status', 'Last login', 'Actions'].map((h) => (
                  <th key={h} scope="col" className="px-5 py-3 text-left text-[11px] font-semibold text-gray-500 uppercase tracking-wider">{h}</th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-gray-100">
              {data.users.length === 0 && (
                <tr><td colSpan={5} className="px-5 py-12 text-center text-gray-400 text-sm">No users yet. Add one to get started.</td></tr>
              )}
              {data.users.map((u) => {
                const isMe = u.username === me;
                const isEditing = editing?.username === u.username;
                const rowBusy = !!busy && busy.endsWith(`-${u.username}`);
                return (
                  <tr key={u.userid} className="hover:bg-gray-50 transition-colors">
                    <td data-label="User name" className="px-5 py-3.5">
                      <span className="font-medium text-gray-900 font-mono">{u.username}</span>
                      {isMe && <span className="ml-2 text-[11px] font-semibold text-blue-700 bg-blue-50 rounded px-1.5 py-0.5">you</span>}
                      {u.comment && <span className="block text-xs text-gray-500">{u.comment}</span>}
                    </td>
                    <td data-label="Role" className="px-5 py-3.5">
                      {isEditing ? (
                        <div className="flex items-center gap-2">
                          <select
                            aria-label={`Role of ${u.username}`}
                            value={editing.role}
                            onChange={(e) => setEditing({ username: u.username, role: e.target.value as Role })}
                            className="border border-gray-300 rounded-lg px-2 py-1 text-sm bg-white focus:outline-none focus:ring-2 focus:ring-blue-500/30"
                          >
                            <option value="viewer">Viewer</option>
                            <option value="operator">Operator</option>
                            <option value="admin" >Admin</option>
                          </select>
                          <button type="button" onClick={() => saveRole(u, editing.role)} disabled={rowBusy} className="flex items-center gap-1 px-2.5 py-1.5 bg-blue-600 hover:bg-blue-700 text-white rounded-lg text-xs font-medium disabled:opacity-60">
                            <Check size={13} aria-hidden="true" /> Save
                          </button>
                          <button type="button" onClick={() => setEditing(null)} className="flex items-center gap-1 px-2.5 py-1.5 border border-gray-300 text-gray-600 rounded-lg text-xs font-medium hover:bg-gray-100">
                            <X size={13} aria-hidden="true" /> Cancel
                          </button>
                        </div>
                      ) : <RoleBadge role={u.role} />}
                    </td>
                    <td data-label="Status" className="px-5 py-3.5">
                      <span className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-semibold ${u.enabled ? 'bg-green-100 text-green-700' : 'bg-gray-100 text-gray-500'}`}>
                        <span className={`w-1.5 h-1.5 rounded-full ${u.enabled ? 'bg-green-500' : 'bg-gray-400'}`} aria-hidden="true" />
                        {u.enabled ? 'Active' : 'Disabled'}
                      </span>
                    </td>
                    <td data-label="Last login" className="px-5 py-3.5 text-gray-500 text-xs">
                      {fmtLogin(u.last_login) ?? <span className="text-gray-400 italic">Never</span>}
                    </td>
                    <td className="px-5 py-3.5">
                      <div className="flex items-center gap-1">
                        <button type="button" title={isMe ? 'You can’t change your own role' : `Change role of ${u.username}`} aria-label={`Change role of ${u.username}`}
                          aria-disabled={isMe || undefined}
                          onClick={() => { if (!isMe) setEditing({ username: u.username, role: u.role ?? 'viewer' }); }}
                          className={`${iconBtn} hover:text-blue-600 hover:bg-blue-50`}>
                          <Pencil size={15} aria-hidden="true" />
                        </button>
                        <button type="button" title={`New password for ${u.username}`} aria-label={`New password for ${u.username}`}
                          onClick={() => setPwFor(u)} className={`${iconBtn} hover:text-blue-600 hover:bg-blue-50`}>
                          <KeyRound size={15} aria-hidden="true" />
                        </button>
                        <button type="button"
                          title={isMe ? 'You can’t disable yourself' : u.enabled ? `Disable ${u.username}` : `Enable ${u.username}`}
                          aria-label={u.enabled ? `Disable ${u.username}` : `Enable ${u.username}`}
                          aria-disabled={isMe || rowBusy || undefined}
                          onClick={() => {
                            if (isMe || rowBusy) return;
                            const call = () => api.patch(`/proxmox-users/${encodeURIComponent(u.username)}`, { enabled: !u.enabled });
                            if (u.enabled) {
                              setConfirm({ title: `Disable ${u.username}?`, label: 'Disable', tone: 'warning', icon: FiUserX, action: call,
                                message: 'They can’t sign in until you enable them again. Sessions they already have keep working until their ticket expires (at most 2 hours).',
                                done: `${u.username} disabled.` });
                            } else {
                              act(`enable-${u.username}`, call, `${u.username} enabled.`);
                            }
                          }}
                          className={`${iconBtn} hover:text-amber-600 hover:bg-amber-50`}>
                          {u.enabled ? <UserX size={15} aria-hidden="true" /> : <UserCheck size={15} aria-hidden="true" />}
                        </button>
                        <button type="button" title={isMe ? 'You can’t delete yourself' : `Delete ${u.username}`} aria-label={`Delete ${u.username}`}
                          aria-disabled={isMe || rowBusy || undefined}
                          onClick={() => {
                            if (isMe || rowBusy) return;
                            setConfirm({ title: `Delete ${u.username}?`, label: 'Delete user', tone: 'danger', icon: FiTrash2,
                              action: () => api.delete(`/proxmox-users/${encodeURIComponent(u.username)}`),
                              message: `Removes the Proxmox user ${u.userid}. This can’t be undone; disable them instead to keep the account.`,
                              done: `${u.username} deleted.` });
                          }}
                          className={`${iconBtn} hover:text-red-600 hover:bg-red-50`}>
                          <Trash2 size={15} aria-hidden="true" />
                        </button>
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
      </div>

      {data && data.legacy.length > 0 && (
        <section aria-labelledby="legacy-users-title" className="mt-8">
          <h3 id="legacy-users-title" className="text-sm font-semibold text-gray-900">Older app accounts</h3>
          <p className="text-sm text-gray-500 mt-0.5 mb-3 max-w-3xl">
            These still sign in through the app’s shared Proxmox account, so Proxmox can’t tell them apart and their role is
            enforced only in the browser. Move each one to a Proxmox user with a new password.
          </p>
          <div className="lp-fit-table bg-white rounded-xl border border-gray-200 shadow-sm overflow-hidden">
            <table className="w-full text-sm border-collapse [&_td]:text-left">
              <caption className="sr-only">Older app accounts</caption>
              <thead className="bg-gray-50 border-b border-gray-200">
                <tr>
                  {['User name', 'Role', 'Last login', 'Actions'].map((h) => (
                    <th key={h} scope="col" className="px-5 py-3 text-left text-[11px] font-semibold text-gray-500 uppercase tracking-wider">{h}</th>
                  ))}
                </tr>
              </thead>
              <tbody className="divide-y divide-gray-100">
                {data.legacy.map((l) => (
                  <tr key={l.id}>
                    <td data-label="User name" className="px-5 py-3.5 font-medium text-gray-900">{l.username}</td>
                    <td data-label="Role" className="px-5 py-3.5"><RoleBadge role={l.role} /></td>
                    <td data-label="Last login" className="px-5 py-3.5 text-gray-500 text-xs">{fmtLogin(l.last_login) ?? <span className="text-gray-400 italic">Never</span>}</td>
                    <td className="px-5 py-3.5">
                      <div className="flex items-center gap-2">
                        <button type="button" onClick={() => setCreate({ legacy: l })}
                          className="flex items-center gap-1.5 px-2.5 py-1.5 bg-blue-600 hover:bg-blue-700 text-white rounded-lg text-xs font-semibold">
                          <ArrowRightCircle size={14} aria-hidden="true" /> Move to Proxmox
                        </button>
                        <button type="button" title={`Remove the app account ${l.username}`} aria-label={`Remove the app account ${l.username}`}
                          onClick={() => setConfirm({ title: `Remove the app account “${l.username}”?`, label: 'Remove', tone: 'danger', icon: FiTrash2,
                            action: () => api.delete(`/users/${l.id}`),
                            message: 'They can no longer sign in with it. No Proxmox user is created.', done: `App account “${l.username}” removed.` })}
                          className={`${iconBtn} hover:text-red-600 hover:bg-red-50`}>
                          <Trash2 size={15} aria-hidden="true" />
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {create && data && (
        <CreateUserDialog realm={realm} legacy={create.legacy} onClose={() => setCreate(null)} onDone={done} />
      )}
      {pwFor && <PasswordDialog user={pwFor} me={me} onClose={() => setPwFor(null)} onDone={(m) => addAlert(m, 'success')} />}
      {confirm && (
        <ConfirmActionDialog
          title={confirm.title}
          message={confirm.message}
          confirmLabel={confirm.label}
          icon={confirm.icon}
          tone={confirm.tone}
          onConfirm={() => { const c = confirm; setConfirm(null); act('confirm', c.action, c.done); }}
          onCancel={() => setConfirm(null)}
        />
      )}
    </div>
  );
};

export default UserManagementView;
