import { MoreVertical, Trash2 } from 'lucide-react';
import PopupMenu from './PopupMenu';
import RemoveConfirmModal from './RemoveConfirmModal';

/** "⋮" overflow menu at the end of a VM's action row. Holds Remove (moved out of the row). */

interface MoreActionsMenuProps {
  vmName: string;
  canRemove: boolean;
  /** Why Remove is unavailable, shown under the item when it is disabled. */
  removeHint?: string;
  onRemoveConfirm: () => void;
  showRemoveConfirm: boolean;
  setShowRemoveConfirm: (open: boolean) => void;
}

const MoreActionsMenu = ({
  vmName, canRemove, removeHint, onRemoveConfirm, showRemoveConfirm, setShowRemoveConfirm,
}: MoreActionsMenuProps) => (
  <PopupMenu
    // `width: auto` overrides the button group's `width: 100%`, which would otherwise
    // become this fixed-size slot's flex basis.
    wrapperStyle={{ flex: '0 0 auto', width: 'auto' }}
    triggerLabel={`More actions for ${vmName}`}
    triggerTitle="More actions"
    triggerStyle={{ height: '30px', width: '30px' }}
    triggerClassName="inline-flex items-center justify-center rounded-md border border-gray-300 bg-gray-100 text-gray-700
                      shadow-sm transition-colors hover:bg-gray-200 hover:text-gray-900
                      aria-expanded:bg-gray-200 aria-expanded:text-gray-900 aria-expanded:border-gray-400
                      focus:outline-none focus-visible:ring-2 focus-visible:ring-blue-500"
    items={[{
      key: 'remove',
      label: 'Remove VM',
      icon: Trash2,
      tone: 'danger',
      disabled: !canRemove,
      hint: removeHint,
      onSelect: () => setShowRemoveConfirm(true),
    }]}
    after={showRemoveConfirm && (
      <RemoveConfirmModal
        vmName={vmName}
        onConfirm={() => { setShowRemoveConfirm(false); onRemoveConfirm(); }}
        onCancel={() => setShowRemoveConfirm(false)}
      />
    )}
  >
    <MoreVertical size={16} aria-hidden="true" />
  </PopupMenu>
);

export default MoreActionsMenu;
