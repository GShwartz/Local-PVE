import { useEffect, useId, useRef, useState, type ReactNode } from 'react';
import { Pencil, Trash2 } from 'lucide-react';
import CopyButton from './CopyButton';

/*
 * Rename and remove dialogs for agents. Native modal <dialog>s like ConfirmActionDialog: top
 * layer, inert page, Esc, focus returns to the opener. Mount them only while open. Clicks are
 * stopped so they never reach a table row's handlers.
 */

const hasClosedBy = typeof HTMLDialogElement !== 'undefined' && 'closedBy' in HTMLDialogElement.prototype;

const useModal = (onClose: () => void) => {
  const ref = useRef<HTMLDialogElement>(null);
  const close = useRef(onClose);
  close.current = onClose;
  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    const onCloseEvt = () => close.current();
    dialog.addEventListener('close', onCloseEvt);
    if (!dialog.open) dialog.showModal();
    // Light dismiss where `closedby` is missing (Safari): press and release outside the box.
    let pressedOutside = false;
    const outside = (e: PointerEvent) => {
      const r = dialog.getBoundingClientRect();
      return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
    };
    const down = (e: PointerEvent) => { pressedOutside = outside(e); };
    const up = (e: PointerEvent) => { if (pressedOutside && outside(e)) dialog.close(); };
    if (!hasClosedBy) {
      dialog.addEventListener('pointerdown', down);
      dialog.addEventListener('pointerup', up);
    }
    return () => {
      dialog.removeEventListener('close', onCloseEvt);
      dialog.removeEventListener('pointerdown', down);
      dialog.removeEventListener('pointerup', up);
    };
  }, []);
  return ref;
};

const Shell = ({
  dialogRef, titleId, descId, icon, tone, title, children,
}: {
  dialogRef: React.RefObject<HTMLDialogElement>;
  titleId: string;
  descId: string;
  icon: ReactNode;
  tone: 'blue' | 'red';
  title: string;
  children: ReactNode;
}) => (
  <dialog
    ref={dialogRef}
    {...({ closedby: 'any' } as Record<string, string>)}
    aria-labelledby={titleId}
    aria-describedby={descId}
    onClick={(e) => e.stopPropagation()}
    className="lp-confirm text-left w-[calc(100%-2rem)] max-w-sm p-6 rounded-xl border border-gray-300 bg-white text-gray-800
               shadow-2xl animate-in fade-in zoom-in-95"
  >
    <div className="flex items-center gap-3 mb-3">
      <div className={`w-9 h-9 rounded-full flex items-center justify-center shrink-0 ${tone === 'red' ? 'bg-red-100 text-red-600' : 'bg-blue-100 text-blue-600'}`}>
        {icon}
      </div>
      <h1 id={titleId} className="text-sm font-semibold text-gray-900">{title}</h1>
    </div>
    {children}
  </dialog>
);

export const RenameAgentDialog = ({
  current, onSave, onCancel,
}: { current: string; onSave: (name: string) => void; onCancel: () => void }) => {
  const id = useId();
  const [value, setValue] = useState(current);
  const saved = useRef<string | null>(null);
  const ref = useModal(() => { if (saved.current !== null) onSave(saved.current); else onCancel(); });
  const trimmed = value.trim();
  const valid = trimmed.length > 0 && trimmed.length <= 128;

  return (
    <Shell dialogRef={ref} titleId={`${id}-t`} descId={`${id}-d`} tone="blue" title="Rename agent"
      icon={<Pencil size={16} aria-hidden="true" />}>
      <form
        method="dialog"
        onSubmit={(e) => {
          if (!valid || trimmed === current) { e.preventDefault(); if (trimmed === current) ref.current?.close(); return; }
          saved.current = trimmed;
        }}
      >
        <p id={`${id}-d`} className="text-sm text-gray-600 mb-3">The name shown in Local-PVE. The machine's hostname doesn't change.</p>
        <label htmlFor={`${id}-name`} className="block text-xs font-semibold text-gray-600 mb-1">Name</label>
        <input
          id={`${id}-name`}
          autoFocus
          required
          maxLength={128}
          value={value}
          onChange={(e) => setValue(e.target.value)}
          onFocus={(e) => e.currentTarget.select()}
          className="w-full px-3 py-2 text-sm border border-gray-300 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-500/30 focus:border-blue-500"
        />
        <div className="flex gap-2 mt-5">
          <button type="button" onClick={() => ref.current?.close()}
            className="flex-1 px-4 py-2 border border-gray-300 rounded-lg text-sm font-medium text-gray-700 hover:bg-gray-100 transition-colors">
            Cancel
          </button>
          <button type="submit" disabled={!valid}
            className="flex-1 px-4 py-2 rounded-lg text-sm font-semibold text-white bg-blue-600 hover:bg-blue-700 disabled:opacity-40 disabled:cursor-not-allowed transition-colors">
            Save
          </button>
        </div>
      </form>
    </Shell>
  );
};

/** Type-the-name confirmation, like RemoveConfirmModal for VMs. */
export const RemoveAgentDialog = ({
  name, onConfirm, onCancel,
}: { name: string; onConfirm: () => void; onCancel: () => void }) => {
  const id = useId();
  const [value, setValue] = useState('');
  const confirmed = useRef(false);
  const ref = useModal(() => { if (confirmed.current) onConfirm(); else onCancel(); });
  const matches = value === name;
  const nameId = `${id}-name`;

  return (
    <Shell dialogRef={ref} titleId={`${id}-t`} descId={`${id}-d`} tone="red" title="Remove agent"
      icon={<Trash2 size={16} aria-hidden="true" />}>
      <form
        method="dialog"
        onSubmit={(e) => { if (!matches) { e.preventDefault(); return; } confirmed.current = true; }}
      >
        <div id={`${id}-d`} className="text-sm text-gray-600 space-y-2 mb-3">
          <p>The agent is disconnected and its record is deleted. The program stays installed on the machine but can't connect again; enroll it with a new token to bring it back.</p>
          <p className="text-gray-700">
            Type{' '}
            <span className="inline-flex items-center gap-0.5 align-middle">
              <code id={nameId} className="font-mono font-semibold text-red-600 bg-red-50 px-1 rounded">{name}</code>
              <CopyButton targetId={nameId} label={`Copy the name ${name}`} />
            </span>{' '}
            to confirm.
          </p>
        </div>
        <label htmlFor={`${id}-input`} className="sr-only">Agent name</label>
        <input
          id={`${id}-input`}
          autoFocus
          autoComplete="off"
          value={value}
          placeholder={name}
          onChange={(e) => setValue(e.target.value)}
          className={`w-full px-3 py-2 text-sm border rounded-lg focus:outline-none focus:ring-2
            ${matches ? 'border-red-400 focus:ring-red-400/30 focus:border-red-500' : 'border-gray-300 focus:ring-blue-500/20 focus:border-blue-400'}`}
        />
        <div className="flex gap-2 mt-4">
          <button type="button" onClick={() => ref.current?.close()}
            className="flex-1 px-4 py-2 border border-gray-300 rounded-lg text-sm font-medium text-gray-700 hover:bg-gray-100 transition-colors">
            Cancel
          </button>
          <button type="submit" disabled={!matches}
            className="flex-1 px-4 py-2 bg-red-600 hover:bg-red-700 disabled:opacity-40 disabled:cursor-not-allowed text-white rounded-lg text-sm font-semibold transition-colors">
            Remove agent
          </button>
        </div>
      </form>
    </Shell>
  );
};
