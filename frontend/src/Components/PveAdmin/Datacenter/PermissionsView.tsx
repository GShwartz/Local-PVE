import { useId, useMemo, useState } from 'react';
import { Copy, FolderTree, KeyRound, ListChecks, Pencil, Plus, ShieldCheck, Trash2, User, Users } from 'lucide-react';
import api from '../../../api';
import { useAccess } from '../../../access';
import TabList, { tabDomId, type TabItem } from '../../common/Tabs';
import { setAdminTab, type AdminView } from '../adminNav';
import { enc, usePveAction, usePveQuery, type AddAlert } from '../pveAdminApi';
import {
  AdminPage, Btn, Check, DataTable, Empty, Field, FormDialog, LoadError, Loading, Note, Pill, RefreshButton,
  fmtTime, inputCls, useConfirm,
} from '../ui';

/*
 * Datacenter Management → Permissions: Proxmox's own users, API tokens, groups, pools, roles and the ACL
 * (who has which role where). User Management is the app's simplified view of the same users; this is the full one.
 * The backend refuses changes to root@pam, the app's service account, built-in roles and Local-PVE's lpve-* groups.
 */
interface PUser {
  userid: string; enable: boolean; expire: number; firstname?: string; lastname?: string; email?: string; comment?: string;
  groups: string[]; realm_type?: string; tokens: { tokenid: string; comment?: string; expire: number; privsep: boolean }[];
  protected?: string | null;
}
interface AccessData {
  users: PUser[];
  groups: { groupid: string; comment?: string; users: string[]; protected?: string | null }[];
  pools: { poolid: string; comment?: string }[];
  roles: { roleid: string; privs: string[]; special: boolean; protected?: string | null }[];
  acl: { path: string; kind: 'user' | 'group' | 'token'; ugid: string; role: string; propagate: boolean }[];
  realms: { realm: string; type: string; comment?: string }[];
  privileges: string[];
  me: string;
  service_user: string;
}

const KEY = ['dc-access'];
const BASE = '/pve/datacenter/access';
const TABS: TabItem[] = [
  { id: 'users', label: 'Users', icon: User },
  { id: 'tokens', label: 'API Tokens', icon: KeyRound },
  { id: 'groups', label: 'Groups', icon: Users },
  { id: 'pools', label: 'Pools', icon: FolderTree },
  { id: 'roles', label: 'Roles', icon: ListChecks },
  { id: 'acl', label: 'Permissions', icon: ShieldCheck },
];

const dateInput = (epoch: number) => (epoch ? new Date(epoch * 1000).toISOString().slice(0, 10) : '');
const fromDateInput = (v: string) => (v ? Math.floor(new Date(`${v}T23:59:59`).getTime() / 1000) : 0);

const PermissionsView = ({ view, addAlert }: { view: AdminView; addAlert: AddAlert }) => {
  const idPrefix = useId();
  const tab = TABS.some((t) => t.id === view.tab) ? view.tab! : 'users';
  const q = usePveQuery<AccessData>(KEY, BASE);

  return (
    <AdminPage
      title="Permissions"
      crumb="Datacenter"
      icon={KeyRound}
      subtitle="Proxmox users, API tokens, groups, pools, roles and who may do what where."
      actions={<RefreshButton onClick={() => void q.refetch()} busy={q.isFetching && !q.isLoading} />}
    >
      {q.error ? <LoadError error={q.error} what="users and permissions" privilege="Sys.Audit" path="/access" />
        : q.isLoading ? <Loading /> : (
        <section className="lp-pa-section">
          <TabList tabs={TABS} selected={tab} onSelect={setAdminTab} label="Permissions" idPrefix={idPrefix}
                   className="border-b border-gray-200 px-3" />
          <div role="tabpanel" aria-labelledby={tabDomId(idPrefix, tab)} className="p-4 space-y-4">
            {tab === 'users' && <UsersTab d={q.data!} addAlert={addAlert} />}
            {tab === 'tokens' && <TokensTab d={q.data!} addAlert={addAlert} />}
            {tab === 'groups' && <GroupsTab d={q.data!} addAlert={addAlert} />}
            {tab === 'pools' && <PoolsTab d={q.data!} addAlert={addAlert} />}
            {tab === 'roles' && <RolesTab d={q.data!} addAlert={addAlert} />}
            {tab === 'acl' && <AclTab d={q.data!} addAlert={addAlert} />}
          </div>
        </section>
      )}
    </AdminPage>
  );
};

