import { FiRotateCw } from 'react-icons/fi';
import ActionButton from './ActionButton';

interface RebootButtonProps {
  disabled: boolean;
  onClick: (e: React.MouseEvent) => void;
}

const RebootButton = ({ disabled, onClick }: RebootButtonProps) => {
  return (
    <ActionButton
      onClick={(e) => {
        e.stopPropagation();
        onClick(e);
      }}
      disabled={disabled}
      variant="yellow"
      title="Reboot"
    >
      <FiRotateCw size={13} aria-hidden="true" /> <span className="lp-btn-label">Reboot</span>
    </ActionButton>
  );
};

export default RebootButton;