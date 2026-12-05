import { FiChevronUp, FiChevronDown } from 'react-icons/fi';
import { useQuery, UseMutationResult } from '@tanstack/react-query';
import { useState, useMemo, useEffect } from 'react';
import { VM, Auth, Snapshot } from '../../types';
import { useApplyChanges } from '../../hooks/useApplyChanges';
import api from '../../api';

import VMNameCell from './Row/VMNameCell';
import CPUCell from './Row/CPUCell';
import RAMCell from './Row/RAMCell';
import IPAddressCell from './Row/IPAddressCell';
import HDDCell from './Row/HDDCell';
import StatusBadge from './Row/StatusBadge';
import ActionButtons from './ActionButtons/ActionButtons';
import ApplyButton from './ActionButtons/ApplyButton';
import ExpandedRow from './ExpandedRow/ExpandedRow';
import { useAccess } from '../../access';


interface TableRowProps {
  vm: VM;
  expandedRows: Set<number>;
  toggleRow: (vmid: number) => void;
  snapshotView: Set<number>;
  showSnapshots: (vmid: number) => void;
  pendingActions: { [vmid: number]: string[] };
  vmMutation: UseMutationResult<string, any, any, unknown>;
  snapshotMutation: UseMutationResult<string, any, any, unknown>;
  deleteSnapshotMutation: UseMutationResult<string, any, any, unknown>;
  createSnapshotMutation: UseMutationResult<string, any, any, unknown>;
  auth: Auth;
  node: string;
  openEditModal: (vm: VM) => void;
  editingVmid: number | null;
  cancelEdit: () => void;
  addAlert: (message: string, type: string) => void;
  refreshVMs: () => void;
  openConsole: (vmid: number) => void;
  hasRowAboveExpanded: boolean;
  loaderMinDuration: number;
  isSelected: boolean;
  onToggleSelect: () => void;
  existingVmNames: string[];
}

const getSnapshots = async ({
  node,
  vmid,
}: {
  node: string;
  vmid: number;
}): Promise<Snapshot[]> => {
  const { data } = await api.get<Snapshot[]>(`/vm/${node}/qemu/${vmid}/snapshots`);
  return data;
};

