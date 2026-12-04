import { Snapshot } from '../../../../types';
import { useState, useEffect, useRef } from 'react';
import styles from '../../../../CSS/ExpandedArea.module.css';

interface SnapshotModalProps {
  closeModal: () => void;
  snapshotName: string;
  setSnapshotName: (name: string) => void;
  /** The VM's snapshot list, as loaded by TableRow (this form doesn't fetch its own). */
  snapshots?: Snapshot[];
  snapshotsLoading: boolean;
  /** The create request is in flight. */
  isSubmitting: boolean;
  /** Another snapshot or disk task is running on this VM. */
  isBlocked: boolean;
  onCreate: (snapname: string) => void;
  isValidSnapshotName: (name: string) => boolean;
  addAlert: (message: string, type: string) => void;
}

const SnapshotModal = ({
  closeModal,
  snapshotName,
  setSnapshotName,
  snapshots,
  snapshotsLoading,
  isSubmitting,
  isBlocked,
  onCreate,
  isValidSnapshotName,
  addAlert,
}: SnapshotModalProps) => {
  const [isNameTaken, setIsNameTaken] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (isNameTaken) {
      const timer = setTimeout(() => setIsNameTaken(false), 1000); // matches animate-flicker
      return () => clearTimeout(timer);
    }
  }, [isNameTaken]);

  useEffect(() => {
    inputRef.current?.focus();
  }, []);

  const handleTakeSnapshot = () => {
    if (!snapshotName) {
      addAlert('Snapshot name is required.', 'error');
      return;
    }
    if (snapshotName === 'current') {
      addAlert('Snapshot name "current" is reserved.', 'error');
      return;
    }
    if (!isValidSnapshotName(snapshotName)) {
      addAlert('Invalid snapshot name. Use letters, numbers, underscores, hyphens, dots, or plus signs (max 40 characters, no spaces).', 'error');
      return;
    }
    if (snapshots?.some((snap) => snap.name === snapshotName)) {
      addAlert(`Snapshot name '${snapshotName}' already exists. Choose a different name.`, 'error');
      setIsNameTaken(true);
      return;
    }
    onCreate(snapshotName);
  };

  const cannotCreate =
    !snapshotName || !isValidSnapshotName(snapshotName) || isSubmitting || isBlocked || snapshotsLoading;

  return (
    <div className="mt-4 border-t border-gray-200 pt-4 max-h-96 overflow-x-hidden overflow-y-auto animate-in fade-in slide-in-from-top-2">
      <form
        className="space-y-4"
        onSubmit={(e) => {
          e.preventDefault();
          if (!cannotCreate) handleTakeSnapshot();
        }}
      >
        <div className="space-y-2">
          <label htmlFor="lp-snapshot-name" className="flex items-center gap-2 text-sm font-semibold text-gray-700">
            Snapshot Name
          </label>
          <div className="relative group">
            <input
              id="lp-snapshot-name"
              ref={inputRef}
              type="text"
              value={snapshotName}
              disabled={isSubmitting}
              onChange={(e) => setSnapshotName(e.target.value.trim())}
              placeholder="Enter letters, numbers, _, -, ., + (no spaces)"
              className={`w-full px-3 py-2.5 bg-white border rounded-lg text-gray-900 placeholder-gray-400 focus:outline-none focus:ring-2 focus:ring-blue-500/20 transition-all duration-200 group-hover:border-gray-300 ${
                isNameTaken ? 'border-red-500 animate-flicker' : 'border-gray-200'
              }`}
            />
            <div className="absolute inset-0 rounded-lg bg-gradient-to-r from-blue-500/5 to-purple-500/5 opacity-0 group-hover:opacity-100 transition-opacity duration-200 pointer-events-none"></div>
          </div>
          {snapshotsLoading && <p className="text-xs text-gray-500">Loading existing snapshots...</p>}
        </div>

        <div className="flex gap-2 justify-start pb-4 border-b border-gray-200">
          <button
            type="submit"
            disabled={cannotCreate}
            className={`${styles['button-small']} ${cannotCreate ? styles['button-small-disabled'] : styles['button-small-purple']}`}
          >
            {isSubmitting ? (
              <span className="flex items-center gap-1">
                <svg className="animate-spin h-3 w-3" fill="none" viewBox="0 0 24 24" aria-hidden="true">
                  <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="4" />
                  <path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z" />
                </svg>
                Creating…
              </span>
            ) : 'Create'}
          </button>
          <button
            type="button"
            onClick={closeModal}
            disabled={isSubmitting}
            className={`${styles['button-small']} ${isSubmitting ? styles['button-small-disabled'] : styles['button-small-red']}`}
          >
            Cancel
          </button>
        </div>
      </form>
    </div>
  );
};

export default SnapshotModal;
