import { useState } from 'react';
import { Plus, Trash2 } from 'lucide-react';
import api from '../../../../api';
import { useAccess } from '../../../../access';
import { enc, usePveAction, usePveQuery, type AddAlert } from '../../pveAdminApi';
import { Btn, Check, DataTable, Field, FormDialog, LoadError, Loading, Pill, Section, inputCls, useConfirm, type Column } from '../../ui';
import { cephPath, type CephDaemon } from './cephApi';

/** Monitors, managers or metadata servers: list, create (on this node), destroy. */
export type DaemonKind = 'mon' | 'mgr' | 'mds';
const LABEL: Record<DaemonKind, [string, string]> = {
  mon: ['Monitor', 'Monitors'], mgr: ['Manager', 'Managers'], mds: ['Metadata server', 'Metadata servers'],
};
const INTRO: Record<DaemonKind, string> = {
  mon: 'Monitors keep the cluster map. Run an odd number (3 is typical), each on a different node, so a majority stays in quorum.',
  mgr: 'Managers collect metrics and run modules. One is active; the others wait as standbys.',
  mds: 'Metadata servers run CephFS. Create one per node that should serve the file system.',
};
const ID_PATTERN = '[a-zA-Z0-9]([a-zA-Z0-9\\-]*[a-zA-Z0-9])?';

export const stateTone = (s: string): 'green' | 'red' | 'gray' | 'amber' =>
  /running|active|up/.test(s) ? 'green' : /stopped|down|error|failed/.test(s) ? 'red' : /standby/.test(s) ? 'amber' : 'gray';

const CephDaemons = ({ node, kind, addAlert }: { node: string; kind: DaemonKind; addAlert: AddAlert }) => {
  const { isAdmin } = useAccess();
  const [one, many] = LABEL[kind];
  const q = usePveQuery<{ items: CephDaemon[] }>(['ceph', node, kind], cephPath(node, `/${kind}`), { refetchInterval: 15_000 });
  const { run, busy } = usePveAction(addAlert);
  const [confirmDialog, confirm] = useConfirm();
  const [creating, setCreating] = useState(false);
  const [id, setId] = useState(node);
  const [addr, setAddr] = useState('');
  const [hot, setHot] = useState(false);

  const items = q.data?.items ?? [];
  const exists = items.some((d) => d.name === id);

  const create = async () => {
    const body: Record<string, unknown> = { id: id.trim() || node };
    if (kind === 'mon' && addr.trim()) body.mon_address = addr.trim();
    if (kind === 'mds') body.hotstandby = hot;
    const ok = await run('create', () => api.post(cephPath(node, `/${kind}`), body),
      { node, success: `${one} ${body.id as string} created`, failure: `Couldn't create the ${one.toLowerCase()}`, invalidate: [['ceph', node]] });
    if (ok) setCreating(false);
  };

  const destroy = async (d: CephDaemon) => {
    const last = items.length === 1;
    const okd = await confirm({
      title: `Destroy ${one.toLowerCase()} ${d.name}?`,
      message: (
        <>
          Proxmox stops <strong>{d.name}</strong>{d.host ? <> on {d.host}</> : null} and removes it.
          {kind === 'mon' && (last ? ' It is the only monitor: Ceph stops working without one.' : ' Keep a majority of monitors running, or the cluster loses quorum.')}
          {kind === 'mgr' && last && ' It is the only manager: status and metrics stop until you create another.'}
        </>
      ),
      confirmLabel: `Destroy ${one.toLowerCase()}`,
    });
    if (!okd) return;
    await run(`del:${d.name}`, () => api.delete(cephPath(node, `/${kind}/${enc(d.name)}`)),
      { node, success: `${one} ${d.name} destroyed`, failure: `Couldn't destroy ${d.name}`, invalidate: [['ceph', node]] });
  };

  const columns: Column<CephDaemon>[] = [
    { key: 'name', label: 'Name' },
    { key: 'host', label: 'Host' },
    { key: 'addr', label: 'Address', render: (d) => (d.addr ? <code className="text-xs">{d.addr}</code> : '—') },
    { key: 'state', label: 'State', render: (d) => <Pill tone={stateTone(d.state)}>{d.state}</Pill> },
    ...(kind === 'mon' ? [{ key: 'quorum', label: 'Quorum', render: (d: CephDaemon) => (d.quorum ? <Pill tone="green">In quorum</Pill> : <Pill tone="red">Out</Pill>) }] : []),
    ...(kind === 'mds' ? [{ key: 'fs_name', label: 'File system', render: (d: CephDaemon) => d.fs_name || '—' }] : []),
    { key: 'version', label: 'Version', render: (d) => d.version || '—' },
  ];

  return (
    <Section
      flush
      title={many}
      description={INTRO[kind]}
      actions={(
        <Btn size="sm" tone="primary" icon={Plus} disabled={!isAdmin} onClick={() => { setId(node); setAddr(''); setHot(false); setCreating(true); }}
             title={isAdmin ? `Create a ${one.toLowerCase()} on ${node}` : 'Only an administrator can change Ceph'}>
          Create {one.toLowerCase()}
        </Btn>
      )}
    >
      {q.isLoading ? <div className="lp-pa-section-body"><Loading /></div>
        : q.isError ? <div className="lp-pa-section-body"><LoadError error={q.error} what={`the Ceph ${many.toLowerCase()}`} privilege="Sys.Audit" /></div>
        : (
          <DataTable
            caption={`Ceph ${many.toLowerCase()}`}
            columns={columns}
            rows={items}
            rowKey={(d) => d.name}
            empty={`No ${many.toLowerCase()} yet.`}
            actions={isAdmin ? (d) => (
              <Btn size="sm" tone="ghost" icon={Trash2} busy={busy(`del:${d.name}`)} onClick={() => destroy(d)}
                   aria-label={`Destroy ${one.toLowerCase()} ${d.name}`} title="Destroy"><span className="sr-only">Destroy</span></Btn>
            ) : undefined}
          />
        )}
      {creating && (
        <FormDialog title={`Create a ${one.toLowerCase()} on ${node}`} submitLabel="Create" busy={busy('create')}
                    onClose={() => setCreating(false)} onSubmit={create}>
          <p className="text-sm text-gray-600">Proxmox creates it on <strong>{node}</strong> (the node this page manages) and starts it.</p>
          <Field label="ID" hint={exists ? `There is already a ${one.toLowerCase()} called ${id}.` : 'Usually the node name.'}>
            <input className={inputCls} value={id} required maxLength={200} pattern={ID_PATTERN} onChange={(e) => setId(e.target.value)}
                   spellCheck={false} autoComplete="off" />
          </Field>
          {kind === 'mon' && (
            <Field label="Address (optional)" hint="Proxmox picks the node's address in Ceph's public network when empty.">
              <input className={inputCls} value={addr} onChange={(e) => setAddr(e.target.value)} placeholder="10.0.0.100" spellCheck={false} autoComplete="off" />
            </Field>
          )}
          {kind === 'mds' && (
            <Check label="Hot standby" checked={hot} onChange={setHot}
                   hint="Follows the active server's journal for a faster takeover; uses more resources." />
          )}
        </FormDialog>
      )}
      {confirmDialog}
    </Section>
  );
};

export default CephDaemons;
