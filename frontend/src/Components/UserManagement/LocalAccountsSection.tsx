import { useId, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Bot, Plus, KeyRound, Trash2, UserX, UserCheck, AlertCircle, Pencil, Check, X, History, ListChecks } from 'lucide-react';
import { FiTrash2, FiUserX } from 'react-icons/fi';
import api from '../../api';
import ConfirmActionDialog from '../TableComponents/ActionButtons/ConfirmActionDialog';
import { errText, fmtLogin, FormDialog, iconBtn, inputCls, labelCls, RoleBadge, type Role } from './shared';
import PermissionsDialog, { PermissionSummary, useUserPermissions } from './PermissionsDialog';

/*
 * Local agent accounts: app accounts (backend table local_accounts, salted scrypt) that sign in to
 * Agent management only, with or without Proxmox. Plus the remembered Proxmox logins that let a
 * Proxmox user sign in for agents only while Proxmox is unreachable. Admin only (backend-enforced);
 * works in an agents-only session too.
 */

interface LocalAccount {
  id: number;
  username: string;
  role: Role;
  enabled: boolean;
  created_at: string | null;
  created_by: string | null;
  last_login: string | null;
}

interface Remembered {
  userid: string;
  username: string;
  role: Role;
  last_success_at: string;
}

interface LocalResponse {
  accounts: LocalAccount[];
  remembered: Remembered[];
  offline_login_days: number;
  me: string | null;
  session: 'proxmox' | 'local' | 'offline';
}

const NAME_RE = /^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/;
const AGENT_ROLE_TEXT: Record<Role, string> = {
  admin: 'Runs agent actions, changes agent settings and manages local accounts.',
  operator: 'Sees agents and their details, and runs the agent actions an admin ticks for them (Permissions).',
  viewer: 'Sees agents and their details, read only.',
};

const CreateLocalDialog = ({ onClose, onDone }: { onClose: () => void; onDone: (msg: string) => void }) => {
  const id = useId();
  const [form, setForm] = useState({ username: '', password: '', confirm: '', role: 'viewer' as Role });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const name = form.username.trim();
  const submit = async () => {
    if (!NAME_RE.test(name)) { setError('User name: letters, digits, ".", "_" or "-", starting with a letter or digit. No spaces or "@".'); return; }
    if (form.password.length < 8) { setError('Password: at least 8 characters.'); return; }
    if (form.password !== form.confirm) { setError('The passwords don’t match.'); return; }
    setBusy(true); setError('');
    try {
      await api.post('/local-accounts', { username: name, password: form.password, role: form.role });
      onDone(`Local agent account ${name} created. They sign in as ${name} and get Agent management only.`);
      onClose();
    } catch (err) {
      setError(errText(err, 'Couldn’t create the account.'));
    } finally {
      setBusy(false);
    }
  };
  return (
    <FormDialog title="New local agent account" icon={Bot} onClose={onClose} onSubmit={submit} busy={busy} error={error} submitLabel="Create">
      <p className="text-sm text-gray-600">Signs in to Agent management only, whether Proxmox is up or not. It has no Proxmox access.</p>
      <div>
        <label htmlFor={`${id}-name`} className={labelCls}>User name</label>
        <input id={`${id}-name`} className={`${inputCls} font-mono`} value={form.username} autoFocus autoComplete="off" spellCheck={false}
          autoCapitalize="none" maxLength={64} placeholder="e.g. helpdesk-1" aria-describedby={`${id}-name-hint`}
          onChange={(e) => setForm({ ...form, username: e.target.value })} />
        <p id={`${id}-name-hint`} className="mt-1 text-xs text-gray-500">Not the name of a Proxmox user: a Proxmox sign-in is tried first.</p>
      </div>
      <div>
        <label htmlFor={`${id}-pw`} className={labelCls}>Password</label>
        <input id={`${id}-pw`} type="password" className={inputCls} value={form.password} autoComplete="new-password" minLength={8}
          aria-describedby={`${id}-pw-hint`} onChange={(e) => setForm({ ...form, password: e.target.value })} />
        <p id={`${id}-pw-hint`} className="mt-1 text-xs text-gray-500">At least 8 characters.</p>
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
        <p id={`${id}-role-hint`} className="mt-1 text-xs text-gray-500">{AGENT_ROLE_TEXT[form.role]}</p>
      </div>
    </FormDialog>
  );
};

