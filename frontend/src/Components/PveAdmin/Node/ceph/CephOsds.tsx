import { useState } from 'react';
import { LogIn, LogOut, Play, Plus, ScanSearch, Square, Trash2 } from 'lucide-react';
import api from '../../../../api';
import { useAccess } from '../../../../access';
import { usePveAction, usePveQuery, type AddAlert } from '../../pveAdminApi';
import { Btn, Check, DataTable, Field, FormDialog, LoadError, Loading, Note, Pill, Section, fmtBytes, fmtPercent, inputCls, useConfirm, type Column } from '../../ui';
import { cephPath, type CephDisk, type CephOsd, type CephOsdTree } from './cephApi';

/** OSDs: the tree flattened (host, class, up/down, in/out, usage), create on an empty disk, in/out, scrub, destroy. */
const diskLabel = (d: CephDisk) => `${d.devpath} · ${fmtBytes(d.size)}${d.model ? ` · ${d.model}` : ''}`;

const CephOsds = ({ node, addAlert }: { node: string; addAlert: AddAlert }) => {
  const { isAdmin } = useAccess();
  const q = usePveQuery<CephOsdTree>(['ceph', node, 'osd'], cephPath(node, '/osd'), { refetchInterval: 15_000 });
  const { run, busy } = usePveAction(addAlert);
  const [confirmDialog, confirm] = useConfirm();
  const [creating, setCreating] = useState(false);
  const [destroying, setDestroying] = useState<CephOsd | null>(null);
  const [cleanup, setCleanup] = useState(true);

  const osds = q.data?.osds ?? [];
  const inv = [['ceph', node]];

  const setIn = async (o: CephOsd, into: boolean) => {
    if (!into) {
      const ok = await confirm({
        title: `Mark ${o.name} out?`,
        message: <>Ceph moves this OSD's data to the other OSDs (rebalancing), which loads the cluster for a while. Mark it <strong>in</strong> again to move data back.</>,
        confirmLabel: 'Mark out', tone: 'warning',
      });
      if (!ok) return;
    }
    await run(`${into ? 'in' : 'out'}:${o.id}`, () => api.post(cephPath(node, `/osd/${o.id}/${into ? 'in' : 'out'}`)),
      { success: `${o.name} marked ${into ? 'in' : 'out'}`, failure: `Couldn't mark ${o.name} ${into ? 'in' : 'out'}`, invalidate: inv });
  };

  const service = async (o: CephOsd, action: 'start' | 'stop') => {
    if (action === 'stop') {
      const ok = await confirm({
        title: `Stop ${o.name}?`,
        message: <>Its data is served from the other copies while it's down. With <code>noout</code> unset, Ceph marks it out after a while and starts moving data.</>,
        confirmLabel: 'Stop OSD', tone: 'warning',
      });
      if (!ok) return;
    }
    await run(`svc:${o.id}`, () => api.post(cephPath(node, `/service/${action}`), { service: `osd.${o.id}` }),
      { node, success: `${o.name} ${action === 'stop' ? 'stopped' : 'started'}`, failure: `Couldn't ${action} ${o.name}`, invalidate: inv });
  };

  const scrub = (o: CephOsd, deep: boolean) =>
    run(`scrub:${o.id}`, () => api.post(cephPath(node, `/osd/${o.id}/scrub`), { deep }),
      { success: `${deep ? 'Deep scrub' : 'Scrub'} of ${o.name} started`, failure: `Couldn't scrub ${o.name}` });

  const destroy = async () => {
    const o = destroying!;
    const ok = await run(`del:${o.id}`, () => api.delete(cephPath(node, `/osd/${o.id}`), { params: { cleanup } }),
      { node, success: `${o.name} destroyed`, failure: `Couldn't destroy ${o.name}`, invalidate: inv });
    if (ok) setDestroying(null);
  };

  const columns: Column<CephOsd>[] = [
    { key: 'name', label: 'OSD' },
    { key: 'host', label: 'Host' },
    { key: 'device_class', label: 'Class', render: (o) => o.device_class || '—' },
    { key: 'status', label: 'Status', render: (o) => <Pill tone={o.up ? 'green' : 'red'}>{o.up ? 'Up' : 'Down'}</Pill> },
    { key: 'in', label: 'In/out', render: (o) => <Pill tone={o.in ? 'green' : 'amber'}>{o.in ? 'In' : 'Out'}</Pill> },
    {
      key: 'used', label: 'Used',
      render: (o) => (o.total ? <span title={`${fmtBytes(o.used)} of ${fmtBytes(o.total)}`}>{fmtPercent(o.used_fraction)} <span className="text-gray-500">of {fmtBytes(o.total)}</span></span> : '—'),
    },
    {
      key: 'latency', label: 'Latency',
      render: (o) => (o.apply_latency_ms == null ? '—' : <span title="Apply / commit latency">{o.apply_latency_ms}/{o.commit_latency_ms ?? '—'} ms</span>),
    },
  ];

  return (
    <Section
      flush
      title="OSDs"
      description="Each OSD stores data on one disk; Ceph spreads copies over OSDs on different hosts. To remove one: mark it out, wait for the data to move, stop it, then Destroy appears."
      actions={(
        <Btn size="sm" tone="primary" icon={Plus} disabled={!isAdmin} onClick={() => setCreating(true)}
             title={isAdmin ? `Create an OSD on an empty disk of ${node}` : 'Only an administrator can change Ceph'}>Create OSD</Btn>
      )}
    >
      {q.data?.flags.length ? (
        <div className="lp-pa-section-body">
          <Note tone="warn">Cluster flags set: {q.data.flags.map((f) => <code key={f} className="me-1">{f}</code>)}</Note>
        </div>
      ) : null}
      {q.isLoading ? <div className="lp-pa-section-body"><Loading /></div>
        : q.isError ? <div className="lp-pa-section-body"><LoadError error={q.error} what="the OSDs" privilege="Sys.Audit" /></div>
        : (
          <DataTable
            caption="Ceph OSDs"
            columns={columns}
            rows={osds}
            rowKey={(o) => String(o.id)}
            empty="No OSDs yet. Create one on an empty disk."
            actions={isAdmin ? (o) => (
              <>
                {o.in
                  ? <Btn size="sm" tone="ghost" icon={LogOut} busy={busy(`out:${o.id}`)} onClick={() => setIn(o, false)} aria-label={`Mark ${o.name} out`} title="Mark out (move its data away)"><span className="sr-only">Out</span></Btn>
                  : <Btn size="sm" tone="ghost" icon={LogIn} busy={busy(`in:${o.id}`)} onClick={() => setIn(o, true)} aria-label={`Mark ${o.name} in`} title="Mark in (store data on it again)"><span className="sr-only">In</span></Btn>}
                {o.up
                  ? <Btn size="sm" tone="ghost" icon={Square} busy={busy(`svc:${o.id}`)} onClick={() => service(o, 'stop')} aria-label={`Stop ${o.name}`} title="Stop the OSD service"><span className="sr-only">Stop</span></Btn>
                  : <Btn size="sm" tone="ghost" icon={Play} busy={busy(`svc:${o.id}`)} onClick={() => service(o, 'start')} aria-label={`Start ${o.name}`} title="Start the OSD service"><span className="sr-only">Start</span></Btn>}
                {o.up && (
                  <Btn size="sm" tone="ghost" icon={ScanSearch} busy={busy(`scrub:${o.id}`)} onClick={() => scrub(o, false)}
                       aria-label={`Scrub ${o.name}`} title="Check the stored data now"><span className="sr-only">Scrub</span></Btn>
                )}
                {!o.up && !o.in && (
                  <Btn size="sm" tone="ghost" icon={Trash2} busy={busy(`del:${o.id}`)}
                       onClick={() => { setCleanup(true); setDestroying(o); }} aria-label={`Destroy ${o.name}`} title="Destroy"><span className="sr-only">Destroy</span></Btn>
                )}
              </>
            ) : undefined}
          />
        )}
      {creating && <CreateOsdDialog node={node} addAlert={addAlert} onClose={() => setCreating(false)} />}
      {destroying && (
        <FormDialog title={`Destroy ${destroying.name}?`} submitLabel="Destroy OSD" danger busy={busy(`del:${destroying.id}`)}
                    onClose={() => setDestroying(null)} onSubmit={destroy}>
          <p className="text-sm text-gray-700">
            Proxmox removes <strong>{destroying.name}</strong> from the cluster. Wait until Ceph shows all placement groups
            active+clean after marking it out, or data that only lived there is lost.
          </p>
          <Check label="Clean up the disk" checked={cleanup} onChange={setCleanup}
                 hint="Also wipe the disk's Ceph volumes (ceph-volume lvm zap), so it can be reused." />
        </FormDialog>
      )}
      {confirmDialog}
    </Section>
  );
};