const TableRow = ({
  vm,
  expandedRows,
  toggleRow,
  snapshotView,
  pendingActions,
  vmMutation,
  snapshotMutation,
  deleteSnapshotMutation,
  createSnapshotMutation,
  auth,
  node,
  openEditModal,
  editingVmid,
  cancelEdit,
  addAlert,
  refreshVMs,
  loaderMinDuration,
  isSelected,
  onToggleSelect,
  existingVmNames,
}: TableRowProps) => {

  // Move applying state to individual row level
  const [isApplying, setIsApplying] = useState(false);

  const { data: snapshots, isLoading: snapshotsLoading, error: snapshotsError } = useQuery({
    queryKey: ['snapshots', node, vm.vmid],
    queryFn: () =>
      getSnapshots({ node, vmid: vm.vmid }),
    enabled: snapshotView.has(vm.vmid),
  });

  const [changesToApply, setChangesToApply] = useState<{
    vmname: string | null;
    cpu: number | null;
    ram: string | null;
  }>({
    vmname: null,
    cpu: null,
    ram: null,
  });

  // Cooldown so Apply disables immediately (duration provided by MachinesTable)
  const [cooldownActive, setCooldownActive] = useState(false);
  const startCooldown = () => {
    if (cooldownActive) return;
    setCooldownActive(true);
    setTimeout(() => setCooldownActive(false), loaderMinDuration);
  };
  const isApplyingOrCooldown = isApplying || cooldownActive;

  const hasChanges =
    changesToApply.vmname !== null ||
    changesToApply.cpu !== null ||
    changesToApply.ram !== null;

  const requiresVMStopped =
    (changesToApply.cpu !== null || changesToApply.ram !== null) &&
    vm.status === 'running';

  // Name, CPU and RAM edits save through update_config: the Settings and notes permission (src/access.ts).
  // Without it the edit controls stay disabled, as while a change is being applied.
  const mayConfig = useAccess().can('vm.config');
  const { applyChanges } = useApplyChanges({
    node,
    auth,
    vm,
    changesToApply,
    vmMutation,
    cancelEdit,
    setChangesToApply,
    setTableApplying: setIsApplying, // Now uses local state
    addAlert,
  });

  // Status badge hints - properly connected to ActionButtons
  const [resumeHints, setResumeHints] = useState<{ resumeShowing: boolean; resumeEnabled: boolean }>({
    resumeShowing: false,
    resumeEnabled: false,
  });
  const [rebootingHint, setRebootingHint] = useState(false);
  const [stoppingHint, setStoppingHint] = useState(false);

  // Log hint changes
  useEffect(() => {
    console.log('📡 TableRow VM', vm.vmid, 'received hints:', {
      rebootingHint,
      stoppingHint,
      vmStatus: vm.status
    });
  }, [rebootingHint, stoppingHint, vm.vmid, vm.status]);

  // Create a masked VM object for components that need consistent status
  const maskedVM = useMemo(() => {
    // Get pending actions for this VM
    const actionsForVm = pendingActions[vm.vmid] || [];
    const hasRebootPending = actionsForVm.includes('reboot') || rebootingHint;
    const hasStopPending = actionsForVm.includes('stop') || actionsForVm.includes('shutdown') || stoppingHint;
    const hasStartPending = actionsForVm.includes('start');

    let maskedStatus = vm.status;

    // Apply masking logic - during reboot, always show as running
    if (hasRebootPending) {
      maskedStatus = 'running';  // Force running status during reboot
    } else if (hasStopPending && vm.status !== 'stopped') {
      maskedStatus = 'running';  // Keep showing running until actually stopped
    } else if (hasStartPending && vm.status !== 'running') {
      maskedStatus = 'stopped';  // Keep showing stopped until actually running
    }

    console.log('🎭 TableRow VM', vm.vmid, 'masking status:', {
      originalStatus: vm.status,
      maskedStatus,
      hasRebootPending,
      hasStopPending,
      hasStartPending,
      rebootingHint,
      stoppingHint,
      pendingActions: actionsForVm,
      willPassToStatusBadge: maskedStatus,
      willPassToIPAddress: maskedStatus,
      FULL_PENDING_ACTIONS_OBJECT: pendingActions // Show entire pendingActions state
    });

    const result = {
      ...vm,
      status: maskedStatus,
      node
    };

    // Additional logging for StatusBadge props
    console.log('🟢 StatusBadge VM', vm.vmid, 'props:', {
      originalVMStatus: vm.status,
      maskedVMStatus: result.status,
      forcePlay: rebootingHint,
      forceStop: stoppingHint
    });

    return result;
  }, [vm, pendingActions, rebootingHint, stoppingHint, node]);

  const handleApplyWithCooldown = (e: React.MouseEvent<HTMLButtonElement>) => {
    startCooldown();
    applyChanges(e);
  };

  return (
    <>
      {requiresVMStopped && (
        <tr>
          <td colSpan={13} className="bg-yellow-600 text-white text-center py-2 text-xs sm:text-sm">
            <span className="font-medium">
              CPU or RAM changes require the VM to be stopped. Please stop the VM before applying changes.
            </span>
          </td>
        </tr>
      )}

      <tr className={`lp-vmrow group border-b border-gray-100 hover:bg-blue-50/40 transition-colors duration-150 text-sm
                      ${isSelected ? 'bg-blue-50' : ''}`}>
        {/* Checkbox */}
        <td
          data-col="select"
          className="px-3 py-3 text-center"
          onClick={e => { e.stopPropagation(); onToggleSelect(); }}
        >
          <input
            type="checkbox"
            checked={isSelected}
            onChange={onToggleSelect}
            onClick={e => e.stopPropagation()}
            aria-label={`Select ${vm.name}`}
            className="w-4 h-4 rounded border-gray-300 text-blue-600 cursor-pointer
                       focus:ring-2 focus:ring-blue-500/30 focus:ring-offset-0 accent-blue-600"
          />
        </td>

        <td
          data-col="toggle"
          className="px-2 py-3 text-center cursor-pointer text-gray-400 group-hover:text-blue-500 transition-colors"
          onClick={() => toggleRow(vm.vmid)}
        >
          {expandedRows.has(vm.vmid) ? (
            <FiChevronUp className="inline text-lg transform transition-transform" />
          ) : (
            <FiChevronDown className="inline text-lg transform transition-transform" />
          )}
        </td>

        <td data-col="id" className="px-3 py-3 text-center font-semibold text-blue-600">{vm.vmid}</td>

        <VMNameCell
          {...{ vm, editingVmid, openEditModal, cancelEdit, setChangesToApply, isApplying: isApplyingOrCooldown || !mayConfig }}
        />

        <td data-col="node" className="px-3 py-3 text-center">
          <span className="text-xs font-mono bg-gray-100 text-gray-600 px-1.5 py-0.5 rounded border border-gray-200">
            {vm.node || node}
          </span>
        </td>

        {/* Use masked VM for IP address display */}
        <IPAddressCell vm={maskedVM} />

        <td data-col="os" className="px-3 py-3 text-center text-gray-600">{vm.os}</td>

        <CPUCell
          {...{ vm, editingVmid, openEditModal, cancelEdit, setChangesToApply, isApplying: isApplyingOrCooldown || !mayConfig }}
        />

        <RAMCell
          {...{ vm, editingVmid, openEditModal, cancelEdit, setChangesToApply, isApplying: isApplyingOrCooldown || !mayConfig }}
        />

        <HDDCell hdd_sizes={vm.hdd_sizes} />

        <td data-col="config" className="px-2 py-1 text-center">
          <ApplyButton
            onClick={handleApplyWithCooldown}
            hasChanges={hasChanges}
            requiresVMStopped={requiresVMStopped}
            isApplying={isApplyingOrCooldown}
          />
        </td>

        <td data-col="state" className="px-2 py-3 text-center narrow-col">
          {/* Use masked status for StatusBadge */}
          <StatusBadge
            status={maskedVM.status}
            resumeShowing={resumeHints.resumeShowing}
            forcePlay={rebootingHint}
            forceStop={stoppingHint}
          />
        </td>

        <ActionButtons
          vm={vm}
          pendingActions={pendingActions}
          vmMutation={vmMutation}
          onToggleRow={() => toggleRow(vm.vmid)}
          auth={auth}
          addAlert={addAlert}
          refreshVMs={refreshVMs}
          isApplying={isApplying}
          existingVmNames={existingVmNames}
          onResumeHintsChange={setResumeHints}
          onRebootingHintChange={setRebootingHint}
          onStoppingHintChange={setStoppingHint}
        />
      </tr>

      <ExpandedRow
        vm={vm}
        node={node}
        auth={auth}
        addAlert={addAlert}
        snapshotView={snapshotView}
        expandedRows={expandedRows}
        snapshotMutation={snapshotMutation}
        deleteSnapshotMutation={deleteSnapshotMutation}
        createSnapshotMutation={createSnapshotMutation}
        pendingActions={pendingActions}
        snapshots={snapshots}
        snapshotsLoading={snapshotsLoading}
        snapshotsError={snapshotsError}
        refreshVMs={refreshVMs}
      />
    </>
  );
};

export default TableRow;