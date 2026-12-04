import { useState, useEffect } from 'react';
import { FiSquare } from 'react-icons/fi';
import ActionButton from './ActionButton';

interface StopButtonProps {
  disabled: boolean;
  onClick: (e: React.MouseEvent) => void;
  vmStatus?: string;
}

const StopButton = ({
  disabled,
  onClick,
  vmStatus
}: StopButtonProps) => {
  const [wasClicked, setWasClicked] = useState(false);

  const handleClick = (e: React.MouseEvent) => {
    e.stopPropagation();
    setWasClicked(true);
    onClick(e);
  };

  // Reset when VM actually stops
  useEffect(() => {
    if (wasClicked && vmStatus?.toLowerCase() === 'stopped') {
      setWasClicked(false);
    }
  }, [vmStatus, wasClicked]);

  const isDisabled = disabled || wasClicked;

  return (
    <ActionButton
      onClick={handleClick}
      disabled={isDisabled}
      variant="cyan"
      title="Force stop"
    >
      <FiSquare size={13} aria-hidden="true" /> <span className="lp-btn-label">Stop</span>
    </ActionButton>
  );
};

export default StopButton;