import { useEffect, useRef, type CSSProperties, type RefObject } from 'react';
import { Check, X } from 'lucide-react';
import { placeUnderAnchor, supportsPopover } from './PopupMenu';

interface ClonePopoverProps {
  cloneName: string;
  existingNames: string[];
  onChange: (name: string) => void;
  onConfirm: () => void;
  onCancel: () => void;
  /** The Clone trigger: the popover is anchored to it (CSS anchor name + element for the fallback). */
  anchorName: string;
  anchorRef: RefObject<HTMLElement>;
}

// Proxmox hostname rule: letters, numbers, hyphens, dots; 1–63 chars; no leading/trailing hyphen
const isValidCloneName = (n: string) => /^[a-zA-Z0-9]([a-zA-Z0-9.-]{0,61}[a-zA-Z0-9])?$/.test(n);

/*
 * Clone-name editor, shown after "VM Clone" is picked from the Clone menu.
 * A popover="auto" in the top layer, so the table's scroll container can't clip it; Esc or a
 * click outside cancels (light dismiss). Anchored below the Clone button like the menu
 * (index.css .lp-menu). Without the Popover API it falls back to an absolutely positioned box.
 */
const ClonePopover = ({
  cloneName, existingNames, onChange, onConfirm, onCancel, anchorName, anchorRef,
}: ClonePopoverProps) => {
  const ref = useRef<HTMLFormElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const onCancelRef = useRef(onCancel);
  onCancelRef.current = onCancel;

  const valid = isValidCloneName(cloneName);
  const isDuplicate = valid && existingNames.includes(cloneName);
  const canConfirm = valid && !isDuplicate;

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    if (!supportsPopover) { inputRef.current?.focus(); return; }

    // Light dismiss / Esc close the popover; treat that as Cancel. (Unmounting an open
    // popover hides it without a toggle event, so Confirm/Cancel don't land here.)
    const onToggle = (e: Event) => {
      if ((e as ToggleEvent).newState === 'closed') onCancelRef.current();
    };
    el.addEventListener('toggle', onToggle);
    if (!el.matches(':popover-open')) {
      el.showPopover();
      placeUnderAnchor(anchorRef.current, el);
      inputRef.current?.focus();
      inputRef.current?.select();
    }
    return () => el.removeEventListener('toggle', onToggle);
  }, [anchorRef]);

  const iconButton = 'inline-flex h-7 w-7 flex-shrink-0 items-center justify-center rounded-md transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-blue-500';

  return (
    <form
      ref={ref}
      {...(supportsPopover ? { popover: 'auto' } : {})}
      aria-label="Clone VM"
      className={`${supportsPopover ? 'lp-menu' : 'absolute right-0 top-full z-50 mt-1'}
                  flex min-w-[15rem] flex-col gap-1.5 rounded-lg border border-gray-300 bg-white p-2 text-left shadow-lg`}
      style={{ positionAnchor: anchorName } as CSSProperties}
      onClick={e => e.stopPropagation()}
      onSubmit={e => { e.preventDefault(); if (canConfirm) onConfirm(); }}
    >
      <label className="text-[11px] font-medium text-gray-500" htmlFor={`${anchorName}-name`}>New VM name</label>
      <div className="flex items-center gap-1.5">
        <input
          ref={inputRef}
          id={`${anchorName}-name`}
          type="text"
          value={cloneName}
          onChange={(e) => onChange(e.target.value)}
          className={`h-7 min-w-0 flex-1 rounded-md border bg-gray-50 px-2 text-xs text-gray-900 focus:outline-none focus:ring-2 focus:ring-blue-500/40 ${
            isDuplicate ? 'border-orange-400' : valid || !cloneName ? 'border-gray-300' : 'border-red-500'
          }`}
          placeholder="Clone name"
          spellCheck={false}
          autoComplete="off"
        />
        <button
          type="submit"
          disabled={!canConfirm}
          aria-label="Clone"
          title="Clone"
          className={`${iconButton} bg-purple-600 text-white hover:bg-purple-700 disabled:cursor-not-allowed disabled:bg-gray-100 disabled:text-gray-400`}
        >
          <Check size={15} aria-hidden="true" />
        </button>
        <button
          type="button"
          onClick={onCancel}
          aria-label="Cancel"
          title="Cancel"
          className={`${iconButton} border border-gray-300 bg-gray-100 text-gray-600 hover:bg-gray-200 hover:text-gray-900`}
        >
          <X size={15} aria-hidden="true" />
        </button>
      </div>
      {cloneName && !valid && (
        <p className="text-[11px] leading-tight text-red-600">Letters, numbers, hyphens and dots only.</p>
      )}
      {isDuplicate && (
        <p className="text-[11px] leading-tight text-orange-600">A VM with this name already exists.</p>
      )}
    </form>
  );
};

export default ClonePopover;
