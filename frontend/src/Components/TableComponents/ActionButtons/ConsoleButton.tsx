import React from 'react';
import { FiTerminal } from 'react-icons/fi';
import ActionButton from './ActionButton';

interface ConsoleButtonProps {
  onClick: (e: React.MouseEvent) => void;
  disabled: boolean;
}

const ConsoleButton = ({ onClick, disabled }: ConsoleButtonProps) => (
  <ActionButton
    onClick={onClick}
    disabled={disabled}
    variant="blue"
    title="Open console"
  >
    <FiTerminal size={13} aria-hidden="true" /> <span className="lp-btn-label">Console</span>
  </ActionButton>
);

export default ConsoleButton;