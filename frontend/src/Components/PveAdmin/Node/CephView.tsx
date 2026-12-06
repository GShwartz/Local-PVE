import { useId, useState } from 'react';
import { Cylinder } from 'lucide-react';
import TabList, { tabDomId, type TabItem } from '../../common/Tabs';
import { setAdminTab, type AdminView } from '../adminNav';
import { usePveQuery, type AddAlert } from '../pveAdminApi';
import { AdminPage, LoadError, Loading, Note, Pill, RefreshButton } from '../ui';
import { CephInitForm, CephInstallCard } from './ceph/CephInstall';
import CephStatusTab from './ceph/CephStatus';
import CephDaemons from './ceph/CephDaemons';
import CephOsds from './ceph/CephOsds';
import CephPools from './ceph/CephPools';
import CephFsTab from './ceph/CephFs';
import { CephConfigTab, CephLogTab } from './ceph/CephConfigLog';
import { cephPath, healthTone, healthWord, type CephState } from './ceph/cephApi';
import '../../../CSS/pve-ceph.css';

/*
 * PVE Management → Ceph (2026-12-06). GET /ceph/state decides what the page shows:
 *   not installed   → what Ceph is + install options + "Install Ceph…" (a terminal on the node: pveceph install)
 *   not initialized → the configuration form (network, copies, first monitor + manager)
 *   no monitor      → a warning and the tabs (create or start a monitor on the Monitors tab)
 *   ok              → tabs: Status, Monitors, Managers, OSDs, Pools, CephFS, Configuration, Log
 * Writes are admin-only (the backend enforces it; Proxmox checks the account's own privileges too).
 */
const TABS: TabItem[] = [
  { id: 'status', label: 'Status' },
  { id: 'mon', label: 'Monitors' },
  { id: 'mgr', label: 'Managers' },
  { id: 'osd', label: 'OSDs' },
  { id: 'pool', label: 'Pools' },
  { id: 'fs', label: 'CephFS' },
  { id: 'config', label: 'Configuration' },
  { id: 'log', label: 'Log' },
];
const TAB_KEY = 'lpve-ceph-tab';

const CephView = ({ view, addAlert }: { view: AdminView; addAlert: AddAlert }) => {
  const node = view.node!;
  const uid = useId();
  const q = usePveQuery<CephState>(['ceph', node, 'state'], cephPath(node, '/state'), { refetchInterval: 15_000 });
  const [tab, setTab] = useState<string>(() => {
    const t = view.tab ?? localStorage.getItem(TAB_KEY);
    return TABS.some((x) => x.id === t) ? t! : 'status';
  });
  const pick = (t: string) => {
    setTab(t);
    setAdminTab(t);
    try { localStorage.setItem(TAB_KEY, t); } catch { /* ignore */ }
  };

  const st = q.data;
  const managed = st?.state === 'ok' || st?.state === 'no_monitor';
  // With no monitor answering, the status tab has nothing to show: start on Monitors.
  const shown = st?.state === 'no_monitor' && tab === 'status' ? 'mon' : tab;
  const tabs = st?.state === 'no_monitor' ? TABS.filter((t) => t.id === 'mon' || t.id === 'mgr' || t.id === 'config' || t.id === 'log') : TABS;
  const health = st?.status?.health.status;

  return (
    <AdminPage
      title="Ceph"
      crumb={`Node ${node}`}
      icon={Cylinder}
      subtitle={st?.state === 'ok' ? (
        <span className="inline-flex items-center gap-2">
          <Pill tone={healthTone(health)}>{healthWord(health)}</Pill>
          {st.version && <span>Ceph {st.version}</span>}
        </span>
      ) : 'Distributed storage for VM disks and a shared file system.'}
      readOnlyNote={managed ? true : false}
      actions={<RefreshButton onClick={() => void q.refetch()} busy={q.isFetching} />}
    >
      {q.isLoading ? <Loading what="Checking Ceph on this node…" />
        : q.isError ? <LoadError error={q.error} what="the Ceph state" privilege="Sys.Audit" />
        : !st ? null
        : st.state === 'not_installed' ? <CephInstallCard node={node} message={st.message} onInstalled={() => void q.refetch()} />
        : st.state === 'not_initialized' ? <CephInitForm node={node} version={st.version} addAlert={addAlert} onDone={() => void q.refetch()} />
        : st.state === 'forbidden' ? (
          <LoadError error={{ response: { status: 403 } }} what="Ceph's state" privilege="Sys.Audit" />
        ) : st.state === 'error' || st.state === 'unauthorized' ? (
          <Note tone="error"><p>Couldn't read Ceph's state on {node}: {st.message || 'unknown error'}</p></Note>
        ) : (
          <>
            {st.state === 'no_monitor' && (
              <Note tone="warn">
                <div>
                  <p className="font-semibold">Ceph is configured, but no monitor answers.</p>
                  <p>Create a monitor on the Monitors tab, or start the one that is stopped. Proxmox says: <code>{st.message}</code></p>
                </div>
              </Note>
            )}
            <TabList tabs={tabs} selected={shown} onSelect={pick} label="Ceph sections" idPrefix={uid} className="border-b border-gray-200" />
            <div role="tabpanel" aria-labelledby={tabDomId(uid, shown)} className="lp-pceph-panel">
              {shown === 'status' && st.status && <CephStatusTab status={st.status} />}
              {shown === 'mon' && <CephDaemons node={node} kind="mon" addAlert={addAlert} />}
              {shown === 'mgr' && <CephDaemons node={node} kind="mgr" addAlert={addAlert} />}
              {shown === 'osd' && <CephOsds node={node} addAlert={addAlert} />}
              {shown === 'pool' && <CephPools node={node} addAlert={addAlert} />}
              {shown === 'fs' && <CephFsTab node={node} addAlert={addAlert} />}
              {shown === 'config' && <CephConfigTab node={node} />}
              {shown === 'log' && <CephLogTab node={node} />}
            </div>
          </>
        )}
    </AdminPage>
  );
};

export default CephView;
