import React, { useState, useEffect, useCallback, useRef } from 'react';
import { FiLoader, FiPause, FiPlay } from 'react-icons/fi';
import { VM, Auth, TaskStatus } from '../../../types';
import { UseMutationResult } from '@tanstack/react-query';
import ActionButton from './ActionButton';
import ConfirmActionDialog from './ConfirmActionDialog';
import api from '../../../api';

interface SuspendResumeButtonProps {
  vm: VM;
  node: string;
  auth: Auth;
  vmMutation: UseMutationResult<
    string,
    any,
    { vmid: number; action: string; name?: string },
    unknown
  >;
  addAlert: (message: string, type: string) => void;
  refreshVMs: () => void;
  disabled: boolean;
  isPending: boolean;
  setSuspending: (state: boolean) => void;
  onHintsChange?: (hints: { resumeShowing: boolean; resumeEnabled: boolean }) => void;
}

const SuspendResumeButton: React.FC<SuspendResumeButtonProps> = ({
  vm,
  node,
  auth,
  vmMutation,
  addAlert,
  refreshVMs,
  disabled,
  isPending,
  setSuspending,
  onHintsChange,
}) => {
  const [forceDelay, setForceDelay] = useState(false);
  const [confirming, setConfirming] = useState(false);

  // Proxmox keeps status "running" for a paused VM; the pause is in qmpstatus. (This used to
  // guess "suspended" from a missing IP, so every running VM without a guest agent showed Resume.)
  const serverPaused =
    vm.qmpstatus === 'paused' || vm.qmpstatus === 'suspended' || vm.status === 'paused';
  const [localSuspended, setLocalSuspended] = useState(serverPaused);

  // Follow the server when it changes (e.g. paused or resumed from the Proxmox UI), except
  // while our own suspend/resume is in flight: then the task result decides.
  const busyRef = useRef(false);
  busyRef.current = forceDelay;
  useEffect(() => {
    if (!busyRef.current) setLocalSuspended(serverPaused);
  }, [serverPaused]);

  // Use ref to track the last sent hints to prevent unnecessary calls
  const lastHintsRef = useRef<{ resumeShowing: boolean; resumeEnabled: boolean } | null>(null);

  const shouldDisableDueToState =
    vm.ip_address === 'N/A' && vm.status !== 'running';

  const isButtonDisabled =
    disabled || isPending || shouldDisableDueToState || forceDelay;

  const action = localSuspended ? 'resume' : 'suspend';
  const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

  // Step 1: the Proxmox task. A pause task finishes almost at once, so on its own it
  // doesn't prove the VM is paused yet.
  const waitForTask = async (upid: string): Promise<boolean> => {
    for (let i = 0; i < 120; i++) {
      try {
        const { data } = await api.get<TaskStatus>(`/task/${node}/${upid}`);
        if (data.status === 'stopped') return data.exitstatus === 'OK';
      } catch {
        return false;
      }
      await sleep(1000);
    }
    return false;
  };

  // Step 2: the VM itself reports the new state (qmpstatus "paused" or "running"; status stays
  // "running" either way). Returns true once it does, false if it doesn't within ~30 s.
  const waitForVmState = async (target: 'paused' | 'running'): Promise<boolean> => {
    for (let i = 0; i < 60; i++) {
      try {
        const { data } = await api.get<{ status: string; qmpstatus?: string }>(`/vm/${node}/qemu/${vm.vmid}/status`);
        if (data.qmpstatus === undefined) return true; // older backend without qmpstatus: the task result has to do
        if (data.qmpstatus === target) return true;
      } catch {
        // transient; keep polling
      }
      await sleep(500);
    }
    return false;
  };

  // Suspend asks first (the guest freezes); Resume runs at once.
  const handleClick = (e: React.MouseEvent) => {
    e.stopPropagation();
    if (isButtonDisabled) return;
    if (action === 'suspend') setConfirming(true);
    else run();
  };

  const run = async () => {
    if (isButtonDisabled) return;

    // The button shows "Suspending…"/"Resuming…" and the row's progress bar runs until the
    // VM reports the new state; only then does the button switch.
    setSuspending(true);
    setForceDelay(true);
    addAlert(
      `${action === 'suspend' ? 'Suspending' : 'Resuming'} VM "${vm.name}"...`,
      'info'
    );

    const target = action === 'suspend' ? 'paused' : 'running';
    let result: 'ok' | 'task-failed' | 'not-confirmed' = 'task-failed';
    try {
      // mutateAsync, not mutate(…, { onSuccess }): vmMutation is shared by every row, and
      // per-call callbacks only fire for the most recent mutate() call.
      const upid = await vmMutation.mutateAsync({ vmid: vm.vmid, action, name: vm.name });
      if (await waitForTask(upid)) {
        result = (await waitForVmState(target)) ? 'ok' : 'not-confirmed';
      }
    } catch {
      result = 'task-failed';
    }

    if (result === 'ok') {
      setLocalSuspended(action === 'suspend');
      addAlert(`VM "${vm.name}" ${action === 'suspend' ? 'suspended' : 'resumed'}.`, 'success');
    } else if (result === 'not-confirmed') {
      addAlert(`VM "${vm.name}" did not report ${target} after the ${action} task. Check it in Proxmox.`, 'error');
    } else {
      addAlert(`Failed to ${action} VM "${vm.name}".`, 'error');
    }
    refreshVMs();
    setForceDelay(false);
    setSuspending(false);
  };

  // Memoized hint calculation to prevent unnecessary re-renders
  const calculateHints = useCallback(() => {
    const resumeShowing = localSuspended;
    const resumeEnabled = resumeShowing && !isButtonDisabled;
    return { resumeShowing, resumeEnabled };
  }, [localSuspended, isButtonDisabled]);

  // 🔗 Send live hints to parent for StatusBadge - but only when they actually change
  useEffect(() => {
    const newHints = calculateHints();

    // Only call onHintsChange if the hints actually changed
    if (!lastHintsRef.current ||
      lastHintsRef.current.resumeShowing !== newHints.resumeShowing ||
      lastHintsRef.current.resumeEnabled !== newHints.resumeEnabled) {

      lastHintsRef.current = newHints;
      onHintsChange?.(newHints);
    }
  }, [calculateHints]);

  // forceDelay is true from the click until the VM has confirmed the new state.
  const inFlightLabel = localSuspended ? 'Resuming…' : 'Suspending…';

  return (
    <>
    <ActionButton
      onClick={handleClick}
      disabled={isButtonDisabled}
      variant={localSuspended ? 'green' : 'yellow'}
      title={forceDelay ? inFlightLabel : localSuspended ? 'Resume' : 'Suspend'}
      aria-busy={forceDelay || undefined}
    >
      {forceDelay
        ? <><FiLoader size={13} className="animate-spin" aria-hidden="true" /> <span className="lp-btn-label">{inFlightLabel}</span></>
        : localSuspended
          ? <><FiPlay size={13} aria-hidden="true" /> <span className="lp-btn-label">Resume</span></>
          : <><FiPause size={13} aria-hidden="true" /> <span className="lp-btn-label">Suspend</span></>}
    </ActionButton>
    {confirming && (
      <ConfirmActionDialog
        title="Suspend this VM?"
        message={<>Pauses <b>{vm.name}</b> in memory. It stops responding, including on the network, until you resume it.</>}
        confirmLabel="Suspend"
        icon={FiPause}
        tone="warning"
        onConfirm={() => { setConfirming(false); run(); }}
        onCancel={() => setConfirming(false)}
      />
    )}
    </>
  );
};

export default SuspendResumeButton;