import { UseMutationResult } from '@tanstack/react-query';
import { FiPlus } from 'react-icons/fi';
import { VM, Snapshot, Auth } from '../../../../types';
import { useState } from 'react';
import styles from '../../../../CSS/ExpandedArea.module.css';
import SnapshotModal from './SnapshotModal';

type SnapshotVars = { vmid: number; snapname: string; name?: string };

interface SnapshotsViewProps {
  vm: VM;
  snapshots?: Snapshot[];
  snapshotsLoading: boolean;
  snapshotsError: any;
  snapshotMutation: UseMutationResult<string, any, SnapshotVars, unknown>;
  deleteSnapshotMutation: UseMutationResult<string, any, SnapshotVars, unknown>;
  createSnapshotMutation: UseMutationResult<string, any, SnapshotVars, unknown>;
  pendingActions: { [vmid: number]: string[] };
  isAddingDisk?: boolean;
  node: string;
  auth: Auth;
  addAlert: (message: string, type: string) => void;
}

const Spinner = ({ className = 'h-3.5 w-3.5' }: { className?: string }) => (
  <svg className={`animate-spin ${className}`} fill="none" viewBox="0 0 24 24" aria-hidden="true">
    <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="4" />
    <path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z" />
  </svg>
);

const Busy = ({ label }: { label: string }) => (
  <span className="flex items-center gap-1.5 text-xs text-gray-500 ml-auto" role="status">
    <Spinner />
    {label}
  </span>
);

/*
 * Progress here follows pendingActions (`create-<name>`, `revert-<name>`, `delete-<name>`),
 * which the snapshot mutations in vmMutations.tsx keep until the Proxmox task has
 * finished and the list has been refetched. The mutations' own isPending only covers
 * the HTTP request that starts the task, which returns at once.
 */
