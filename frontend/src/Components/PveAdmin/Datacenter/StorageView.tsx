import { useState } from 'react';
import { Database, Pencil, Plus, Search, Trash2 } from 'lucide-react';
import api from '../../../api';
import { useAccess } from '../../../access';
import { OVERVIEW_KEY, enc, errorText, usePveAction, usePveQuery, type AddAlert } from '../pveAdminApi';
import {
  AdminPage, Btn, Check, Field, FormDialog, KeyValues, LoadError, Loading, Note, Pill, RefreshButton,
  Section, UsageBar, inputCls, useConfirm,
} from '../ui';
import { useQueryClient } from '@tanstack/react-query';
import type { AdminView } from '../adminNav';

/*
 * Datacenter Management → Storage: every storage.cfg entry (type, content, nodes, usage per node, retention),
 * edit content/nodes/enabled/shared/retention, add Directory/NFS/SMB/PBS storages, remove a definition.
 */
interface StorageRow {
  storage: string; type: string; content: string[]; enabled: boolean; shared: boolean; nodes: string[];
  path?: string; server?: string; export?: string; share?: string; datastore?: string; vgname?: string; thinpool?: string;
  pool?: string; username?: string; namespace?: string; fingerprint?: string; options?: string;
  prune_backups: Record<string, number>; digest?: string; content_options: string[];
  status: Record<string, { active: boolean; total?: number; used?: number; avail?: number; used_fraction?: number }>;
}
interface StorageData { storages: StorageRow[]; nodes: string[]; addable: string[]; content_options: Record<string, string[]> }

export const TYPE_LABEL: Record<string, string> = {
  dir: 'Directory', lvmthin: 'LVM-thin', lvm: 'LVM', zfspool: 'ZFS', nfs: 'NFS', cifs: 'SMB/CIFS', pbs: 'Proxmox Backup Server',
  rbd: 'Ceph RBD', cephfs: 'CephFS', iscsi: 'iSCSI', iscsidirect: 'iSCSI (direct)', btrfs: 'Btrfs', esxi: 'ESXi', zfs: 'ZFS over iSCSI',
};
export const CONTENT_LABEL: Record<string, string> = {
  images: 'Disk image', rootdir: 'Container', vztmpl: 'Container template', iso: 'ISO image', backup: 'Backup',
  snippets: 'Snippets', import: 'Import',
};
const KEEPS: [string, string][] = [['keep-last', 'Last'], ['keep-hourly', 'Hourly'], ['keep-daily', 'Daily'],
  ['keep-weekly', 'Weekly'], ['keep-monthly', 'Monthly'], ['keep-yearly', 'Yearly']];

export const retentionText = (p: Record<string, number>) =>
  p['keep-all'] ? 'Keep all' : KEEPS.filter(([k]) => p[k]).map(([k, l]) => `${l} ${p[k]}`).join(', ') || '—';

