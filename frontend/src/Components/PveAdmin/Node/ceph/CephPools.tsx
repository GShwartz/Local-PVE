import { useState } from 'react';
import { Pencil, Plus, Trash2 } from 'lucide-react';
import api from '../../../../api';
import { useAccess } from '../../../../access';
import { enc, usePveAction, usePveQuery, type AddAlert } from '../../pveAdminApi';
import { Btn, Check, DataTable, Field, FormDialog, LoadError, Loading, Section, fmtBytes, fmtPercent, inputCls, type Column } from '../../ui';
import { cephPath, type CephPool } from './cephApi';

/** Pools: list (copies, PGs, autoscale, application, usage), create, edit, destroy (type the name). */
interface PoolForm {
  name: string; size: string; min_size: string; pg_num: string; pg_autoscale_mode: string; application: string;
  crush_rule: string; target_size_ratio: string; add_storages: boolean;
}
const EMPTY: PoolForm = { name: '', size: '3', min_size: '2', pg_num: '128', pg_autoscale_mode: 'on', application: 'rbd', crush_rule: '', target_size_ratio: '', add_storages: true };
const fromPool = (p: CephPool): PoolForm => ({
  name: p.name, size: String(p.size ?? ''), min_size: String(p.min_size ?? ''), pg_num: String(p.pg_num ?? ''),
  pg_autoscale_mode: p.pg_autoscale_mode ?? '', application: p.applications[0] ?? '', crush_rule: p.crush_rule ?? '',
  target_size_ratio: p.target_size_ratio != null ? String(p.target_size_ratio) : '', add_storages: false,
});
const num = (v: string) => (v.trim() === '' ? null : Number(v));

