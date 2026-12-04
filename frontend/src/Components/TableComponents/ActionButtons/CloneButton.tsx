import { useId, useRef } from 'react';
import { FiCopy } from 'react-icons/fi';
import { ChevronDown, Monitor, HardDrive } from 'lucide-react';
import PopupMenu from './PopupMenu';
import ClonePopover from './ClonePopover';
import DiskClonePopover from './DiskClonePopover';

interface CloneButtonProps {
  disabled: boolean;
  showCloningLabel: boolean;
  // VM clone
  isVMCloning: boolean;
  cloneName: string;
  existingNames: string[];
  onVMCloneToggle: () => void;
  onChange: (name: string) => void;
  onVMCloneConfirm: () => void;
  onVMCloneCancel: () => void;
  // Disk clone
  isDiskCloning: boolean;
  isDiskCloneLoading?: boolean;
  vmDisks: string[];
  onDiskCloneToggle: () => void;
  onDiskCloneConfirm: (diskKey: string, targetStorage: string, savePath: string) => void;
  onDiskCloneCancel: () => void;
  vmName: string;
}

const CloneButton = ({
  disabled,
  showCloningLabel,
  isVMCloning,
  cloneName,
  existingNames,
  onVMCloneToggle,
  onChange,
  onVMCloneConfirm,
  onVMCloneCancel,
  isDiskCloning,
  isDiskCloneLoading,
  vmDisks,
  onDiskCloneToggle,
  onDiskCloneConfirm,
  onDiskCloneCancel,
  vmName,
}: CloneButtonProps) => {
  // Shared by the menu and the clone-name popover, which both anchor to the Clone button.
  const triggerRef = useRef<HTMLButtonElement>(null);
  const anchorName = `--clone-${useId().replace(/[^a-zA-Z0-9_-]/g, '')}`;

  return (
    <PopupMenu
      triggerRef={triggerRef}
      anchorName={anchorName}
      // flexBasis: the other row buttons are <button>s whose px-3 padding (1.5rem) sets their flex
      // base size; this <div> slot has none, so without it Clone ends up ~24px narrower than the rest.
      wrapperClassName="relative flex w-full"
      wrapperStyle={{ flexBasis: '1.5rem' }}
      triggerDisabled={disabled}
      triggerTitle="Clone this VM or one of its disks"
      triggerStyle={{ height: '30px' }}
      // Same height, radius, shadow, type and disabled look as ActionButton (the other row buttons).
      triggerClassName={`lp-action flex w-full min-w-0 items-center justify-center gap-1 rounded-md px-2 text-xs font-semibold
                         whitespace-nowrap transition-colors duration-150 focus:outline-none
                         focus-visible:ring-2 focus-visible:ring-blue-500 focus-visible:ring-offset-1
                         ${disabled
                           ? 'bg-gray-100 text-gray-400 cursor-not-allowed'
                           : 'bg-purple-600 text-white shadow-sm hover:bg-purple-700 aria-expanded:bg-purple-700'}`}
      items={[
        { key: 'vm', label: 'VM Clone', icon: Monitor, iconClassName: 'text-purple-500', onSelect: onVMCloneToggle },
        { key: 'disk', label: 'Disk Only Clone', icon: HardDrive, iconClassName: 'text-blue-500', onSelect: onDiskCloneToggle },
      ]}
      after={<>
        {isVMCloning && (
          <ClonePopover
            cloneName={cloneName}
            existingNames={existingNames}
            onChange={onChange}
            onConfirm={onVMCloneConfirm}
            onCancel={onVMCloneCancel}
            anchorName={anchorName}
            anchorRef={triggerRef}
          />
        )}
        {/* Portaled, centered dialog. */}
        {isDiskCloning && (
          <DiskClonePopover
            vmName={vmName}
            vmDisks={vmDisks}
            onConfirm={onDiskCloneConfirm}
            onCancel={onDiskCloneCancel}
            isLoading={isDiskCloneLoading}
          />
        )}
      </>}
    >
      {open => (<>
        <FiCopy size={12} aria-hidden="true" />
        <span className="lp-btn-label">{showCloningLabel ? 'Cloning…' : 'Clone'}</span>
        <ChevronDown size={12} aria-hidden="true" className={`-mr-0.5 opacity-80 transition-transform ${open ? 'rotate-180' : ''}`} />
      </>)}
    </PopupMenu>
  );
};

export default CloneButton;