// ── Users ────────────────────────────────────────────────────────────────────
const UsersTab = ({ d, addAlert }: { d: AccessData; addAlert: AddAlert }) => {
  const { isAdmin } = useAccess();
  const { run, busy } = usePveAction(addAlert);
  const [dialog, confirm] = useConfirm();
  const [edit, setEdit] = useState<PUser | 'new' | null>(null);
  const remove = async (u: PUser) => {
    if (!(await confirm({ title: `Remove ${u.userid}?`, confirmLabel: 'Remove',
      message: <>The user, their API tokens and their permissions are removed from Proxmox.</> }))) return;
    await run(`rm:${u.userid}`, () => api.delete(`${BASE}/users/${enc(u.userid)}`), { success: `${u.userid} removed`, failure: 'Remove failed', invalidate: [KEY] });
  };
  return (
    <>
      {dialog}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-xs text-gray-500">Realms: {d.realms.map((r) => `${r.realm} (${r.type})`).join(', ') || '—'}</p>
        {isAdmin && <Btn size="sm" tone="primary" icon={Plus} onClick={() => setEdit('new')}>Add user</Btn>}
      </div>
      <DataTable<PUser>
        caption="Proxmox users"
        rows={d.users}
        rowKey={(u) => u.userid}
        columns={[
          { key: 'userid', label: 'User', render: (u) => <span>{u.userid}{u.userid === d.me && <span className="ml-1 text-xs font-normal text-gray-500">(you)</span>}</span> },
          { key: 'name', label: 'Name', render: (u) => [u.firstname, u.lastname].filter(Boolean).join(' ') || '—' },
          { key: 'email', label: 'Email', render: (u) => u.email || '—' },
          { key: 'groups', label: 'Groups', render: (u) => u.groups.join(', ') || '—' },
          { key: 'enable', label: 'Status', render: (u) => (
            <span className="inline-flex flex-wrap gap-1">
              <Pill tone={u.enable ? 'green' : 'gray'}>{u.enable ? 'Enabled' : 'Disabled'}</Pill>
              {u.expire > 0 && <Pill tone={u.expire * 1000 < Date.now() ? 'red' : 'amber'} title="Expires">{fmtTime(u.expire)}</Pill>}
            </span>
          ) },
          { key: 'comment', label: 'Comment', render: (u) => u.comment || '—' },
        ]}
        actions={isAdmin ? (u) => u.protected ? <span className="text-xs text-gray-500" title={u.protected}>Managed elsewhere</span> : <>
          <Btn size="sm" tone="ghost" icon={Pencil} onClick={() => setEdit(u)} aria-label={`Edit ${u.userid}`}>Edit</Btn>
          {u.userid !== d.me && <Btn size="sm" tone="ghost" icon={Trash2} busy={busy(`rm:${u.userid}`)} onClick={() => void remove(u)} aria-label={`Remove ${u.userid}`}>Remove</Btn>}
        </> : undefined}
      />
      {edit && <UserDialog user={edit === 'new' ? null : edit} d={d} addAlert={addAlert} onClose={() => setEdit(null)} />}
    </>
  );
};

