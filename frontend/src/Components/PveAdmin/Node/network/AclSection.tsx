import { useState } from 'react';
import { KeyRound, Plus, Trash2, User, Users } from 'lucide-react';
import { Btn, Check, DataTable, Field, FormDialog, LoadError, Loading, Pill, Section, inputCls, useConfirm, type Column } from '../../ui';
import { errorText, usePveAction, type AddAlert } from '../../pveAdminApi';
import { useAccess } from '../../../../access';
import {
  aclKey, aclScope, netApi, useAclChoices, useZoneAcl, type AclBody, type AclEntry, type NetBridge,
} from './networkApi';

/*
 * Permissions on the zone: Proxmox ACL entries on /sdn/zones/<zone>, on a bridge (/sdn/zones/<zone>/<bridge>)
 * or a bridge VLAN (…/<bridge>/<tag>), plus the propagating entries above it (/, /sdn, /sdn/zones) shown as
 * inherited (changed in Datacenter → Permissions, not here). Add/remove: admins with Permissions.Modify.
 */

const KIND_ICON = { user: User, group: Users, token: KeyRound } as const;
const KIND_LABEL = { user: 'User', group: 'Group', token: 'API token' } as const;

const AclSection = ({
  node, zone, bridges, canModify, addAlert,
}: {
  node: string;
  zone: string;
  bridges: NetBridge[];
  canModify: boolean;
  addAlert: AddAlert;
}) => {
  const { isAdmin } = useAccess();
  const acl = useZoneAcl(node, zone);
  const { run, busy } = usePveAction(addAlert);
  const [dialog, confirm] = useConfirm();
  const [adding, setAdding] = useState(false);
  const writable = isAdmin && canModify;
  const offTitle = !isAdmin ? 'Only an administrator can change permissions' : !canModify ? 'Your Proxmox account lacks Permissions.Modify here' : undefined;

  const rowId = (e: AclEntry) => `${e.path}|${e.type}|${e.ugid}|${e.roleid}`;

  const remove = async (e: AclEntry) => {
    const ok = await confirm({
      title: 'Remove this permission?',
      message: <>Remove role <strong>{e.roleid}</strong> for {KIND_LABEL[e.type].toLowerCase()} <strong>{e.ugid}</strong> on <code>{e.path}</code>?</>,
      confirmLabel: 'Remove permission',
    });
    if (!ok) return;
    await run(`acl:${rowId(e)}`, () => netApi.removeAcl(node, zone, e), {
      success: `Removed ${e.roleid} for ${e.ugid} on ${e.path}`, failure: 'Could not remove the permission', invalidate: [aclKey(node, zone)],
    });
  };

  const cols: Column<AclEntry>[] = [
    { key: 'ugid', label: 'Who', render: (e) => { const I = KIND_ICON[e.type] ?? User; return <span className="inline-flex items-center gap-1.5"><I size={14} aria-hidden="true" /><span>{e.ugid}</span><span className="sr-only"> ({KIND_LABEL[e.type]})</span></span>; } },
    { key: 'type', label: 'Kind', render: (e) => KIND_LABEL[e.type] ?? e.type },
    { key: 'roleid', label: 'Role' },
    { key: 'path', label: 'Applies to', render: (e) => <span title={e.path}>{aclScope(e.path, zone)}</span> },
    { key: 'propagate', label: 'Propagate', render: (e) => (e.propagate ? 'Yes' : 'No') },
    { key: 'source', label: 'Source', render: (e) => (e.inherited ? <Pill tone="gray" title="Set higher up; change it in Datacenter → Permissions">Inherited from {e.path}</Pill> : <Pill tone="blue">This zone</Pill>) },
  ];

  const entries = acl.data?.entries ?? [];
  return (
    <Section
      title="Permissions"
      description={<>Who may see and use this zone and its bridges (ACL path <code>/sdn/zones/{zone}</code>). Proxmox lists only entries your account may change.</>}
      actions={<Btn icon={Plus} size="sm" disabled={!writable} title={offTitle} onClick={() => setAdding(true)}>Add permission</Btn>}
      flush
    >
      {acl.isLoading ? <div className="lp-pa-section-body"><Loading what="Loading permissions…" /></div>
        : acl.isError ? <div className="lp-pa-section-body"><LoadError error={acl.error} what="the permissions" privilege="Permissions.Modify" path={`/sdn/zones/${zone}`} /></div>
          : (
            <DataTable
              caption={`Permissions on zone ${zone}`}
              columns={cols}
              rows={entries}
              rowKey={rowId}
              empty="No permissions set on this zone or above it."
              actions={(e) => (e.inherited ? <span className="text-xs text-gray-400">—</span> : (
                <Btn icon={Trash2} size="sm" tone="ghost" busy={busy(`acl:${rowId(e)}`)} disabled={!writable} title={offTitle ?? 'Remove'}
                     aria-label={`Remove ${e.roleid} for ${e.ugid} on ${aclScope(e.path, zone)}`} onClick={() => void remove(e)}>Remove</Btn>
              ))}
            />
          )}
      {dialog}
      {adding && (
        <AddAclDialog node={node} zone={zone} bridges={bridges} onClose={() => setAdding(false)}
                      onAdded={(msg) => { setAdding(false); addAlert(msg, 'success'); void acl.refetch(); }} />
      )}
    </Section>
  );
};

