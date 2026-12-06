import { useState } from 'react';
import { Plus, Trash2, User, Users, KeyRound } from 'lucide-react';
import { useAccess } from '../../../../access';
import { usePveAction, type AddAlert } from '../../pveAdminApi';
import { Btn, Check, DataTable, Field, FormDialog, LoadError, Loading, Note, Pill, Section, inputCls, useConfirm, type Column } from '../../ui';
import { api, base, key, usePermissions, type AclRow, type StoragePermissions } from './storageApi';

/*
 * Permissions tab: who has which role on /storage/<id>. Entries set right here can be added and removed (admins);
 * the ones the storage inherits from '/' or '/storage' are listed read-only (change them under Datacenter →
 * Permissions). Proxmox only lists ACL entries the caller may change, so a non-admin may see fewer.
 */
const KIND_ICON = { user: User, group: Users, token: KeyRound } as const;
const KIND_LABEL = { user: 'User', group: 'Group', token: 'API token' } as const;

const who = (r: AclRow) => {
  const Icon = KIND_ICON[r.type] ?? User;
  return <span className="inline-flex items-center gap-1.5"><Icon size={13} aria-hidden="true" className="text-gray-400" />{r.ugid}</span>;
};

const PermissionsTab = ({ node, storage, addAlert }: { node: string; storage: string; addAlert: AddAlert }) => {
  const { isAdmin } = useAccess();
  const q = usePermissions(node, storage);
  const { run, busy } = usePveAction(addAlert);
  const [dialog, confirm] = useConfirm();
  const [adding, setAdding] = useState(false);
  const inv = [key(node, storage, 'permissions')];
  const path = `/storage/${storage}`;

  const columns: Column<AclRow>[] = [
    { key: 'ugid', label: 'User, group or token', render: who },
    { key: 'type', label: 'Kind', render: (r) => KIND_LABEL[r.type] ?? r.type },
    { key: 'role', label: 'Role' },
    { key: 'propagate', label: 'Propagate', render: (r) => (r.propagate ? <Pill tone="green">Yes</Pill> : <Pill>No</Pill>) },
  ];
  const inheritedCols: Column<AclRow>[] = [...columns, { key: 'path', label: 'Set on', render: (r) => <code>{r.path}</code> }];

  const remove = async (r: AclRow) => {
    if (!(await confirm({ title: `Remove ${r.role} for ${r.ugid}?`, confirmLabel: 'Remove',
      message: <>{KIND_LABEL[r.type]} <strong>{r.ugid}</strong> loses the role <strong>{r.role}</strong> on <code>{path}</code>.
        Roles it has elsewhere stay.</> }))) return;
    const id = `acl:${r.type}:${r.ugid}:${r.role}`;
    await run(id, () => api.delete(`${base(node, storage)}/permissions`, { params: { kind: r.type, ugid: r.ugid, role: r.role } }),
      { success: `Removed ${r.role} for ${r.ugid}`, failure: "Couldn't remove the permission", invalidate: inv });
  };

  if (q.error) return <LoadError error={q.error} what="the permissions" privilege="Permissions.Modify" path={path} />;
  if (q.isLoading || !q.data) return <Loading />;
  const d = q.data;
  return (
    <div className="lp-pst-stack">
      <Section
        title={<>Permissions on <code>{path}</code></>}
        description="Roles granted on this storage only."
        flush
        actions={<Btn icon={Plus} size="sm" tone="primary" disabled={!isAdmin} title={isAdmin ? undefined : 'Only an administrator can change this'}
                      onClick={() => setAdding(true)}>Add permission</Btn>}
      >
        <DataTable caption={`Permissions on ${path}`} columns={columns} rows={d.direct} rowKey={(r) => `${r.type}:${r.ugid}:${r.role}`}
                   empty="No permissions are set on this storage itself."
                   actions={(r) => (
                     <Btn size="sm" tone="ghost" icon={Trash2} disabled={!isAdmin} busy={busy(`acl:${r.type}:${r.ugid}:${r.role}`)}
                          aria-label={`Remove ${r.role} for ${r.ugid}`} title={isAdmin ? 'Remove' : 'Only an administrator can change this'}
                          onClick={() => void remove(r)}>Remove</Btn>
                   )} />
      </Section>
      <Section title="Inherited" description="Set on / or /storage with propagation on; change them under Datacenter → Permissions." flush>
        <DataTable caption="Inherited permissions" columns={inheritedCols} rows={d.inherited} rowKey={(r) => `${r.path}:${r.type}:${r.ugid}:${r.role}`}
                   empty="Nothing is inherited (or your account can't see it)." />
      </Section>
      {dialog}
      {adding && <AddDialog node={node} storage={storage} d={d} addAlert={addAlert} onClose={() => setAdding(false)} />}
    </div>
  );
};

const AddDialog = ({ node, storage, d, addAlert, onClose }: {
  node: string; storage: string; d: StoragePermissions; addAlert: AddAlert; onClose: () => void;
}) => {
  const { run, busy } = usePveAction(addAlert);
  const [kind, setKind] = useState<'user' | 'group' | 'token'>('group');
  const [ugid, setUgid] = useState('');
  const [role, setRole] = useState(d.roles.includes('PVEDatastoreUser') ? 'PVEDatastoreUser' : d.roles[0] ?? '');
  const [propagate, setPropagate] = useState(true);
  const options = kind === 'user' ? d.users : kind === 'group' ? d.groups : d.tokens;
  return (
    <FormDialog
      title={`Add a permission on /storage/${storage}`}
      submitLabel="Add"
      busy={busy('add')}
      onClose={onClose}
      onSubmit={async () => {
        if (!ugid || !role) return;
        if (await run('add', () => api.post(`${base(node, storage)}/permissions`, { kind, ugid, role, propagate }),
          { success: `${ugid} now has ${role} on ${storage}`, failure: "Couldn't add the permission",
            invalidate: [key(node, storage, 'permissions')] })) onClose();
      }}
    >
      <div className="lp-pa-form">
        <Field label="Kind">
          <select className={inputCls} value={kind} onChange={(e) => { setKind(e.target.value as typeof kind); setUgid(''); }}>
            <option value="group">Group</option>
            <option value="user">User</option>
            <option value="token">API token</option>
          </select>
        </Field>
        <Field label={KIND_LABEL[kind]}>
          <select className={inputCls} required value={ugid} onChange={(e) => setUgid(e.target.value)}>
            <option value="" disabled>Choose…</option>
            {options.map((o) => <option key={o} value={o}>{o}</option>)}
          </select>
        </Field>
        <Field label="Role" hint="PVEDatastoreUser = use it; PVEDatastoreAdmin = manage it; PVEAuditor = look only.">
          <select className={inputCls} required value={role} onChange={(e) => setRole(e.target.value)}>
            {d.roles.map((r) => <option key={r} value={r}>{r}</option>)}
          </select>
        </Field>
      </div>
      {!options.length && <Note tone="warn">Your account can’t list any {KIND_LABEL[kind].toLowerCase()}s.</Note>}
      <Check label="Propagate" checked={propagate} onChange={setPropagate} hint="Also applies below this path." />
    </FormDialog>
  );
};

export default PermissionsTab;
