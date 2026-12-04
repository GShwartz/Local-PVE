import { useState } from 'react';
import { FiPower } from 'react-icons/fi';
import ActionButton from './ActionButton';
import ConfirmActionDialog from './ConfirmActionDialog';

interface ShutdownButtonProps {
  disabled: boolean;
  /** Runs after the user confirms. */
  onClick: () => void;
  vmName: string;
}

const ShutdownButton = ({ disabled, onClick, vmName }: ShutdownButtonProps) => {
  const [confirming, setConfirming] = useState(false);

  return (
    <>
      <ActionButton
        onClick={(e) => {
          e.stopPropagation();
          setConfirming(true);
        }}
        disabled={disabled}
        variant="purple"
        title="Shut down"
      >
        <FiPower size={13} aria-hidden="true" /> <span className="lp-btn-label">Shutdown</span>
      </ActionButton>
      {confirming && (
        <ConfirmActionDialog
          title="Shut down this VM?"
          message={<>Asks the guest OS on <b>{vmName}</b> to shut down. Its services stay unavailable until the VM is started again.</>}
          confirmLabel="Shut down"
          icon={FiPower}
          tone="warning"
          onConfirm={() => { setConfirming(false); onClick(); }}
          onCancel={() => setConfirming(false)}
        />
      )}
    </>
  );
};

export default ShutdownButton;
