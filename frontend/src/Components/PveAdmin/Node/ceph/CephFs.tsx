import { useState } from 'react';
import { Plus } from 'lucide-react';
import api from '../../../../api';
import { useAccess } from '../../../../access';
import { usePveAction, usePveQuery, type AddAlert } from '../../pveAdminApi';
import { Btn, Check, DataTable, Field, FormDialog, LoadError, Loading, Note, Section, inputCls } from '../../ui';
import CephDaemons from './CephDaemons';
import { cephPath, type CephDaemon, type CephFs } from './cephApi';

/** CephFS: the file systems, their metadata servers, and creating one (needs a metadata server first). */
const CephFsTab = ({ node, addAlert }: { node: string; addAlert: AddAlert }) => {
  const { isAdmin } = useAccess();
  const q = usePveQuery<{ fs: CephFs[]; mds: CephDaemon[] }>(['ceph', node, 'fs'], cephPath(node, '/fs'), { refetchInterval: 30_000 });
  const { run, busy } = usePveAction(addAlert);
  const [creating, setCreating] = useState(false);
  const [name, setName] = useState('cephfs');
  const [pg, setPg] = useState('128');
  const [addStorage, setAddStorage] = useState(true);
  const noMds = (q.data?.mds ?? []).length === 0;

  const create = async () => {
    const ok = await run('create', () => api.post(cephPath(node, '/fs'), { name: name.trim() || 'cephfs', pg_num: Number(pg) || null, add_storage: addStorage }),
      { node, success: `CephFS ${name} created`, failure: "Couldn't create the CephFS", invalidate: [['ceph', node]] });
    if (ok) setCreating(false);
  };

  return (
    <div className="space-y-4">
      <Section
        flush
        title="File systems"
        description="CephFS is a shared POSIX file system on Ceph (for ISOs, templates, backups)."
        actions={(
          <Btn size="sm" tone="primary" icon={Plus} disabled={!isAdmin || noMds} onClick={() => setCreating(true)}
               title={!isAdmin ? 'Only an administrator can change Ceph' : noMds ? 'Create a metadata server first' : 'Create a CephFS'}>Create CephFS</Btn>
        )}
      >
        {q.isLoading ? <div className="lp-pa-section-body"><Loading /></div>
          : q.isError ? <div className="lp-pa-section-body"><LoadError error={q.error} what="CephFS" privilege="Sys.Audit" /></div>
          : (
            <>
              {noMds && <div className="lp-pa-section-body"><Note>A CephFS needs a metadata server: create one below first.</Note></div>}
              <DataTable
                caption="CephFS file systems"
                columns={[
                  { key: 'name', label: 'Name' },
                  { key: 'metadata_pool', label: 'Metadata pool', render: (f: CephFs) => f.metadata_pool || '—' },
                  { key: 'data_pools', label: 'Data pools', render: (f: CephFs) => f.data_pools.join(', ') || '—' },
                ]}
                rows={q.data?.fs ?? []}
                rowKey={(f) => f.name}
                empty="No CephFS yet."
              />
            </>
          )}
      </Section>
      <CephDaemons node={node} kind="mds" addAlert={addAlert} />
      {creating && (
        <FormDialog title="Create a CephFS" submitLabel="Create" busy={busy('create')} onClose={() => setCreating(false)} onSubmit={create}>
          <p className="text-sm text-gray-600">Proxmox creates a data pool and a metadata pool for it.</p>
          <Field label="Name">
            <input className={inputCls} required maxLength={128} pattern="[^:/\s]+" value={name} onChange={(e) => setName(e.target.value)} spellCheck={false} autoComplete="off" />
          </Field>
          <Field label="PGs for the data pool" hint="The metadata pool gets a quarter of this.">
            <input className={inputCls} type="number" min={8} max={32768} value={pg} onChange={(e) => setPg(e.target.value)} />
          </Field>
          <Check label="Add as Proxmox storage" checked={addStorage} onChange={setAddStorage} hint="Mounted on every node for ISOs, templates and backups." />
        </FormDialog>
      )}
    </div>
  );
};

export default CephFsTab;