const SnapshotsView = ({
  vm,
  snapshots,
  snapshotsLoading,
  snapshotsError,
  snapshotMutation,
  deleteSnapshotMutation,
  createSnapshotMutation,
  pendingActions,
  isAddingDisk,
  addAlert,
}: SnapshotsViewProps) => {
  const actions = pendingActions[vm.vmid] ?? [];
  const pendingNames = (prefix: string) =>
    actions.filter((a) => a.startsWith(prefix)).map((a) => a.slice(prefix.length));
  const creating = pendingNames('create-');
  const reverting = pendingNames('revert-');
  const deleting = pendingNames('delete-');
  const snapshotTaskRunning = creating.length > 0 || reverting.length > 0 || deleting.length > 0;
  const busy = snapshotTaskRunning || !!isAddingDisk;

  // Inline confirmation: which snapshot is asking "Confirm …?"
  const [confirm, setConfirm] = useState<{ name: string; kind: 'revert' | 'remove' } | null>(null);

  const [isModalOpen, setIsModalOpen] = useState(false);
  const [snapshotName, setSnapshotName] = useState('');

  const openModal = () => setIsModalOpen(true);
  const closeModal = () => {
    setIsModalOpen(false);
    setSnapshotName('');
  };

  const isValidSnapshotName = (name: string): boolean => /^[a-zA-Z0-9_+.-]{2,40}$/.test(name);

  const createSnapshot = (snapname: string) => {
    // The form closes once Proxmox has accepted the task; the list then shows the new
    // snapshot as "Creating…" until the task finishes. On error the form stays open.
    createSnapshotMutation.mutate({ vmid: vm.vmid, snapname, name: vm.name }, { onSuccess: closeModal });
  };

  const confirmAction = (name: string, kind: 'revert' | 'remove') => {
    setConfirm(null);
    const vars = { vmid: vm.vmid, snapname: name, name: vm.name };
    if (kind === 'remove') deleteSnapshotMutation.mutate(vars);
    else snapshotMutation.mutate(vars);
  };

  const existing = new Set((snapshots ?? []).map((s) => s.name));
  // Snapshots being created that the list doesn't have yet (shown at the end, where Proxmox adds them).
  const placeholders = creating.filter((name) => !existing.has(name));
  const rows: { name: string; snapshot?: Snapshot }[] = [
    ...(snapshots ?? []).map((s) => ({ name: s.name, snapshot: s })),
    ...placeholders.map((name) => ({ name })),
  ];

  return (
    <div className="w-full flex-1 min-h-[300px] max-h-[600px] overflow-y-auto overflow-x-hidden">
      {snapshotsLoading && <p className="sr-only">Loading snapshots...</p>}
      {snapshotsError && <p className="text-red-500">Error loading snapshots: {snapshotsError.message}</p>}

      <div className={styles.cardHeader}>
        <div className="flex items-center gap-2 flex-1">
          <h5 className={styles.cardTitle}>{isModalOpen ? 'Take Snapshot' : 'Snapshots'}</h5>
        </div>
        <div className="flex items-center gap-2">
          {isModalOpen ? (
            <button
              onClick={closeModal}
              disabled={createSnapshotMutation.isPending}
              className="p-1.5 hover:bg-red-50 hover:text-red-600 rounded-md transition-all duration-200 group disabled:opacity-40 disabled:cursor-not-allowed"
              aria-label="Close snapshot form"
            >
              <svg className="w-4 h-4 group-hover:rotate-90 group-hover:scale-110 transition-all duration-200" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M6 18L18 6M6 6l12 12" />
              </svg>
            </button>
          ) : (
            <button
              onClick={openModal}
              disabled={busy}
              className={`${styles.button} ${busy ? styles['button-disabled'] : styles['button-blue']}`}
            >
              {creating.length > 0 ? (
                <><Spinner className="h-3.5 w-3.5 mr-1 inline-block" /> Creating…</>
              ) : (
                <><FiPlus className="inline-block mr-1" /> Take Snapshot</>
              )}
            </button>
          )}
        </div>
      </div>

      {isModalOpen && (
        <SnapshotModal
          closeModal={closeModal}
          snapshotName={snapshotName}
          setSnapshotName={setSnapshotName}
          snapshots={snapshots}
          snapshotsLoading={snapshotsLoading}
          isSubmitting={createSnapshotMutation.isPending}
          isBlocked={busy}
          onCreate={createSnapshot}
          isValidSnapshotName={isValidSnapshotName}
          addAlert={addAlert}
        />
      )}

      {snapshots && rows.length === 0 ? (
        <div className="flex items-center justify-center p-8 text-gray-500 text-sm italic border border-dashed border-gray-300 rounded-lg animate-in fade-in">
          No snapshots available
        </div>
      ) : (
        <div className={styles.column}>
          <div className={styles.listContainer}>
            <ul className="space-y-2">
              {rows.map(({ name, snapshot }) => {
                const isCreating = !snapshot;
                const isReverting = reverting.includes(name);
                const isDeleting = deleting.includes(name);
                const asking = confirm?.name === name ? confirm.kind : null;
                return (
                  // Same key for the "Creating…" placeholder and the real entry, so the
                  // row stays in place when the task finishes instead of being replaced.
                  <li
                    key={name}
                    className={`${styles.listItem} ${isCreating ? 'animate-in fade-in slide-in-from-top-1' : ''} ${isDeleting ? 'opacity-60' : ''}`}
                  >
                    <div className="flex justify-between items-center gap-2">
                      <div className="flex flex-col text-left min-w-0">
                        <span className="font-medium text-gray-800 truncate">{name}</span>
                        {snapshot?.snaptime ? (
                          <span className="text-xs text-gray-400 mt-0.5">
                            {new Date(snapshot.snaptime * 1000).toLocaleString()}
                          </span>
                        ) : null}
                      </div>

                      {isCreating ? (
                        <Busy key="creating" label="Creating…" />
                      ) : isReverting ? (
                        <Busy key="reverting" label="Reverting…" />
                      ) : isDeleting ? (
                        <Busy key="removing" label="Removing…" />
                      ) : asking ? (
                        // Keyed so React doesn't reuse the Yes/No buttons as Revert/Remove
                        // (their colour would fade across from green/red).
                        <div key="confirm" className="flex items-center space-x-2 ml-auto animate-in fade-in">
                          <span className="text-xs text-red-600">
                            {asking === 'remove' ? 'Confirm removal?' : 'Confirm revert?'}
                          </span>
                          <button
                            onClick={() => confirmAction(name, asking)}
                            className={`${styles['button-small']} ${styles['button-small-green']}`}
                          >
                            Yes
                          </button>
                          <button
                            onClick={() => setConfirm(null)}
                            className={`${styles['button-small']} ${styles['button-small-red']}`}
                          >
                            No
                          </button>
                        </div>
                      ) : (
                        <div key="actions" className="flex space-x-2 items-center">
                          <button
                            onClick={(e) => {
                              e.stopPropagation();
                              setConfirm({ name, kind: 'revert' });
                            }}
                            disabled={snapshotTaskRunning}
                            className={`${styles['button-small']} ${snapshotTaskRunning ? styles['button-small-disabled'] : styles['button-small-purple']}`}
                          >
                            Revert
                          </button>
                          <button
                            onClick={(e) => {
                              e.stopPropagation();
                              setConfirm({ name, kind: 'remove' });
                            }}
                            disabled={snapshotTaskRunning}
                            className={`${styles['button-small']} ${snapshotTaskRunning ? styles['button-small-disabled'] : styles['button-small-red']}`}
                          >
                            Remove
                          </button>
                        </div>
                      )}
                    </div>
                    {snapshot?.description && (
                      <span className="text-xs text-gray-500 line-clamp-2 mt-2 border-t border-gray-100 pt-2">
                        {snapshot.description}
                      </span>
                    )}
                  </li>
                );
              })}
            </ul>
          </div>
        </div>
      )}
    </div>
  );
};

export default SnapshotsView;