const LocalPasswordDialog = ({ account, onClose, onDone }: { account: LocalAccount; onClose: () => void; onDone: (m: string) => void }) => {
  const id = useId();
  const [form, setForm] = useState({ password: '', confirm: '' });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const submit = async () => {
    if (form.password.length < 8) { setError('Password: at least 8 characters.'); return; }
    if (form.password !== form.confirm) { setError('The passwords don’t match.'); return; }
    setBusy(true); setError('');
    try {
      await api.put(`/local-accounts/${account.id}/password`, { password: form.password });
      onDone(`Password changed for ${account.username}. Their open sessions were signed out.`);
      onClose();
    } catch (err) {
      setError(errText(err, 'Couldn’t change the password.'));
    } finally {
      setBusy(false);
    }
  };
  return (
    <FormDialog title={`New password for ${account.username}`} icon={KeyRound} onClose={onClose} onSubmit={submit} busy={busy} error={error} submitLabel="Change password">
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
    </FormDialog>
  );
};

type Confirm = { title: string; message: string; label: string; tone: 'danger' | 'warning'; icon: typeof FiTrash2; action: () => Promise<unknown>; done: string };

const thCls = 'px-5 py-3 text-left text-[11px] font-semibold text-gray-500 uppercase tracking-wider';

const LocalAccountsSection = ({ addAlert }: { addAlert: (message: string, type: string) => void }) => {
  const queryClient = useQueryClient();
  const { data, isLoading, error } = useQuery<LocalResponse>({
    queryKey: ['local-accounts'],
    queryFn: async () => (await api.get<LocalResponse>('/local-accounts')).data,
    retry: (n, err: any) => err?.response?.status !== 403 && n < 1,
  });
  const [creating, setCreating] = useState(false);
  const [pwFor, setPwFor] = useState<LocalAccount | null>(null);
  const [editing, setEditing] = useState<{ id: number; role: Role } | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [confirm, setConfirm] = useState<Confirm | null>(null);
  const [permsFor, setPermsFor] = useState<string | null>(null);
  const perms = useUserPermissions();

  const refresh = () => queryClient.invalidateQueries({ queryKey: ['local-accounts'] });
  const act = async (key: string, fn: () => Promise<unknown>, ok: string) => {
    setBusy(key);
    try { await fn(); addAlert(ok, 'success'); await refresh(); }
    catch (err) { addAlert(errText(err, 'Request failed.'), 'error'); }
    finally { setBusy(null); }
  };
  // A local admin can't lock themselves out.
  const isMe = (a: LocalAccount) => data?.session === 'local' && (data.me ?? '').toLowerCase() === a.username.toLowerCase();
  const days = data?.offline_login_days ?? 30;
  const offlineUntil = (r: Remembered) => new Date(new Date(r.last_success_at).getTime() + days * 86_400_000);

  return (
    <>
      <section aria-labelledby="local-accounts-title" className="mt-8">
        <div className="flex flex-wrap items-end justify-between gap-3 mb-3">
          <div>
            <h3 id="local-accounts-title" className="text-sm font-semibold text-gray-900">Local agent accounts</h3>
            <p className="text-sm text-gray-500 mt-0.5 max-w-3xl">
              App accounts for Agent management only. They work with or without Proxmox and have no Proxmox access.
            </p>
          </div>
          <button type="button" onClick={() => setCreating(true)} disabled={!data}
            className="flex items-center gap-2 px-3 py-1.5 bg-blue-600 hover:bg-blue-700 text-white whitespace-nowrap rounded-lg text-sm font-semibold transition-colors shadow-sm disabled:opacity-50">
            <Plus size={15} strokeWidth={2.5} aria-hidden="true" /> Add local account
          </button>
        </div>
        <div className="lp-fit-table bg-white rounded-xl border border-gray-200 shadow-sm overflow-hidden">
          {isLoading && (
            <div className="flex justify-center items-center py-10" role="status" aria-label="Loading local accounts">
              <div className="animate-spin rounded-full h-7 w-7 border-b-2 border-blue-500" />
            </div>
          )}
          {error && (
            <div role="alert" className="flex items-center justify-center gap-2 py-8 px-6 text-sm text-gray-700">
              <AlertCircle size={16} className="text-red-400" aria-hidden="true" />
              {(error as any)?.response?.status === 403 ? 'Only admins can manage local accounts.' : errText(error, 'Couldn’t load the local accounts.')}
            </div>
          )}
          {data && (
            <table className="w-full text-sm border-collapse [&_td]:text-left">
              <caption className="sr-only">Local agent accounts</caption>
              <thead className="bg-gray-50 border-b border-gray-200">
                <tr>{['User name', 'Role', 'Status', 'Last login', 'Actions'].map(h => <th key={h} scope="col" className={thCls}>{h}</th>)}</tr>
              </thead>
              <tbody className="divide-y divide-gray-100">
                {data.accounts.length === 0 && (
                  <tr><td colSpan={5} className="px-5 py-10 text-center text-gray-400 text-sm">No local accounts yet.</td></tr>
                )}
                {data.accounts.map(a => {
                  const me = isMe(a);
                  const rowBusy = !!busy && busy.endsWith(`-${a.id}`);
                  const isEditing = editing?.id === a.id;
                  return (
                    <tr key={a.id} className="hover:bg-gray-50 transition-colors">
                      <td data-label="User name" className="px-5 py-3.5">
                        <span className="font-medium text-gray-900 font-mono">{a.username}</span>
                        {me && <span className="ml-2 text-[11px] font-semibold text-blue-700 bg-blue-50 rounded px-1.5 py-0.5">you</span>}
                        {a.created_by && <span className="block text-xs text-gray-500">Created by {a.created_by}</span>}
                      </td>
                      <td data-label="Role" className="px-5 py-3.5">
                        {isEditing ? (
                          <div className="flex items-center gap-2">
                            <select aria-label={`Role of ${a.username}`} value={editing.role}
                              onChange={(e) => setEditing({ id: a.id, role: e.target.value as Role })}
                              className="border border-gray-300 rounded-lg px-2 py-1 text-sm bg-white focus:outline-none focus:ring-2 focus:ring-blue-500/30">
                              <option value="viewer">Viewer</option>
                              <option value="operator">Operator</option>
                              <option value="admin">Admin</option>
                            </select>
                            <button type="button" disabled={rowBusy}
                              onClick={() => act(`role-${a.id}`, () => api.patch(`/local-accounts/${a.id}`, { role: editing.role }), `${a.username} is now ${editing.role}.`).then(() => setEditing(null))}
                              className="flex items-center gap-1 px-2.5 py-1.5 bg-blue-600 hover:bg-blue-700 text-white rounded-lg text-xs font-medium disabled:opacity-60">
                              <Check size={13} aria-hidden="true" /> Save
                            </button>
                            <button type="button" onClick={() => setEditing(null)} className="flex items-center gap-1 px-2.5 py-1.5 border border-gray-300 text-gray-600 rounded-lg text-xs font-medium hover:bg-gray-100">
                              <X size={13} aria-hidden="true" /> Cancel
                            </button>
                          </div>
                        ) : <>
                          <span title={AGENT_ROLE_TEXT[a.role]}><RoleBadge role={a.role} /></span>
                          {a.role === 'operator' && <PermissionSummary name={a.username} perms={perms} agentsOnly />}
                        </>}
                      </td>
                      <td data-label="Status" className="px-5 py-3.5">
                        <span className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-semibold ${a.enabled ? 'bg-green-100 text-green-700' : 'bg-gray-100 text-gray-500'}`}>
                          <span className={`w-1.5 h-1.5 rounded-full ${a.enabled ? 'bg-green-500' : 'bg-gray-400'}`} aria-hidden="true" />
                          {a.enabled ? 'Active' : 'Disabled'}
                        </span>
                      </td>
                      <td data-label="Last login" className="px-5 py-3.5 text-gray-500 text-xs">
                        {fmtLogin(a.last_login) ?? <span className="text-gray-400 italic">Never</span>}
                      </td>
                      <td className="px-5 py-3.5">
                        <div className="flex items-center gap-1">
                          <button type="button" title={me ? 'You can’t change your own role' : `Change role of ${a.username}`} aria-label={`Change role of ${a.username}`}
                            aria-disabled={me || undefined} onClick={() => { if (!me) setEditing({ id: a.id, role: a.role }); }}
                            className={`${iconBtn} hover:text-blue-600 hover:bg-blue-50`}>
                            <Pencil size={15} aria-hidden="true" />
                          </button>
                          <button type="button"
                            title={a.role === 'operator' ? `What ${a.username} may do on agents` : a.role === 'admin' ? 'Admins can do everything' : 'Viewers are read only: make them operators to give permissions'}
                            aria-label={`Permissions of ${a.username}`}
                            aria-disabled={a.role !== 'operator' || undefined}
                            onClick={() => { if (a.role === 'operator') setPermsFor(a.username); }}
                            className={`${iconBtn} hover:text-blue-600 hover:bg-blue-50`}>
                            <ListChecks size={15} aria-hidden="true" />
                          </button>
                          <button type="button" title={`New password for ${a.username}`} aria-label={`New password for ${a.username}`}
                            onClick={() => setPwFor(a)} className={`${iconBtn} hover:text-blue-600 hover:bg-blue-50`}>
                            <KeyRound size={15} aria-hidden="true" />
                          </button>
                          <button type="button"
                            title={me ? 'You can’t disable yourself' : a.enabled ? `Disable ${a.username}` : `Enable ${a.username}`}
                            aria-label={a.enabled ? `Disable ${a.username}` : `Enable ${a.username}`}
                            aria-disabled={me || rowBusy || undefined}
                            onClick={() => {
                              if (me || rowBusy) return;
                              const call = () => api.patch(`/local-accounts/${a.id}`, { enabled: !a.enabled });
                              if (a.enabled) {
                                setConfirm({ title: `Disable ${a.username}?`, label: 'Disable', tone: 'warning', icon: FiUserX, action: call,
                                  message: 'They’re signed out at once and can’t sign in until you enable them again.', done: `${a.username} disabled.` });
                              } else {
                                act(`enable-${a.id}`, call, `${a.username} enabled.`);
                              }
                            }}
                            className={`${iconBtn} hover:text-amber-600 hover:bg-amber-50`}>
                            {a.enabled ? <UserX size={15} aria-hidden="true" /> : <UserCheck size={15} aria-hidden="true" />}
                          </button>
                          <button type="button" title={me ? 'You can’t delete yourself' : `Delete ${a.username}`} aria-label={`Delete ${a.username}`}
                            aria-disabled={me || rowBusy || undefined}
                            onClick={() => {
                              if (me || rowBusy) return;
                              setConfirm({ title: `Delete ${a.username}?`, label: 'Delete account', tone: 'danger', icon: FiTrash2,
                                action: () => api.delete(`/local-accounts/${a.id}`),
                                message: 'They’re signed out at once and can no longer sign in. This can’t be undone; disable the account instead to keep it.',
                                done: `${a.username} deleted.` });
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
      </section>

      {data && (
        <section aria-labelledby="remembered-title" className="mt-8">
          <h3 id="remembered-title" className="flex items-center gap-2 text-sm font-semibold text-gray-900">
            <History size={15} aria-hidden="true" /> Sign-in during a Proxmox outage
          </h3>
          <p className="text-sm text-gray-500 mt-0.5 mb-3 max-w-3xl">
            {days > 0
              ? `When Proxmox is unreachable, these Proxmox users can still sign in for agents only, with their last role, for ${days} days after their last Proxmox sign-in here. Only a salted hash of the password is kept. A Proxmox user's password, role or status change forgets it.`
              : 'Turned off on this server (OFFLINE_LOGIN_DAYS=0): Proxmox users can’t sign in while Proxmox is unreachable.'}
          </p>
          {data.remembered.length > 0 && (
            <div className="lp-fit-table bg-white rounded-xl border border-gray-200 shadow-sm overflow-hidden">
              <table className="w-full text-sm border-collapse [&_td]:text-left">
                <caption className="sr-only">Remembered Proxmox sign-ins</caption>
                <thead className="bg-gray-50 border-b border-gray-200">
                  <tr>{['User', 'Last role', 'Last Proxmox sign-in', 'Works offline until', 'Actions'].map(h => <th key={h} scope="col" className={thCls}>{h}</th>)}</tr>
                </thead>
                <tbody className="divide-y divide-gray-100">
                  {data.remembered.map(r => {
                    const until = offlineUntil(r);
                    const expired = until.getTime() < Date.now();
                    return (
                      <tr key={r.userid}>
                        <td data-label="User" className="px-5 py-3.5 font-mono font-medium text-gray-900">{r.username}</td>
                        <td data-label="Last role" className="px-5 py-3.5"><RoleBadge role={r.role} /></td>
                        <td data-label="Last Proxmox sign-in" className="px-5 py-3.5 text-gray-500 text-xs">{fmtLogin(r.last_success_at)}</td>
                        <td data-label="Works offline until" className="px-5 py-3.5 text-gray-500 text-xs">
                          {expired ? <span className="italic">Expired</span> : fmtLogin(until.toISOString())}
                        </td>
                        <td className="px-5 py-3.5">
                          <button type="button" title={`Forget ${r.username}`} aria-label={`Forget the remembered sign-in of ${r.username}`}
                            onClick={() => setConfirm({ title: `Forget ${r.username}?`, label: 'Forget', tone: 'warning', icon: FiTrash2,
                              action: () => api.delete(`/remembered-logins/${encodeURIComponent(r.userid)}`),
                              message: 'They can’t sign in during a Proxmox outage until they sign in once more while Proxmox is up. Their agents-only sessions end.',
                              done: `${r.username} forgotten.` })}
                            className={`${iconBtn} hover:text-red-600 hover:bg-red-50`}>
                            <Trash2 size={15} aria-hidden="true" />
                          </button>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}

      {creating && <CreateLocalDialog onClose={() => setCreating(false)} onDone={(m) => { addAlert(m, 'success'); void refresh(); }} />}
      {permsFor && <PermissionsDialog name={permsFor} agentsOnly onClose={() => setPermsFor(null)} addAlert={addAlert} />}
      {pwFor && <LocalPasswordDialog account={pwFor} onClose={() => setPwFor(null)} onDone={(m) => addAlert(m, 'success')} />}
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
    </>
  );
};

export default LocalAccountsSection;
