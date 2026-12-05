import { useCallback, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { FiPower, FiSquare } from 'react-icons/fi';
import ConfirmActionDialog from '../TableComponents/ActionButtons/ConfirmActionDialog';
import RemoveConfirmModal from '../TableComponents/ActionButtons/RemoveConfirmModal';
import {
  containersKey, errorText, powerAction, removeContainer, waitForTask, type Container, type PowerAction,
} from './containersApi';

export type CtBusy = PowerAction | 'remove';

export const BUSY_LABEL: Record<CtBusy, string> = {
  start: 'Starting…', shutdown: 'Shutting down…', stop: 'Stopping…', reboot: 'Rebooting…', remove: 'Removing…',
};

// Stop and Shutdown ask first, like the VM table (the user's choice for VMs, 2026-12-04).
const CONFIRM: Partial<Record<PowerAction, { title: string; message: string; label: string; tone: 'danger' | 'warning'; icon: typeof FiPower }>> = {
  stop: {
    title: 'Force stop this container?', label: 'Stop container', tone: 'danger', icon: FiSquare,
    message: 'Its processes are killed at once. Unsaved data in the container is lost. To let it close cleanly, use Shutdown.',
  },
  shutdown: {
    title: 'Shut down this container?', label: 'Shut down', tone: 'warning', icon: FiPower,
    message: 'Asks its init system to shut down. Its services stay unavailable until it is started again.',
  },
};

/*
 * Power actions and Remove for the Containers table. The row's spinner is tied to the Proxmox task, not to the
 * HTTP call that starts it: it stays until the task has stopped and the list was fetched again (CLAUDE.md rule).
 */
export const useContainerActions = (node: string, addAlert: (msg: string, type: string) => void) => {
  const qc = useQueryClient();
  const [busy, setBusy] = useState<Map<number, CtBusy>>(new Map());
  const [confirming, setConfirming] = useState<{ ct: Container; action: PowerAction } | null>(null);
  const [removing, setRemoving] = useState<Container | null>(null);

  const mark = (vmid: number, action: CtBusy | null) => setBusy((prev) => {
    const next = new Map(prev);
    if (action) next.set(vmid, action); else next.delete(vmid);
    return next;
  });

  const run = useCallback(async (ct: Container, action: CtBusy) => {
    setConfirming(null);
    setRemoving(null);
    mark(ct.vmid, action);
    try {
      const upid = action === 'remove' ? await removeContainer(node, ct.vmid) : await powerAction(node, ct.vmid, action);
      await waitForTask(node, upid, 1000);
      if (action === 'remove') addAlert(`Container ${ct.name} (CT ${ct.vmid}) was removed.`, 'success');
    } catch (err) {
      const verb = action === 'remove' ? 'remove' : action;
      addAlert(`Couldn't ${verb} ${ct.name} (CT ${ct.vmid}): ${errorText(err)}`, 'error');
    } finally {
      await qc.refetchQueries({ queryKey: containersKey(node) });
      mark(ct.vmid, null);
    }
  }, [node, addAlert, qc]);

  /** Start/Reboot run at once; Stop/Shutdown ask first. */
  const request = (ct: Container, action: PowerAction) => {
    if (busy.has(ct.vmid)) return;
    if (CONFIRM[action]) setConfirming({ ct, action });
    else run(ct, action);
  };

  const askRemove = (ct: Container) => {
    if (!busy.has(ct.vmid)) setRemoving(ct);
  };

  const c = confirming && CONFIRM[confirming.action];
  const dialogs = (
    <>
      {confirming && c && (
        <ConfirmActionDialog
          title={c.title}
          message={<><b>{confirming.ct.name}</b> (CT {confirming.ct.vmid}): {c.message}</>}
          confirmLabel={c.label}
          icon={c.icon}
          tone={c.tone}
          onConfirm={() => run(confirming.ct, confirming.action)}
          onCancel={() => setConfirming(null)}
        />
      )}
      {removing && (
        <RemoveConfirmModal
          vmName={removing.name}
          heading="Remove container"
          confirmLabel="Remove container"
          onConfirm={() => run(removing, 'remove')}
          onCancel={() => setRemoving(null)}
        />
      )}
    </>
  );

  return { busy, request, askRemove, dialogs };
};
