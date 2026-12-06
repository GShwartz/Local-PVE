import { useId } from 'react';
import { useIsFetching, useQueryClient } from '@tanstack/react-query';
import { Database, Disc3, Folder, HardDrive, Layers, Layers3 } from 'lucide-react';
import TabList, { tabDomId, type TabItem } from '../../common/Tabs';
import { AdminPage, RefreshButton } from '../ui';
import { setAdminTab, type AdminView } from '../adminNav';
import type { AddAlert } from '../pveAdminApi';
import DiskListPanel from './disks/DiskListPanel';
import { DirPanel, LvmPanel, ThinPanel, ZfsPanel } from './disks/VolumePanels';
import { diskKeys } from './disks/disksApi';
import '../../../CSS/pve-disks.css';

/*
 * PVE Management → Disks (node): mirrors Proxmox's node → Disks panel. Tabs: Disks (summary, list with partitions,
 * S.M.A.R.T., Initialize with GPT, Wipe), LVM, LVM-Thin, Directory, ZFS (list, create on unused disks, remove).
 * The tab is kept in the admin view store (view.tab), so the sidebar and a reload remember it. Only the selected
 * tab is mounted (each one reads Proxmox). Writes are admin-only and destructive: the dialogs make the user type
 * the device path or name, and the backend re-checks that the disk is unused before Proxmox sees the request.
 */

const TABS: TabItem[] = [
  { id: 'disks', label: 'Disks', icon: HardDrive },
  { id: 'lvm', label: 'LVM', icon: Layers },
  { id: 'lvmthin', label: 'LVM-Thin', icon: Layers3 },
  { id: 'directory', label: 'Directory', icon: Folder },
  { id: 'zfs', label: 'ZFS', icon: Database },
];

const DisksView = ({ view, addAlert }: { view: AdminView; addAlert: AddAlert }) => {
  const node = view.node as string;
  const uid = useId();
  const qc = useQueryClient();
  const key = ['pve-admin', ...diskKeys.all(node)];
  const fetching = useIsFetching({ queryKey: key }) > 0;
  const tab = TABS.some((t) => t.id === view.tab) ? (view.tab as string) : 'disks';

  const panel = (() => {
    switch (tab) {
      case 'lvm': return <LvmPanel node={node} addAlert={addAlert} />;
      case 'lvmthin': return <ThinPanel node={node} addAlert={addAlert} />;
      case 'directory': return <DirPanel node={node} addAlert={addAlert} />;
      case 'zfs': return <ZfsPanel node={node} addAlert={addAlert} />;
      default: return <DiskListPanel node={node} addAlert={addAlert} />;
    }
  })();

  return (
    <AdminPage
      title="Disks"
      icon={Disc3}
      crumb={`Node ${node}`}
      subtitle="Local disks, LVM, LVM-Thin, directories and ZFS pools of this node."
      actions={<RefreshButton busy={fetching} onClick={() => { void qc.invalidateQueries({ queryKey: key }); }} />}
    >
      <TabList tabs={TABS} selected={tab} onSelect={setAdminTab} label="Disk sections" idPrefix={uid} />
      <div role="tabpanel" id={`${uid}-panel`} aria-labelledby={tabDomId(uid, tab)} className="lp-pdk-panel">
        {panel}
      </div>
    </AdminPage>
  );
};

export default DisksView;
