import { useState, useEffect } from 'react';
import { FiSquare } from 'react-icons/fi';
import ActionButton from './ActionButton';
import ConfirmActionDialog from './ConfirmActionDialog';

interface StopButtonProps {
  disabled: boolean;
  /** Runs after the user confirms. */
  onClick: () => void;
  vmStatus?: string;
  vmName: string;
}

const StopButton = ({
  disabled,
  onClick,
  vmStatus,
  vmName,
}: StopButtonProps) => {
  const [wasClicked, setWasClicked] = useState(false);
  const [confirming, setConfirming] = useState(false);

  const handleClick = (e: React.MouseEvent) => {
    e.stopPropagation();
    setConfirming(true);
  };

  // Reset when VM actually stops
  useEffect(() => {
    if (wasClicked && vmStatus?.toLowerCase() === 'stopped') {
      setWasClicked(false);
    }
  }, [vmStatus, wasClicked]);

  const isDisabled = disabled || wasClicked;

  return (
    <>
      <ActionButton
        onClick={handleClick}
        disabled={isDisabled}
        variant="cyan"
        title="Force stop"
      >
        <FiSquare size={13} aria-hidden="true" /> <span className="lp-btn-label">Stop</span>
      </ActionButton>
      {confirming && (
        <ConfirmActionDialog
          title="Force stop this VM?"
          message={<>Stops <b>{vmName}</b> at once, like pulling the power plug. Unsaved data in the guest is lost. To let the guest close cleanly, use Shutdown.</>}
          confirmLabel="Stop VM"
          icon={FiSquare}
          tone="danger"
          onConfirm={() => { setConfirming(false); setWasClicked(true); onClick(); }}
          onCancel={() => setConfirming(false)}
        />
      )}
    </>
  );
};

export default StopButton;