const CreateOsdDialog = ({ node, addAlert, onClose }: { node: string; addAlert: AddAlert; onClose: () => void }) => {
  const disks = usePveQuery<{ unused: CephDisk[]; journal: CephDisk[] }>(['ceph', node, 'osd-disks'], cephPath(node, '/osd/disks'));
  const { run, busy } = usePveAction(addAlert);
  const [dev, setDev] = useState('');
  const [dbDev, setDbDev] = useState('');
  const [dbSize, setDbSize] = useState('');
  const [walDev, setWalDev] = useState('');
  const [walSize, setWalSize] = useState('');
  const [encrypted, setEncrypted] = useState(false);
  const [cls, setCls] = useState('');
  const unused = disks.data?.unused ?? [];
  const journal = [...(disks.data?.journal ?? []), ...unused].filter((d, i, a) => a.findIndex((x) => x.devpath === d.devpath) === i);

  const submit = async () => {
    const ok = await run('create', () => api.post(cephPath(node, '/osd'), {
      dev, db_dev: dbDev || null, db_dev_size: dbDev && dbSize ? Number(dbSize) : null,
      wal_dev: walDev || null, wal_dev_size: walDev && walSize ? Number(walSize) : null,
      encrypted, crush_device_class: cls || null,
    }), { node, success: `OSD created on ${dev}`, failure: "Couldn't create the OSD", invalidate: [['ceph', node]] });
    if (ok) onClose();
  };

  return (
    <FormDialog title={`Create an OSD on ${node}`} submitLabel="Create OSD" busy={busy('create')} onClose={onClose} onSubmit={submit} wide>
      {disks.isLoading ? <Loading what="Looking for empty disks…" /> : disks.isError ? <LoadError error={disks.error} what="the node's disks" /> : (
        <>
          {!unused.length && <Note tone="warn">{node} has no empty disk. Add a disk, or wipe one on the Disks page.</Note>}
          <p className="text-sm text-gray-600">Everything on the chosen disk is erased.</p>
          <div className="lp-pa-form">
            <Field label="Disk" wide>
              <select className={inputCls} required value={dev} onChange={(e) => setDev(e.target.value)}>
                <option value="">Choose an empty disk…</option>
                {unused.map((d) => <option key={d.devpath} value={d.devpath}>{diskLabel(d)}</option>)}
              </select>
            </Field>
            <Field label="DB disk (optional)" hint="A faster disk for the OSD's metadata (block.db).">
              <select className={inputCls} value={dbDev} onChange={(e) => setDbDev(e.target.value)}>
                <option value="">Same disk</option>
                {journal.filter((d) => d.devpath !== dev).map((d) => <option key={d.devpath} value={d.devpath}>{diskLabel(d)}</option>)}
              </select>
            </Field>
            <Field label="DB size (GiB)" hint="Empty = Proxmox's default (10% of the OSD).">
              <input className={inputCls} type="number" min={1} step="any" value={dbSize} disabled={!dbDev} onChange={(e) => setDbSize(e.target.value)} />
            </Field>
            <Field label="WAL disk (optional)" hint="A faster disk for the write-ahead log (block.wal).">
              <select className={inputCls} value={walDev} onChange={(e) => setWalDev(e.target.value)}>
                <option value="">Same as the DB</option>
                {journal.filter((d) => d.devpath !== dev).map((d) => <option key={d.devpath} value={d.devpath}>{diskLabel(d)}</option>)}
              </select>
            </Field>
            <Field label="WAL size (GiB)" hint="Empty = Proxmox's default (1% of the OSD).">
              <input className={inputCls} type="number" min={0.5} step="any" value={walSize} disabled={!walDev} onChange={(e) => setWalSize(e.target.value)} />
            </Field>
            <Field label="Device class">
              <select className={inputCls} value={cls} onChange={(e) => setCls(e.target.value)}>
                <option value="">Detect</option>
                <option value="hdd">hdd</option>
                <option value="ssd">ssd</option>
                <option value="nvme">nvme</option>
              </select>
            </Field>
            <div className="lp-pa-field-wide">
              <Check label="Encrypt the OSD" checked={encrypted} onChange={setEncrypted} hint="The key stays in the cluster's monitors." />
            </div>
          </div>
        </>
      )}
    </FormDialog>
  );
};

export default CephOsds;