const AddAclDialog = ({
  node, zone, bridges, onClose, onAdded,
}: {
  node: string; zone: string; bridges: NetBridge[]; onClose: () => void; onAdded: (msg: string) => void;
}) => {
  const choices = useAclChoices(node, true);
  const [scope, setScope] = useState('');
  const [vlan, setVlan] = useState('');
  const [kind, setKind] = useState<AclBody['kind']>('group');
  const [ugid, setUgid] = useState('');
  const [role, setRole] = useState('PVESDNUser');
  const [propagate, setPropagate] = useState(true);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const data = choices.data;
  const who = kind === 'user' ? data?.users : kind === 'group' ? data?.groups : data?.tokens;
  const sdnRoles = (data?.roles ?? []).filter((r) => r.sdn.length);
  const otherRoles = (data?.roles ?? []).filter((r) => !r.sdn.length);

  const submit = async () => {
    setBusy(true);
    setErr(null);
    const body: AclBody = { kind, ugid, roles: role, propagate, ...(scope ? { bridge: scope } : {}), ...(scope && vlan ? { vlan } : {}) };
    try {
      await netApi.addAcl(node, zone, body);
      onAdded(`Gave ${ugid} the ${role} role on ${scope ? (vlan ? `${scope} VLAN ${vlan}` : scope) : `zone ${zone}`}`);
    } catch (e) {
      setErr(errorText(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <FormDialog title={`Add a permission on ${zone}`} submitLabel="Add permission" onSubmit={submit} onClose={onClose} busy={busy}>
      {err && <div className="lp-pa-note lp-pa-note-error" role="alert"><p><span className="sr-only">Error: </span>{err}</p></div>}
      {choices.isError && <LoadError error={choices.error} what="the users, groups and roles" privilege="User.Modify / Sys.Audit" />}
      <div className="lp-pa-form">
        <Field label="Applies to">
          <select className={inputCls} name="scope" value={scope} onChange={(e) => { setScope(e.target.value); if (!e.target.value) setVlan(''); }}>
            <option value="">Whole zone ({zone})</option>
            {bridges.map((b) => <option key={b.iface} value={b.iface}>Bridge {b.iface}</option>)}
          </select>
        </Field>
        {scope && (
          <Field label="VLAN (optional)" hint="Only this tag on the bridge; empty = the whole bridge">
            <input className={inputCls} name="vlan" type="number" min={1} max={4094} value={vlan} onChange={(e) => setVlan(e.target.value)} />
          </Field>
        )}
      </div>
      <fieldset className="lp-pnet-radios">
        <legend className="lp-pa-field-label">Give it to</legend>
        {(['group', 'user', 'token'] as const).map((k) => (
          <label key={k} className="lp-pa-check">
            <input type="radio" name="kind" value={k} checked={kind === k} onChange={() => { setKind(k); setUgid(''); }} />
            <span>{KIND_LABEL[k]}</span>
          </label>
        ))}
      </fieldset>
      <div className="lp-pa-form">
        <Field label={KIND_LABEL[kind]}>
          <select className={inputCls} name="ugid" required value={ugid} onChange={(e) => setUgid(e.target.value)}>
            <option value="">{choices.isLoading ? 'Loading…' : 'Choose…'}</option>
            {(who ?? []).map((u) => <option key={u} value={u}>{u}</option>)}
          </select>
        </Field>
        <Field label="Role" hint="Roles with SDN privileges first (PVESDNUser = see and use the bridges)">
          <select className={inputCls} name="roles" required value={role} onChange={(e) => setRole(e.target.value)}>
            {!data && <option value={role}>{role}</option>}
            {sdnRoles.length > 0 && (
              <optgroup label="With SDN privileges">
                {sdnRoles.map((r) => <option key={r.roleid} value={r.roleid}>{r.roleid} ({r.sdn.join(', ')})</option>)}
              </optgroup>
            )}
            {otherRoles.length > 0 && (
              <optgroup label="Other roles">
                {otherRoles.map((r) => <option key={r.roleid} value={r.roleid}>{r.roleid}</option>)}
              </optgroup>
            )}
          </select>
        </Field>
      </div>
      <Check label="Propagate" checked={propagate} onChange={setPropagate} hint="Also applies to the bridges and VLANs below this path" />
    </FormDialog>
  );
};

export default AclSection;