const CephPools = ({ node, addAlert }: { node: string; addAlert: AddAlert }) => {
  const { isAdmin } = useAccess();
  const q = usePveQuery<{ pools: CephPool[]; rules: string[] }>(['ceph', node, 'pool'], cephPath(node, '/pool'), { refetchInterval: 30_000 });
  const { run, busy } = usePveAction(addAlert);
  const [edit, setEdit] = useState<{ pool: CephPool | null; form: PoolForm } | null>(null);
  const [destroying, setDestroying] = useState<CephPool | null>(null);
  const [typed, setTyped] = useState('');
  const [removeStorages, setRemoveStorages] = useState(true);
  const inv = [['ceph', node]];
  const pools = q.data?.pools ?? [];
  const rules = q.data?.rules ?? [];

  const save = async () => {
    const { pool, form: f } = edit!;
    let body: Record<string, unknown>;
    if (!pool) {
      body = {
        name: f.name.trim(), size: num(f.size), min_size: num(f.min_size), pg_num: f.pg_autoscale_mode === 'on' ? null : num(f.pg_num),
        pg_autoscale_mode: f.pg_autoscale_mode, application: f.application, crush_rule: f.crush_rule || null,
        target_size_ratio: num(f.target_size_ratio), add_storages: f.add_storages,
      };
    } else {
      // Only what changed (Proxmox keeps the rest).
      const was = fromPool(pool);
      body = {};
      if (f.size !== was.size) body.size = num(f.size);
      if (f.min_size !== was.min_size) body.min_size = num(f.min_size);
      if (f.pg_num !== was.pg_num) body.pg_num = num(f.pg_num);
      if (f.pg_autoscale_mode !== was.pg_autoscale_mode && f.pg_autoscale_mode) body.pg_autoscale_mode = f.pg_autoscale_mode;
      if (f.application !== was.application && f.application) body.application = f.application;
      if (f.crush_rule !== was.crush_rule && f.crush_rule) body.crush_rule = f.crush_rule;
      if (f.target_size_ratio !== was.target_size_ratio && f.target_size_ratio) body.target_size_ratio = num(f.target_size_ratio);
      if (!Object.keys(body).length) { setEdit(null); return; }
    }
    const ok = await run('save', () => (pool ? api.put(cephPath(node, `/pool/${enc(pool.name)}`), body) : api.post(cephPath(node, '/pool'), body)),
      { node, success: pool ? `Pool ${pool.name} saved` : `Pool ${f.name} created`, failure: pool ? `Couldn't save ${pool.name}` : "Couldn't create the pool", invalidate: inv });
    if (ok) setEdit(null);
  };

  const destroy = async () => {
    const p = destroying!;
    const ok = await run(`del:${p.name}`, () => api.delete(cephPath(node, `/pool/${enc(p.name)}`), { params: { remove_storages: removeStorages } }),
      { node, success: `Pool ${p.name} destroyed`, failure: `Couldn't destroy ${p.name}`, invalidate: inv });
    if (ok) setDestroying(null);
  };

  const columns: Column<CephPool>[] = [
    { key: 'name', label: 'Pool' },
    { key: 'type', label: 'Type' },
    { key: 'size', label: 'Copies', render: (p) => `${p.size ?? '—'} (min ${p.min_size ?? '—'})` },
    { key: 'pg_num', label: 'PGs', render: (p) => <span>{p.pg_num ?? '—'}{p.pg_num_final && p.pg_num_final !== p.pg_num ? ` → ${p.pg_num_final}` : ''}</span> },
    { key: 'pg_autoscale_mode', label: 'Autoscale', render: (p) => p.pg_autoscale_mode || '—' },
    { key: 'applications', label: 'Application', render: (p) => p.applications.join(', ') || '—' },
    { key: 'crush_rule', label: 'CRUSH rule', render: (p) => p.crush_rule || '—' },
    { key: 'used', label: 'Used', render: (p) => `${fmtBytes(p.used)} (${fmtPercent(p.used_fraction)})` },
  ];

  const f = edit?.form;
  const setF = (patch: Partial<PoolForm>) => setEdit((e) => (e ? { ...e, form: { ...e.form, ...patch } } : e));

  return (
    <Section
      flush
      title="Pools"
      description="A pool holds data with its own number of copies. VM disks use an rbd pool."
      actions={(
        <Btn size="sm" tone="primary" icon={Plus} disabled={!isAdmin} onClick={() => setEdit({ pool: null, form: EMPTY })}
             title={isAdmin ? 'Create a pool' : 'Only an administrator can change Ceph'}>Create pool</Btn>
      )}
    >
      {q.isLoading ? <div className="lp-pa-section-body"><Loading /></div>
        : q.isError ? <div className="lp-pa-section-body"><LoadError error={q.error} what="the pools" privilege="Sys.Audit" /></div>
        : (
          <DataTable
            caption="Ceph pools"
            columns={columns}
            rows={pools}
            rowKey={(p) => p.name}
            empty="No pools yet."
            actions={isAdmin ? (p) => (
              <>
                <Btn size="sm" tone="ghost" icon={Pencil} onClick={() => setEdit({ pool: p, form: fromPool(p) })} aria-label={`Edit pool ${p.name}`} title="Edit"><span className="sr-only">Edit</span></Btn>
                <Btn size="sm" tone="ghost" icon={Trash2} busy={busy(`del:${p.name}`)} onClick={() => { setTyped(''); setRemoveStorages(true); setDestroying(p); }}
                     aria-label={`Destroy pool ${p.name}`} title="Destroy"><span className="sr-only">Destroy</span></Btn>
              </>
            ) : undefined}
          />
        )}

      {edit && f && (
        <FormDialog title={edit.pool ? `Edit pool ${edit.pool.name}` : 'Create a pool'} submitLabel={edit.pool ? 'Save' : 'Create'} busy={busy('save')}
                    onClose={() => setEdit(null)} onSubmit={save} wide>
          <div className="lp-pa-form">
            {!edit.pool && (
              <Field label="Name">
                <input className={inputCls} required maxLength={128} pattern="[^:/\s]+" value={f.name} onChange={(e) => setF({ name: e.target.value })}
                       spellCheck={false} autoComplete="off" />
              </Field>
            )}
            <Field label="Copies (size)">
              <input className={inputCls} type="number" min={1} max={7} required value={f.size} onChange={(e) => setF({ size: e.target.value })} />
            </Field>
            <Field label="Min. copies (min_size)" hint="Below this many copies, writes stop.">
              <input className={inputCls} type="number" min={1} max={Number(f.size) || 7} required value={f.min_size} onChange={(e) => setF({ min_size: e.target.value })} />
            </Field>
            <Field label="PG autoscale">
              <select className={inputCls} value={f.pg_autoscale_mode} onChange={(e) => setF({ pg_autoscale_mode: e.target.value })}>
                {edit.pool && !f.pg_autoscale_mode && <option value="">(unchanged)</option>}
                <option value="on">On: Ceph picks the PG count</option>
                <option value="warn">Warn: only warn when it's off</option>
                <option value="off">Off</option>
              </select>
            </Field>
            <Field label="PGs" hint={f.pg_autoscale_mode === 'on' ? 'Managed by the autoscaler.' : 'A power of two, e.g. 128.'}>
              <input className={inputCls} type="number" min={1} max={32768} value={f.pg_num} disabled={f.pg_autoscale_mode === 'on' && !edit.pool}
                     onChange={(e) => setF({ pg_num: e.target.value })} />
            </Field>
            <Field label="Application">
              <select className={inputCls} value={f.application} onChange={(e) => setF({ application: e.target.value })}>
                {edit.pool && !f.application && <option value="">(unchanged)</option>}
                <option value="rbd">rbd (VM and container disks)</option>
                <option value="cephfs">cephfs</option>
                <option value="rgw">rgw (object gateway)</option>
              </select>
            </Field>
            <Field label="CRUSH rule">
              <select className={inputCls} value={f.crush_rule} onChange={(e) => setF({ crush_rule: e.target.value })}>
                <option value="">{edit.pool ? '(unchanged)' : 'Default'}</option>
                {rules.map((r) => <option key={r} value={r}>{r}</option>)}
              </select>
            </Field>
            <Field label="Target ratio (optional)" hint="The share of the cluster this pool is expected to use, for the autoscaler.">
              <input className={inputCls} type="number" min={0} step="any" value={f.target_size_ratio} onChange={(e) => setF({ target_size_ratio: e.target.value })} />
            </Field>
            {!edit.pool && (
              <div className="lp-pa-field-wide">
                <Check label="Add as Proxmox storage" checked={f.add_storages} onChange={(v) => setF({ add_storages: v })}
                       hint="So VMs and containers can put their disks in this pool." />
              </div>
            )}
          </div>
        </FormDialog>
      )}

      {destroying && (
        <FormDialog title={`Destroy pool ${destroying.name}?`} submitLabel="Destroy pool" danger busy={busy(`del:${destroying.name}`)}
                    onClose={() => setDestroying(null)} onSubmit={() => (typed === destroying.name ? destroy() : undefined)}>
          <p className="text-sm text-gray-700">
            Every object in <strong>{destroying.name}</strong> is deleted ({fmtBytes(destroying.used)}). VM disks stored there are lost.
          </p>
          <Check label="Also remove the Proxmox storages that use this pool" checked={removeStorages} onChange={setRemoveStorages} />
          <Field label={`Type ${destroying.name} to confirm`}>
            <input className={inputCls} required value={typed} onChange={(e) => setTyped(e.target.value)} pattern={destroying.name.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}
                   autoComplete="off" spellCheck={false} />
          </Field>
        </FormDialog>
      )}
    </Section>
  );
};

export default CephPools;
