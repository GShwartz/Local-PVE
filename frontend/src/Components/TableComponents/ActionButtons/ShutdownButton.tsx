import { FiPower } from 'react-icons/fi';
import ActionButton from './ActionButton';

interface ShutdownButtonProps {
  disabled: boolean;
  onClick: (e: React.MouseEvent) => void;
}

const ShutdownButton = ({ disabled, onClick }: ShutdownButtonProps) => {
  return (
    <ActionButton
      onClick={(e) => {
        e.stopPropagation();
        onClick(e);
      }}
      disabled={disabled}
      variant="purple"
      title="Shut down"
    >
      <FiPower size={13} aria-hidden="true" /> <span className="lp-btn-label">Shutdown</span>
    </ActionButton>
  );
};

export default ShutdownButton;