const StorageView = ({ addAlert }: { view: AdminView; addAlert: AddAlert }) => {
  const { isAdmin } = useAccess();
  const q = usePveQuery<StorageData>(['dc-storage'], '/pve/datacenter/storage', { refetchInterval: 30_000 });
  const { run, busy } = usePveAction(addAlert);
  const qc = useQueryClient();
  const [dialog, confirm] = useConfirm();
  const [edit, setEdit] = useState<StorageRow | null>(null);
  const [adding, setAdding] = useState(false);

  const after = () => qc.invalidateQueries({ queryKey: OVERVIEW_KEY });

  const remove = async (s: StorageRow) => {
    if (!(await confirm({
      title: `Remove storage ${s.storage}?`, confirmLabel: 'Remove',
      message: <>Proxmox forgets this storage definition. The data on {s.path ?? s.server ?? 'it'} stays where it is, but VMs and containers with disks on it won't start until it's added back.</>,
    }))) return;
    if (await run(`rm:${s.storage}`, () => api.delete(`/pve/datacenter/storage/${enc(s.storage)}`), {
      success: `Storage ${s.storage} removed`, failure: 'Remove failed', invalidate: [['dc-storage']],
    })) void after();
  };

  return (
    <AdminPage
      title="Storage"
      crumb="Datacenter"
      icon={Database}
      subtitle="Storage definitions of the datacenter (storage.cfg): where disks, ISOs, templates and backups live."
      actions={<>
        <RefreshButton onClick={() => void q.refetch()} busy={q.isFetching && !q.isLoading} />
        {isAdmin && <Btn tone="primary" size="sm" icon={Plus} onClick={() => setAdding(true)} disabled={!q.data}>Add storage</Btn>}
      </>}
    >
      {dialog}
      {q.error ? <LoadError error={q.error} what="the storage configuration" privilege="Sys.Audit or Datastore.Audit" path="/storage" />
        : q.isLoading ? <Loading /> : (
        <div className="space-y-4">
          {q.data!.storages.map((s) => (
            <Section
              key={s.storage}
              title={<span className="flex flex-wrap items-center gap-2">{s.storage}
                <Pill tone="blue">{TYPE_LABEL[s.type] ?? s.type}</Pill>
                {!s.enabled && <Pill tone="amber">Disabled</Pill>}
                {s.shared && <Pill>Shared</Pill>}
              </span>}
              actions={isAdmin ? <>
                <Btn size="sm" icon={Pencil} onClick={() => setEdit(s)}>Edit</Btn>
                <Btn size="sm" tone="ghost" icon={Trash2} busy={busy(`rm:${s.storage}`)} onClick={() => void remove(s)}
                     aria-label={`Remove storage ${s.storage}`}>Remove</Btn>
              </> : undefined}
            >
              <KeyValues items={[
                ['Content', s.content.length ? s.content.map((c) => CONTENT_LABEL[c] ?? c).join(', ') : '—'],
                ['Nodes', s.nodes.length ? s.nodes.join(', ') : 'All'],
                ...(s.path ? [['Path', <code key="p" className="text-xs">{s.path}</code>] as [string, JSX.Element]] : []),
                ...(s.server ? [['Server', s.server] as [string, string]] : []),
                ...(s.export ? [['Export', s.export] as [string, string]] : []),
                ...(s.share ? [['Share', s.share] as [string, string]] : []),
                ...(s.datastore ? [['Datastore', s.datastore + (s.namespace ? ` / ${s.namespace}` : '')] as [string, string]] : []),
                ...(s.vgname ? [['Volume group', s.vgname + (s.thinpool ? ` / ${s.thinpool}` : '')] as [string, string]] : []),
                ...(s.pool ? [['Pool', s.pool] as [string, string]] : []),
                ...(s.username ? [['Username', s.username] as [string, string]] : []),
                ...(s.content.includes('backup') ? [['Backup retention', retentionText(s.prune_backups)] as [string, string]] : []),
              ]} />
              <div className="mt-3 space-y-2">
                {Object.keys(s.status).length === 0 && <p className="text-xs text-gray-500">Not available on any online node.</p>}
                {Object.entries(s.status).map(([node, st]) => (
                  <div key={node} className="flex flex-wrap items-center gap-3">
                    <span className="text-xs font-semibold text-gray-600 w-24 shrink-0">{node}</span>
                    {st.active ? <div className="flex-1 min-w-[12rem]"><UsageBar used={st.used} total={st.total} label={`${s.storage} on ${node}`} /></div>
                      : <Pill tone="red">Not active</Pill>}
                  </div>
                ))}
              </div>
            </Section>
          ))}
        </div>
      )}
      {edit && q.data && <EditDialog s={edit} nodes={q.data.nodes} addAlert={addAlert} onClose={() => setEdit(null)} onSaved={after} />}
      {adding && q.data && <AddDialog data={q.data} addAlert={addAlert} onClose={() => setAdding(false)} onSaved={after} />}
    </AdminPage>
  );
};

const ContentPicker = ({ options, value, onChange }: { options: string[]; value: string[]; onChange: (v: string[]) => void }) => (
  <fieldset className="lp-pa-field lp-pa-field-wide">
    <legend className="lp-pa-field-label mb-1">Content</legend>
    <div className="flex flex-wrap gap-x-4 gap-y-1.5">
      {options.map((c) => (
        <Check key={c} label={CONTENT_LABEL[c] ?? c} checked={value.includes(c)}
               onChange={(on) => onChange(on ? [...value, c] : value.filter((x) => x !== c))} />
      ))}
    </div>
  </fieldset>
);

const NodesPicker = ({ nodes, value, onChange }: { nodes: string[]; value: string[]; onChange: (v: string[]) => void }) =>
  nodes.length > 1 ? (
    <fieldset className="lp-pa-field lp-pa-field-wide">
      <legend className="lp-pa-field-label mb-1">Nodes <span className="lp-pa-field-hint">(none ticked = all nodes)</span></legend>
      <div className="flex flex-wrap gap-x-4 gap-y-1.5">
        {nodes.map((n) => <Check key={n} label={n} checked={value.includes(n)} onChange={(on) => onChange(on ? [...value, n] : value.filter((x) => x !== n))} />)}
      </div>
    </fieldset>
  ) : null;

