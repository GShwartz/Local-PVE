import { useState } from 'react';

import SnapshotsView from './SnapshotsComponents/SnapshotsView';
import DisksView from './DiskModal/DiskView';
import NetworkingView from './Networking/NetworkingView';
import FirewallView from './Firewall/FirewallView';
import ExpandedCards, { type ExpandedCard } from './Cards/ExpandedCards';
import { VM, Snapshot } from '../../../types';
import { UseMutationResult } from '@tanstack/react-query';


interface ExpandedRowProps {
  vm: VM;
  node: string;
  auth: { csrf_token: string; ticket: string };
  addAlert: (msg: string, type: string) => void;
  snapshotView: Set<number>;
  expandedRows: Set<number>;
  snapshotMutation: UseMutationResult<string, any, any, unknown>;
  deleteSnapshotMutation: UseMutationResult<string, any, any, unknown>;
  createSnapshotMutation: UseMutationResult<string, any, any, unknown>;
  pendingActions: { [vmid: number]: string[] };
  snapshots?: Snapshot[];
  snapshotsLoading: boolean;
  snapshotsError: any;
  refreshVMs: () => void;
}

const ExpandedRow = ({
  vm,
  node,
  auth,
  addAlert,
  snapshotView,
  expandedRows,
  snapshotMutation,
  deleteSnapshotMutation,
  createSnapshotMutation,
  pendingActions,
  snapshots,
  snapshotsLoading,
  snapshotsError,
  refreshVMs,
}: ExpandedRowProps) => {
  const hasSnapshots = (snapshots?.length ?? 0) > 0;
  const [isAddingDisk, setIsAddingDisk] = useState(false);
  // Bumped when the Firewall card changes a NIC's firewall flag, so Networking reloads its NICs.
  const [netRefreshKey, setNetRefreshKey] = useState(0);

  if (!expandedRows.has(vm.vmid)) return null;

  // The expanded area's cards. The user can re-order them (ExpandedCards / useCardOrder);
  // this list is the default order. To add a card, add an entry with a new, stable id.
  const cards: ExpandedCard[] = [
    {
      id: 'disks',
      title: 'Disks',
      content: (
        <DisksView
          vm={vm}
          node={node}
          auth={auth}
          addAlert={addAlert}
          refreshVMs={refreshVMs}
          snapshots={snapshots}
          hasSnapshots={hasSnapshots}
          setIsAddingDisk={setIsAddingDisk}
          isAddingDisk={isAddingDisk}
        />
      ),
    },
    {
      id: 'networking',
      title: 'Networking',
      content: (
        <NetworkingView
          vm={vm}
          node={node}
          auth={auth}
          addAlert={addAlert}
          refreshVMs={refreshVMs}
          refreshKey={netRefreshKey}
        />
      ),
    },
    {
      id: 'snapshots',
      title: 'Snapshots',
      visible: snapshotView.has(vm.vmid),
      content: (
        <SnapshotsView
          vm={vm}
          snapshots={snapshots}
          snapshotsLoading={snapshotsLoading}
          snapshotsError={snapshotsError}
          snapshotMutation={snapshotMutation}
          deleteSnapshotMutation={deleteSnapshotMutation}
          createSnapshotMutation={createSnapshotMutation}
          pendingActions={pendingActions}
          isAddingDisk={isAddingDisk}
          node={node}
          auth={auth}
          addAlert={addAlert}
        />
      ),
    },
    {
      id: 'firewall',
      title: 'Firewall',
      fullWidth: true, // the rules table needs the room
      content: (
        <FirewallView
          vm={vm}
          node={node}
          addAlert={addAlert}
          onNicChange={() => setNetRefreshKey((k) => k + 1)}
        />
      ),
    },
  ];

  return (
    <tr className="relative">
      <td colSpan={13} className="px-2 py-2 align-top relative bg-gray-100">
        <ExpandedCards cards={cards} label={`Details of VM ${vm.vmid}${vm.name ? ` (${vm.name})` : ''}`} />
      </td>
    </tr>
  );
};

export default ExpandedRow;