const UserDialog = ({ user, d, addAlert, onClose }: { user: PUser | null; d: AccessData; addAlert: AddAlert; onClose: () => void }) => {
  const [name, setName] = useState('');
  const [realm, setRealm] = useState(d.realms.find((r) => r.type === 'pve')?.realm ?? 'pve');
  const [pw, setPw] = useState({ a: '', b: '' });
  const [f, setF] = useState({
    firstname: user?.firstname ?? '', lastname: user?.lastname ?? '', email: user?.email ?? '', comment: user?.comment ?? '',
    groups: user?.groups ?? [], enable: user?.enable ?? true, expire: dateInput(user?.expire ?? 0),
  });
  const { run, busy } = usePveAction(addAlert);
  const isPve = (user ? user.realm_type : d.realms.find((r) => r.realm === realm)?.type) === 'pve';
  const save = async () => {
    if (!user && isPve && pw.a !== pw.b) { addAlert('The passwords don’t match', 'error'); return; }
    const body = { ...f, expire: fromDateInput(f.expire), ...(user ? {} : { userid: `${name}@${realm}`, password: isPve ? pw.a : undefined }) };
    const ok = await run('save', () => user ? api.put(`${BASE}/users/${enc(user.userid)}`, body) : api.post(`${BASE}/users`, body), {
      success: user ? `${user.userid} saved` : `${name}@${realm} created`, failure: 'Save failed', invalidate: [KEY],
    });
    if (ok) onClose();
  };
  return (
    <FormDialog title={user ? `Edit ${user.userid}` : 'Add user'} submitLabel={user ? 'Save' : 'Add'} onClose={onClose} onSubmit={save} busy={busy('save')} wide>
      <div className="lp-pa-form">
        {!user && <>
          <Field label="User name"><input className={inputCls} required pattern="[^\s:/@]{1,64}" value={name} onChange={(e) => setName(e.target.value)} /></Field>
          <Field label="Realm">
            <select className={inputCls} value={realm} onChange={(e) => setRealm(e.target.value)}>
              {d.realms.map((r) => <option key={r.realm} value={r.realm}>{r.realm} ({r.type})</option>)}
            </select>
          </Field>
          {isPve ? <>
            <Field label="Password" hint="At least 8 characters"><input className={inputCls} type="password" required minLength={8} autoComplete="new-password" value={pw.a} onChange={(e) => setPw({ ...pw, a: e.target.value })} /></Field>
            <Field label="Repeat password"><input className={inputCls} type="password" required minLength={8} autoComplete="new-password" value={pw.b} onChange={(e) => setPw({ ...pw, b: e.target.value })} /></Field>
          </> : <div className="lp-pa-field-wide"><Note>Users of this realm sign in with the realm's own password (e.g. the Linux account for pam); the user must exist there.</Note></div>}
        </>}
        <Field label="First name"><input className={inputCls} maxLength={64} value={f.firstname} onChange={(e) => setF({ ...f, firstname: e.target.value })} /></Field>
        <Field label="Last name"><input className={inputCls} maxLength={64} value={f.lastname} onChange={(e) => setF({ ...f, lastname: e.target.value })} /></Field>
        <Field label="Email"><input className={inputCls} type="email" value={f.email} onChange={(e) => setF({ ...f, email: e.target.value })} /></Field>
        <Field label="Expires" hint="Empty = never"><input className={inputCls} type="date" value={f.expire} onChange={(e) => setF({ ...f, expire: e.target.value })} /></Field>
        <Field label="Comment" wide><input className={inputCls} maxLength={200} value={f.comment} onChange={(e) => setF({ ...f, comment: e.target.value })} /></Field>
        <fieldset className="lp-pa-field lp-pa-field-wide">
          <legend className="lp-pa-field-label mb-1">Groups</legend>
          {d.groups.length ? (
            <div className="flex flex-wrap gap-x-4 gap-y-1.5">
              {d.groups.map((g) => <Check key={g.groupid} label={g.groupid} checked={f.groups.includes(g.groupid)}
                onChange={(on) => setF({ ...f, groups: on ? [...f.groups, g.groupid] : f.groups.filter((x) => x !== g.groupid) })} />)}
            </div>
          ) : <Empty>No groups.</Empty>}
        </fieldset>
        <Check label="Enabled" checked={f.enable} onChange={(v) => setF({ ...f, enable: v })} disabled={user?.userid === d.me} />
      </div>
    </FormDialog>
  );
};

// ── API tokens ───────────────────────────────────────────────────────────────
const TokensTab = ({ d, addAlert }: { d: AccessData; addAlert: AddAlert }) => {
  const { isAdmin } = useAccess();
  const { run, busy } = usePveAction(addAlert);
  const [dialog, confirm] = useConfirm();
  const [adding, setAdding] = useState(false);
  const rows = d.users.flatMap((u) => u.tokens.map((t) => ({ ...t, userid: u.userid })));
  const remove = async (r: { userid: string; tokenid: string }) => {
    if (!(await confirm({ title: `Remove token ${r.userid}!${r.tokenid}?`, confirmLabel: 'Remove',
      message: <>Anything that uses this token stops working at once.</> }))) return;
    await run(`rm:${r.userid}!${r.tokenid}`, () => api.delete(`${BASE}/users/${enc(r.userid)}/tokens/${enc(r.tokenid)}`),
      { success: 'Token removed', failure: 'Remove failed', invalidate: [KEY] });
  };
  return (
    <>
      {dialog}
      <div className="flex justify-end">{isAdmin && <Btn size="sm" tone="primary" icon={Plus} onClick={() => setAdding(true)}>Add token</Btn>}</div>
      <DataTable
        caption="API tokens"
        rows={rows}
        rowKey={(r) => `${r.userid}!${r.tokenid}`}
        empty="No API tokens."
        columns={[
          { key: 'id', label: 'Token', render: (r) => <code className="text-xs">{r.userid}!{r.tokenid}</code> },
          { key: 'privsep', label: 'Privileges', render: (r) => r.privsep ? 'Own permissions only' : <Pill tone="amber">Same as the user</Pill> },
          { key: 'expire', label: 'Expires', render: (r) => r.expire ? fmtTime(r.expire) : 'Never' },
          { key: 'comment', label: 'Comment', render: (r) => r.comment || '—' },
        ]}
        actions={isAdmin ? (r) => <Btn size="sm" tone="ghost" icon={Trash2} busy={busy(`rm:${r.userid}!${r.tokenid}`)} onClick={() => void remove(r)} aria-label="Remove token">Remove</Btn> : undefined}
      />
      {adding && <TokenDialog d={d} addAlert={addAlert} onClose={() => setAdding(false)} />}
    </>
  );
};

const TokenDialog = ({ d, addAlert, onClose }: { d: AccessData; addAlert: AddAlert; onClose: () => void }) => {
  const users = d.users.filter((u) => u.userid !== d.service_user);
  const [userid, setUserid] = useState(users[0]?.userid ?? '');
  const [tokenid, setTokenid] = useState('');
  const [privsep, setPrivsep] = useState(true);
  const [expire, setExpire] = useState('');
  const [comment, setComment] = useState('');
  const [secret, setSecret] = useState<{ id: string; value: string } | null>(null);
  const { run, busy } = usePveAction(addAlert);

  if (secret) {
    return (
      <FormDialog title="Token created" submitLabel="Done" onSubmit={onClose} onClose={onClose} info>
        <Note tone="warn">Copy the secret now: Proxmox shows it only once and the app doesn't keep it.</Note>
        <Field label="Token ID"><input className={inputCls} readOnly value={secret.id} /></Field>
        <Field label="Secret">
          <div className="flex gap-2">
            <input className={inputCls} readOnly value={secret.value} onFocus={(e) => e.target.select()} />
            <Btn size="sm" icon={Copy} onClick={() => { void navigator.clipboard?.writeText(secret.value).then(() => addAlert('Secret copied', 'success')); }}>Copy</Btn>
          </div>
        </Field>
        <p className="text-xs text-gray-500">Use it as the header <code>Authorization: PVEAPIToken={secret.id}=&lt;secret&gt;</code>.</p>
      </FormDialog>
    );
  }
  return (
    <FormDialog title="Add API token" submitLabel="Create" onClose={onClose} busy={busy('save')}
      onSubmit={async () => {
        let created: { full_tokenid: string; value: string } | null = null;
        await run('save', async () => {
          const r = await api.post(`${BASE}/users/${enc(userid)}/tokens/${enc(tokenid)}`, { privsep, expire: fromDateInput(expire), comment });
          created = r.data;
        }, { failure: 'Creating the token failed', invalidate: [KEY] });
        if (created) setSecret({ id: (created as any).full_tokenid, value: (created as any).value });
      }}>
      <Field label="User">
        <select className={inputCls} value={userid} onChange={(e) => setUserid(e.target.value)} required>
          {users.map((u) => <option key={u.userid} value={u.userid}>{u.userid}</option>)}
        </select>
      </Field>
      <Field label="Token ID" hint="Letters, digits, '.', '-', '_'"><input className={inputCls} required pattern="[A-Za-z][A-Za-z0-9.\-_]{1,63}" value={tokenid} onChange={(e) => setTokenid(e.target.value)} /></Field>
      <Check label="Separate privileges" checked={privsep} onChange={setPrivsep}
             hint="On: the token has only the permissions you give it (Permissions tab). Off: it can do everything the user can." />
      <Field label="Expires" hint="Empty = never"><input className={inputCls} type="date" value={expire} onChange={(e) => setExpire(e.target.value)} /></Field>
      <Field label="Comment"><input className={inputCls} maxLength={200} value={comment} onChange={(e) => setComment(e.target.value)} /></Field>
    </FormDialog>
  );
};

// ── Groups ───────────────────────────────────────────────────────────────────
const GroupsTab = ({ d, addAlert }: { d: AccessData; addAlert: AddAlert }) => {
  const { isAdmin } = useAccess();
  const { run, busy } = usePveAction(addAlert);
  const [dialog, confirm] = useConfirm();
  const [edit, setEdit] = useState<{ groupid: string; comment?: string } | 'new' | null>(null);
  const remove = async (g: { groupid: string }) => {
    if (!(await confirm({ title: `Remove group ${g.groupid}?`, confirmLabel: 'Remove', message: <>Its members lose the permissions they had through it.</> }))) return;
    await run(`rm:${g.groupid}`, () => api.delete(`${BASE}/groups/${enc(g.groupid)}`), { success: 'Group removed', failure: 'Remove failed', invalidate: [KEY] });
  };
  return (
    <>
      {dialog}
      <div className="flex justify-end">{isAdmin && <Btn size="sm" tone="primary" icon={Plus} onClick={() => setEdit('new')}>Add group</Btn>}</div>
      <DataTable
        caption="Groups"
        rows={d.groups}
        rowKey={(g) => g.groupid}
        empty="No groups."
        columns={[
          { key: 'groupid', label: 'Group' },
          { key: 'users', label: 'Members', render: (g) => g.users.join(', ') || '—' },
          { key: 'comment', label: 'Comment', render: (g) => g.comment || '—' },
        ]}
        actions={isAdmin ? (g) => <>
          <Btn size="sm" tone="ghost" icon={Pencil} onClick={() => setEdit(g)} aria-label={`Edit ${g.groupid}`}>Edit</Btn>
          {g.protected ? <span className="text-xs text-gray-500" title={g.protected}>Managed by Local-PVE</span>
            : <Btn size="sm" tone="ghost" icon={Trash2} busy={busy(`rm:${g.groupid}`)} onClick={() => void remove(g)} aria-label={`Remove ${g.groupid}`}>Remove</Btn>}
        </> : undefined}
      />
      {edit && <SimpleDialog kind="group" item={edit === 'new' ? null : { id: edit.groupid, comment: edit.comment }} addAlert={addAlert} onClose={() => setEdit(null)} />}
    </>
  );
};

/** Create or rename-free edit of a group or pool: an ID and a comment. */
const SimpleDialog = ({ kind, item, addAlert, onClose }: { kind: 'group' | 'pool'; item: { id: string; comment?: string } | null; addAlert: AddAlert; onClose: () => void }) => {
  const [id, setId] = useState(item?.id ?? '');
  const [comment, setComment] = useState(item?.comment ?? '');
  const { run, busy } = usePveAction(addAlert);
  const path = kind === 'group' ? 'groups' : 'pools';
  const idKey = kind === 'group' ? 'groupid' : 'poolid';
  return (
    <FormDialog title={item ? `Edit ${kind} ${item.id}` : `Add ${kind}`} submitLabel={item ? 'Save' : 'Add'} onClose={onClose} busy={busy('save')}
      onSubmit={async () => {
        const ok = await run('save', () => item ? api.put(`${BASE}/${path}/${enc(item.id)}`, { comment }) : api.post(`${BASE}/${path}`, { [idKey]: id, comment }),
          { success: item ? 'Saved' : `${kind === 'group' ? 'Group' : 'Pool'} ${id} added`, failure: 'Save failed', invalidate: [KEY] });
        if (ok) onClose();
      }}>
      {!item && <Field label={kind === 'group' ? 'Group name' : 'Pool name'}><input className={inputCls} required pattern={kind === 'group' ? '[A-Za-z0-9.\\-_]{1,64}' : '[A-Za-z0-9.\\-_][A-Za-z0-9.\\-_/]{0,63}'} value={id} onChange={(e) => setId(e.target.value)} /></Field>}
      <Field label="Comment"><input className={inputCls} maxLength={200} value={comment} onChange={(e) => setComment(e.target.value)} /></Field>
    </FormDialog>
  );
};

// ── Pools ────────────────────────────────────────────────────────────────────
interface PoolMember { id: string; type: string; vmid?: number; storage?: string; name?: string; node?: string }

const PoolsTab = ({ d, addAlert }: { d: AccessData; addAlert: AddAlert }) => {
  const { isAdmin } = useAccess();
  const { run, busy } = usePveAction(addAlert);
  const [dialog, confirm] = useConfirm();
  const [edit, setEdit] = useState<{ poolid: string; comment?: string } | 'new' | null>(null);
  const [members, setMembers] = useState<string | null>(null);
  const remove = async (p: { poolid: string }) => {
    if (!(await confirm({ title: `Remove pool ${p.poolid}?`, confirmLabel: 'Remove', message: <>Proxmox removes only an empty pool; take its members out first.</> }))) return;
    await run(`rm:${p.poolid}`, () => api.delete(`${BASE}/pools/${enc(p.poolid)}`), { success: 'Pool removed', failure: 'Remove failed', invalidate: [KEY] });
  };
  return (
    <>
      {dialog}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-xs text-gray-500">A pool groups VMs, containers and storages so one permission covers them all (path /pool/&lt;name&gt;).</p>
        {isAdmin && <Btn size="sm" tone="primary" icon={Plus} onClick={() => setEdit('new')}>Add pool</Btn>}
      </div>
      <DataTable
        caption="Resource pools"
        rows={d.pools}
        rowKey={(p) => p.poolid}
        empty="No pools."
        columns={[{ key: 'poolid', label: 'Pool' }, { key: 'comment', label: 'Comment', render: (p) => p.comment || '—' }]}
        actions={(p) => <>
          <Btn size="sm" tone="ghost" icon={FolderTree} onClick={() => setMembers(p.poolid)}>Members</Btn>
          {isAdmin && <>
            <Btn size="sm" tone="ghost" icon={Pencil} onClick={() => setEdit(p)} aria-label={`Edit ${p.poolid}`}>Edit</Btn>
            <Btn size="sm" tone="ghost" icon={Trash2} busy={busy(`rm:${p.poolid}`)} onClick={() => void remove(p)} aria-label={`Remove ${p.poolid}`}>Remove</Btn>
          </>}
        </>}
      />
      {edit && <SimpleDialog kind="pool" item={edit === 'new' ? null : { id: edit.poolid, comment: edit.comment }} addAlert={addAlert} onClose={() => setEdit(null)} />}
      {members && <PoolMembersDialog poolid={members} addAlert={addAlert} onClose={() => setMembers(null)} />}
    </>
  );
};

const PoolMembersDialog = ({ poolid, addAlert, onClose }: { poolid: string; addAlert: AddAlert; onClose: () => void }) => {
  const { isAdmin } = useAccess();
  const q = usePveQuery<{ members: PoolMember[] }>(['dc-pool', poolid], `${BASE}/pools/${enc(poolid)}`);
  const guests = usePveQuery<{ guests: { vmid: number; name?: string; type: string }[]; storages: string[] }>(['dc-backup'], '/pve/datacenter/backup');
  const storages = usePveQuery<{ storages: { storage: string }[] }>(['dc-storage'], '/pve/datacenter/storage');
  const { run, busy } = usePveAction(addAlert);
  const [vm, setVm] = useState('');
  const [st, setSt] = useState('');
  const inPool = new Set((q.data?.members ?? []).map((m) => m.vmid ?? m.storage));
  const change = (body: Record<string, unknown>, label: string) =>
    run(label, () => api.put(`${BASE}/pools/${enc(poolid)}`, body), { success: 'Pool changed', failure: 'Change failed', invalidate: [['dc-pool', poolid]] });
  return (
    <FormDialog title={`Pool ${poolid}`} submitLabel="Close" onSubmit={onClose} onClose={onClose} wide info>
      {q.isLoading ? <Loading /> : q.error ? <LoadError error={q.error} what="the pool" /> : (
        <DataTable<PoolMember>
          caption="Pool members"
          rows={q.data!.members}
          rowKey={(m) => m.id}
          empty="The pool is empty."
          columns={[
            { key: 'id', label: 'Member', render: (m) => m.vmid ? `${m.vmid}${m.name ? ` (${m.name})` : ''}` : m.storage ?? m.id },
            { key: 'type', label: 'Type', render: (m) => m.type === 'qemu' ? 'VM' : m.type === 'lxc' ? 'Container' : m.type },
            { key: 'node', label: 'Node', render: (m) => m.node ?? '—' },
          ]}
          actions={isAdmin ? (m) => <Btn size="sm" tone="ghost" icon={Trash2} busy={busy(`rm:${m.id}`)}
            onClick={() => void change(m.vmid ? { vms: [m.vmid], remove: true } : { storage: [m.storage], remove: true }, `rm:${m.id}`)}>Take out</Btn> : undefined}
        />
      )}
      {isAdmin && (
        <div className="lp-pa-form">
          <Field label="Add a VM or container">
            <div className="flex gap-2">
              <select className={inputCls} value={vm} onChange={(e) => setVm(e.target.value)}>
                <option value="">Pick…</option>
                {(guests.data?.guests ?? []).filter((g) => !inPool.has(g.vmid)).map((g) => <option key={g.vmid} value={g.vmid}>{g.vmid}{g.name ? ` (${g.name})` : ''}</option>)}
              </select>
              <Btn size="sm" disabled={!vm} busy={busy('add-vm')} onClick={() => void change({ vms: [Number(vm)] }, 'add-vm').then(() => setVm(''))}>Add</Btn>
            </div>
          </Field>
          <Field label="Add a storage">
            <div className="flex gap-2">
              <select className={inputCls} value={st} onChange={(e) => setSt(e.target.value)}>
                <option value="">Pick…</option>
                {(storages.data?.storages ?? []).filter((s) => !inPool.has(s.storage)).map((s) => <option key={s.storage} value={s.storage}>{s.storage}</option>)}
              </select>
              <Btn size="sm" disabled={!st} busy={busy('add-st')} onClick={() => void change({ storage: [st] }, 'add-st').then(() => setSt(''))}>Add</Btn>
            </div>
          </Field>
        </div>
      )}
    </FormDialog>
  );
};

// ── Roles ────────────────────────────────────────────────────────────────────
const RolesTab = ({ d, addAlert }: { d: AccessData; addAlert: AddAlert }) => {
  const { isAdmin } = useAccess();
  const { run, busy } = usePveAction(addAlert);
  const [dialog, confirm] = useConfirm();
  const [edit, setEdit] = useState<{ roleid: string; privs: string[] } | 'new' | null>(null);
  const remove = async (r: { roleid: string }) => {
    if (!(await confirm({ title: `Remove role ${r.roleid}?`, confirmLabel: 'Remove', message: <>Permissions that use it are removed too.</> }))) return;
    await run(`rm:${r.roleid}`, () => api.delete(`${BASE}/roles/${enc(r.roleid)}`), { success: 'Role removed', failure: 'Remove failed', invalidate: [KEY] });
  };
  return (
    <>
      {dialog}
      <div className="flex justify-end">{isAdmin && <Btn size="sm" tone="primary" icon={Plus} onClick={() => setEdit('new')}>Add role</Btn>}</div>
      <DataTable
        caption="Roles"
        rows={d.roles}
        rowKey={(r) => r.roleid}
        columns={[
          { key: 'roleid', label: 'Role', render: (r) => <span>{r.roleid} {r.special && <Pill>Built-in</Pill>}</span> },
          { key: 'privs', label: 'Privileges', render: (r) => <span className="text-xs break-words">{r.privs.join(', ') || '—'}</span> },
        ]}
        actions={isAdmin ? (r) => r.protected ? null : <>
          <Btn size="sm" tone="ghost" icon={Pencil} onClick={() => setEdit(r)} aria-label={`Edit ${r.roleid}`}>Edit</Btn>
          <Btn size="sm" tone="ghost" icon={Trash2} busy={busy(`rm:${r.roleid}`)} onClick={() => void remove(r)} aria-label={`Remove ${r.roleid}`}>Remove</Btn>
        </> : undefined}
      />
      {edit && <RoleDialog role={edit === 'new' ? null : edit} d={d} addAlert={addAlert} onClose={() => setEdit(null)} />}
    </>
  );
};

const RoleDialog = ({ role, d, addAlert, onClose }: { role: { roleid: string; privs: string[] } | null; d: AccessData; addAlert: AddAlert; onClose: () => void }) => {
  const [id, setId] = useState(role?.roleid ?? '');
  const [privs, setPrivs] = useState<string[]>(role?.privs ?? []);
  const { run, busy } = usePveAction(addAlert);
  const groups = useMemo(() => {
    const m = new Map<string, string[]>();
    d.privileges.forEach((p) => { const g = p.split('.')[0]; m.set(g, [...(m.get(g) ?? []), p]); });
    return [...m.entries()];
  }, [d.privileges]);
  return (
    <FormDialog title={role ? `Edit role ${role.roleid}` : 'Add role'} submitLabel={role ? 'Save' : 'Add'} onClose={onClose} busy={busy('save')} wide
      onSubmit={async () => {
        if (!privs.length) { addAlert('Pick at least one privilege', 'error'); return; }
        const ok = await run('save', () => role ? api.put(`${BASE}/roles/${enc(role.roleid)}`, { privs }) : api.post(`${BASE}/roles`, { roleid: id, privs }),
          { success: role ? 'Role saved' : `Role ${id} added`, failure: 'Save failed', invalidate: [KEY] });
        if (ok) onClose();
      }}>
      {!role && <Field label="Role name"><input className={inputCls} required pattern="[A-Za-z0-9.\-_]{1,64}" value={id} onChange={(e) => setId(e.target.value)} /></Field>}
      <div className="grid gap-3 grid-cols-[repeat(auto-fill,minmax(15rem,1fr))]">
        {groups.map(([g, list]) => (
          <fieldset key={g} className="lp-pa-field">
            <legend className="lp-pa-field-label mb-1">{g}</legend>
            {list.map((p) => <Check key={p} label={p.slice(g.length + 1)} checked={privs.includes(p)}
              onChange={(on) => setPrivs(on ? [...privs, p] : privs.filter((x) => x !== p))} />)}
          </fieldset>
        ))}
      </div>
    </FormDialog>
  );
};

// ── ACL ──────────────────────────────────────────────────────────────────────
const AclTab = ({ d, addAlert }: { d: AccessData; addAlert: AddAlert }) => {
  const { isAdmin } = useAccess();
  const { run, busy } = usePveAction(addAlert);
  const [dialog, confirm] = useConfirm();
  const [adding, setAdding] = useState(false);
  const key = (a: AccessData['acl'][number]) => `${a.path}|${a.kind}|${a.ugid}|${a.role}`;
  const remove = async (a: AccessData['acl'][number]) => {
    if (!(await confirm({ title: 'Remove this permission?', confirmLabel: 'Remove',
      message: <>{a.ugid} loses the {a.role} role on {a.path}.</> }))) return;
    await run(key(a), () => api.delete(`${BASE}/acl`, { data: { path: a.path, kind: a.kind, ugid: a.ugid, role: a.role } }),
      { success: 'Permission removed', failure: 'Remove failed', invalidate: [KEY] });
  };
  return (
    <>
      {dialog}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-xs text-gray-500">Who has which role on which path. "Propagate" passes it down to everything under the path.</p>
        {isAdmin && <Btn size="sm" tone="primary" icon={Plus} onClick={() => setAdding(true)}>Add permission</Btn>}
      </div>
      <DataTable
        caption="Permissions (ACL)"
        rows={d.acl}
        rowKey={key}
        empty="No permissions."
        columns={[
          { key: 'path', label: 'Path', render: (a) => <code className="text-xs">{a.path}</code> },
          { key: 'ugid', label: 'User / group / token', render: (a) => <span>{a.ugid} <Pill>{a.kind}</Pill></span> },
          { key: 'role', label: 'Role' },
          { key: 'propagate', label: 'Propagate', render: (a) => (a.propagate ? 'Yes' : 'No') },
        ]}
        actions={isAdmin ? (a) => (a.ugid === d.service_user || a.ugid === 'root@pam' || (a.ugid.startsWith('lpve-') && a.path === '/'))
          ? <span className="text-xs text-gray-500">Managed elsewhere</span>
          : <Btn size="sm" tone="ghost" icon={Trash2} busy={busy(key(a))} onClick={() => void remove(a)} aria-label="Remove permission">Remove</Btn> : undefined}
      />
      {adding && <AclDialog d={d} addAlert={addAlert} onClose={() => setAdding(false)} />}
    </>
  );
};

const AclDialog = ({ d, addAlert, onClose }: { d: AccessData; addAlert: AddAlert; onClose: () => void }) => {
  const [kind, setKind] = useState<'group' | 'user' | 'token'>('group');
  const tokens = d.users.flatMap((u) => u.tokens.map((t) => `${u.userid}!${t.tokenid}`));
  const whoOptions = kind === 'group' ? d.groups.map((g) => g.groupid) : kind === 'user' ? d.users.filter((u) => !u.protected).map((u) => u.userid) : tokens;
  const [who, setWho] = useState('');
  const [path, setPath] = useState('/');
  const [role, setRole] = useState('PVEAuditor');
  const [propagate, setPropagate] = useState(true);
  const { run, busy } = usePveAction(addAlert);
  return (
    <FormDialog title="Add permission" submitLabel="Add" onClose={onClose} busy={busy('save')}
      onSubmit={async () => {
        const ok = await run('save', () => api.put(`${BASE}/acl`, { path, kind, ugid: who || whoOptions[0], role, propagate }),
          { success: 'Permission added', failure: 'Adding the permission failed', invalidate: [KEY] });
        if (ok) onClose();
      }}>
      <Field label="Path" hint="/, /vms/100, /storage/local, /pool/<name>, /nodes/pve, /sdn/zones/localnetwork">
        <input className={inputCls} required pattern="/([A-Za-z0-9.\-_]+(/[A-Za-z0-9.\-_]+)*)?" value={path} onChange={(e) => setPath(e.target.value)} list="lp-pa-acl-paths" />
        <datalist id="lp-pa-acl-paths">
          {['/', '/vms', '/storage', '/nodes', '/pool', '/sdn/zones/localnetwork', '/access'].map((p) => <option key={p} value={p} />)}
          {d.pools.map((p) => <option key={p.poolid} value={`/pool/${p.poolid}`} />)}
        </datalist>
      </Field>
      <Field label="For">
        <select className={inputCls} value={kind} onChange={(e) => { setKind(e.target.value as typeof kind); setWho(''); }}>
          <option value="group">A group</option><option value="user">A user</option><option value="token" disabled={!tokens.length}>An API token</option>
        </select>
      </Field>
      <Field label={kind === 'group' ? 'Group' : kind === 'user' ? 'User' : 'Token'}>
        <select className={inputCls} required value={who || whoOptions[0] || ''} onChange={(e) => setWho(e.target.value)}>
          {whoOptions.map((w) => <option key={w} value={w}>{w}</option>)}
        </select>
      </Field>
      <Field label="Role">
        <select className={inputCls} value={role} onChange={(e) => setRole(e.target.value)}>
          {d.roles.map((r) => <option key={r.roleid} value={r.roleid}>{r.roleid}</option>)}
        </select>
      </Field>
      <Check label="Propagate" checked={propagate} onChange={setPropagate} hint="Also applies to everything under the path." />
    </FormDialog>
  );
};

export default PermissionsView;