export const RetentionFields = ({ value, onChange }: { value: Record<string, number>; onChange: (v: Record<string, number>) => void }) => (
  <fieldset className="lp-pa-field lp-pa-field-wide">
    <legend className="lp-pa-field-label mb-1">Backup retention <span className="lp-pa-field-hint">(empty = keep everything the job doesn't prune)</span></legend>
    <Check label="Keep all backups" checked={!!value['keep-all']} onChange={(on) => onChange(on ? { 'keep-all': 1 } : {})} />
    {!value['keep-all'] && (
      <div className="lp-pa-form mt-2">
        {KEEPS.map(([k, l]) => (
          <Field key={k} label={`Keep ${l.toLowerCase()}`}>
            <input type="number" min={0} max={100000} className={inputCls} value={value[k] ?? ''}
                   onChange={(e) => { const n = { ...value }; if (e.target.value === '') delete n[k]; else n[k] = Number(e.target.value); onChange(n); }} />
          </Field>
        ))}
      </div>
    )}
  </fieldset>
);

const EditDialog = ({ s, nodes, addAlert, onClose, onSaved }: { s: StorageRow; nodes: string[]; addAlert: AddAlert; onClose: () => void; onSaved: () => void }) => {
  const [content, setContent] = useState(s.content);
  const [sel, setSel] = useState(s.nodes);
  const [enabled, setEnabled] = useState(s.enabled);
  const [shared, setShared] = useState(s.shared);
  const [keep, setKeep] = useState(s.prune_backups);
  const { run, busy } = usePveAction(addAlert);
  const save = async () => {
    const body: Record<string, unknown> = { nodes: sel, enabled, digest: s.digest };
    if (s.content_options.length) body.content = content;
    if (['dir', 'lvm', 'iscsi', 'btrfs'].includes(s.type)) body.shared = shared;
    if (content.includes('backup') || s.content.includes('backup')) body.prune_backups = keep;
    if (await run('save', () => api.put(`/pve/datacenter/storage/${enc(s.storage)}`, body), {
      success: `Storage ${s.storage} saved`, failure: 'Save failed', invalidate: [['dc-storage']],
    })) { onSaved(); onClose(); }
  };
  return (
    <FormDialog title={`Edit storage ${s.storage}`} onClose={onClose} onSubmit={save} busy={busy('save')} wide>
      <div className="lp-pa-form">
        {s.content_options.length > 0 && <ContentPicker options={s.content_options} value={content} onChange={setContent} />}
        <NodesPicker nodes={nodes} value={sel} onChange={setSel} />
        <Check label="Enabled" checked={enabled} onChange={setEnabled} hint="A disabled storage is kept but not used." />
        {['dir', 'lvm', 'iscsi', 'btrfs'].includes(s.type) && (
          <Check label="Shared" checked={shared} onChange={setShared} hint="Only tick this if every node sees the same data (e.g. a shared mount)." />
        )}
        {content.includes('backup') && <RetentionFields value={keep} onChange={setKeep} />}
      </div>
    </FormDialog>
  );
};

const AddDialog = ({ data, addAlert, onClose, onSaved }: { data: StorageData; addAlert: AddAlert; onClose: () => void; onSaved: () => void }) => {
  const [type, setType] = useState('dir');
  const [f, setF] = useState<Record<string, string>>({});
  const [content, setContent] = useState<string[]>(['iso', 'vztmpl', 'backup']);
  const [nodes, setNodes] = useState<string[]>([]);
  const [shared, setShared] = useState(false);
  const [disabled, setDisabled] = useState(false);
  const [keep, setKeep] = useState<Record<string, number>>({});
  const [scan, setScan] = useState<{ name: string; detail?: string }[] | null>(null);
  const [scanErr, setScanErr] = useState('');
  const { run, busy } = usePveAction(addAlert);
  const set = (k: string) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => setF({ ...f, [k]: e.target.value });
  const options = data.content_options[type] ?? [];

  const doScan = async () => {
    setScanErr(''); setScan(null);
    try {
      const r = await api.get<{ items: { name: string; detail?: string }[] }>(`/pve/datacenter/storage/scan/${type}`, { params: { server: f.server, username: f.username || undefined } });
      setScan(r.data.items);
    } catch (e) { setScanErr(errorText(e)); }
  };

  const save = async () => {
    const body = { ...f, type, content: type === 'pbs' ? ['backup'] : content, nodes, shared, disable: disabled,
                   prune_backups: (type === 'pbs' || content.includes('backup')) ? keep : undefined };
    if (await run('add', () => api.post('/pve/datacenter/storage', body), {
      success: `Storage ${f.storage} added`, failure: 'Adding the storage failed', invalidate: [['dc-storage']],
    })) { onSaved(); onClose(); }
  };

  return (
    <FormDialog title="Add storage" submitLabel="Add" onClose={onClose} onSubmit={save} busy={busy('add')} wide>
      <div className="lp-pa-form">
        <Field label="Type">
          <select className={inputCls} value={type} onChange={(e) => { setType(e.target.value); setScan(null); setContent(e.target.value === 'pbs' ? ['backup'] : ['iso', 'vztmpl', 'backup']); }}>
            {data.addable.map((t) => <option key={t} value={t}>{TYPE_LABEL[t] ?? t}</option>)}
          </select>
        </Field>
        <Field label="ID" hint="Lower-case letters, digits, '-', '_' or '.'">
          <input className={inputCls} required pattern="[a-z][a-z0-9_.\-]*[a-z0-9]" maxLength={64} value={f.storage ?? ''} onChange={set('storage')} placeholder="backup-nfs" />
        </Field>
        {type === 'dir' && (
          <Field label="Directory" hint="Absolute path on each node, e.g. /mnt/data" wide>
            <input className={inputCls} required pattern="/[^\s,;=]*" value={f.path ?? ''} onChange={set('path')} placeholder="/mnt/data" />
          </Field>
        )}
        {type !== 'dir' && (
          <Field label="Server" hint="Host name or IP address">
            <input className={inputCls} required value={f.server ?? ''} onChange={set('server')} placeholder="10.0.0.50" />
          </Field>
        )}
        {type === 'nfs' && (
          <>
            <Field label="Export" hint={<button type="button" className="underline" onClick={() => void doScan()} disabled={!f.server}><Search size={11} className="inline" aria-hidden="true" /> List the server's exports</button>}>
              <input className={inputCls} required list="lp-pa-scan" value={f.export ?? ''} onChange={set('export')} placeholder="/srv/nfs/pve" />
            </Field>
            <Field label="NFS version">
              <select className={inputCls} value={f.nfs_version ?? ''} onChange={set('nfs_version')}>
                <option value="">Default</option>{['3', '4', '4.1', '4.2'].map((v) => <option key={v} value={v}>{v}</option>)}
              </select>
            </Field>
          </>
        )}
        {type === 'cifs' && (
          <>
            <Field label="Username"><input className={inputCls} autoComplete="off" value={f.username ?? ''} onChange={set('username')} /></Field>
            <Field label="Password"><input className={inputCls} type="password" autoComplete="new-password" required={!!f.username} value={f.password ?? ''} onChange={set('password')} /></Field>
            <Field label="Share" hint={<button type="button" className="underline" onClick={() => void doScan()} disabled={!f.server}><Search size={11} className="inline" aria-hidden="true" /> List the server's shares</button>}>
              <input className={inputCls} required list="lp-pa-scan" value={f.share ?? ''} onChange={set('share')} />
            </Field>
            <Field label="Domain"><input className={inputCls} value={f.domain ?? ''} onChange={set('domain')} /></Field>
            <Field label="SMB version">
              <select className={inputCls} value={f.smbversion ?? ''} onChange={set('smbversion')}>
                <option value="">Default</option>{['2.0', '2.1', '3', '3.0', '3.11'].map((v) => <option key={v} value={v}>{v}</option>)}
              </select>
            </Field>
          </>
        )}
        {type === 'pbs' && (
          <>
            <Field label="Username" hint="With realm, e.g. backup@pbs or user@pbs!token">
              <input className={inputCls} required autoComplete="off" value={f.username ?? ''} onChange={set('username')} />
            </Field>
            <Field label="Password or token secret"><input className={inputCls} type="password" required autoComplete="new-password" value={f.password ?? ''} onChange={set('password')} /></Field>
            <Field label="Datastore"><input className={inputCls} required value={f.datastore ?? ''} onChange={set('datastore')} /></Field>
            <Field label="Namespace" hint="Optional"><input className={inputCls} value={f.namespace ?? ''} onChange={set('namespace')} /></Field>
            <Field label="Fingerprint" hint="The server's SHA-256 fingerprint (needed for a self-signed certificate)" wide>
              <input className={inputCls} value={f.fingerprint ?? ''} onChange={set('fingerprint')} placeholder="AB:CD:…" />
            </Field>
          </>
        )}
        {scan && <datalist id="lp-pa-scan">{scan.map((s) => <option key={s.name} value={s.name}>{s.detail}</option>)}</datalist>}
        {scanErr && <div className="lp-pa-field-wide"><Note tone="error">{scanErr}</Note></div>}
        {scan && !scan.length && <div className="lp-pa-field-wide"><Note>The server lists nothing for this node.</Note></div>}
        {type !== 'pbs' && <ContentPicker options={options} value={content} onChange={setContent} />}
        <NodesPicker nodes={data.nodes} value={nodes} onChange={setNodes} />
        {type === 'dir' && <Check label="Shared" checked={shared} onChange={setShared} hint="Every node sees the same data at this path." />}
        <Check label="Add it disabled" checked={disabled} onChange={setDisabled} />
        {(type === 'pbs' || content.includes('backup')) && <RetentionFields value={keep} onChange={setKeep} />}
      </div>
    </FormDialog>
  );
};

export default StorageView;
