import { useId } from 'react';
import {
  Archive, Box, Disc3, FileCode2, FileInput, HardDrive, Layers, LayoutDashboard, PackageOpen, ShieldCheck, type LucideIcon,
} from 'lucide-react';
import TabList, { tabDomId, type TabItem } from '../../common/Tabs';
import { setAdminTab, type AdminView } from '../adminNav';
import type { AddAlert } from '../pveAdminApi';
import { AdminPage, LoadError, Loading, Note, Pill, RefreshButton } from '../ui';
import { STORAGE_TYPE, TAB_CONTENT, useSummary, type TabId } from './storage/storageApi';
import SummaryTab from './storage/SummaryTab';
import ContentTab from './storage/ContentTab';
import PermissionsTab from './storage/PermissionsTab';
import '../../../CSS/pve-storage.css';

/*
 * PVE Management → one storage of a node (local, local-lvm, vms…). A single generic view: its tabs follow the
 * storage's content types (the backend's summary says which), so any storage on any node works. The open tab is
 * kept in the admin view store (setAdminTab) and per storage in localStorage `lpve-pst-tab:<node>:<storage>`, so
 * reopening the storage from the sidebar (which opens it without a tab) lands on the last tab used there.
 */
const TAB_META: Record<TabId, { label: string; icon: LucideIcon }> = {
  summary: { label: 'Summary', icon: LayoutDashboard },
  backups: { label: 'Backups', icon: Archive },
  'vm-disks': { label: 'VM Disks', icon: HardDrive },
  'ct-volumes': { label: 'CT Volumes', icon: Box },
  iso: { label: 'ISO Images', icon: Disc3 },
  templates: { label: 'CT Templates', icon: PackageOpen },
  import: { label: 'Import', icon: FileInput },
  snippets: { label: 'Snippets', icon: FileCode2 },
  permissions: { label: 'Permissions', icon: ShieldCheck },
};

const StorageContentView = ({ view, addAlert }: { view: AdminView; addAlert: AddAlert }) => {
  const idPrefix = useId();
  const node = view.node ?? '';
  const storage = view.storage ?? '';
  const q = useSummary(node, storage);
  const s = q.data;
  const tabIds: TabId[] = s?.tabs?.length ? s.tabs : ['summary', 'permissions'];
  // The sidebar opens a storage without a tab: fall back to the last tab used on this storage (own key per node+storage).
  const memKey = `lpve-pst-tab:${node}:${storage}`;
  const remembered = (() => { try { return localStorage.getItem(memKey); } catch { return null; } })();
  const tab: TabId = tabIds.includes(view.tab as TabId) ? (view.tab as TabId)
    : tabIds.includes(remembered as TabId) ? (remembered as TabId) : 'summary';
  const selectTab = (id: string) => {
    try { localStorage.setItem(memKey, id); } catch { /* ignore */ }
    setAdminTab(id);
  };
  const tabs: TabItem[] = tabIds.map((id) => ({ id, label: TAB_META[id]?.label ?? id, icon: TAB_META[id]?.icon ?? Layers }));
  const content = TAB_CONTENT[tab] ?? null;

  if (!storage) {
    return (
      <AdminPage title="Storage" crumb={`Node ${node}`} icon={HardDrive} readOnlyNote={false}>
        <Note>Pick a storage under PVE Management in the sidebar.</Note>
      </AdminPage>
    );
  }

  return (
    <AdminPage
      title={storage}
      crumb={`Node ${node} · Storage`}
      icon={HardDrive}
      subtitle={s ? (
        <span className="lp-pst-sub">
          <span>{STORAGE_TYPE[s.type ?? ''] ?? s.type ?? 'Storage'}</span>
          {!s.enabled && <Pill tone="amber">Disabled</Pill>}
          {s.enabled && !s.active && <Pill tone="red">Not active</Pill>}
          {s.shared && <Pill tone="blue">Shared</Pill>}
        </span>
      ) : undefined}
      readOnlyNote="Read-only: only an administrator uploads, deletes or changes permissions here."
      actions={<RefreshButton onClick={() => void q.refetch()} busy={q.isFetching && !q.isLoading} />}
    >
      {q.error ? <LoadError error={q.error} what={`storage ${storage}`} privilege="Datastore.Audit" path={`/storage/${storage}`} />
        : q.isLoading || !s ? <Loading what={`Loading ${storage}…`} /> : (
          <section className="lp-pa-section">
            <TabList tabs={tabs} selected={tab} onSelect={selectTab} label={`Storage ${storage}`} idPrefix={idPrefix}
                     className="border-b border-gray-200 px-3" />
            <div role="tabpanel" aria-labelledby={tabDomId(idPrefix, tab)} className="lp-pst-panel">
              {tab === 'summary' && <SummaryTab node={node} summary={s} />}
              {content && <ContentTab key={content} node={node} storage={storage} content={content} summary={s} addAlert={addAlert} />}
              {tab === 'permissions' && <PermissionsTab node={node} storage={storage} addAlert={addAlert} />}
            </div>
          </section>
        )}
    </AdminPage>
  );
};

export default StorageContentView;
