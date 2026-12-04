import { useEffect, useId, useRef } from 'react';
import type { IconType } from 'react-icons';

/*
 * "Are you sure?" dialog for power actions (Stop, Shutdown, Suspend; Reset on the console page).
 * A native modal <dialog>: the browser gives it the top layer (so the table's transformed
 * ancestors can't clip it), an inert page behind it, focus containment, Esc, and focus back on
 * the button that opened it. Cancel has autofocus, so Enter or a double click doesn't confirm.
 *
 * Mount it only while open. Clicks are stopped here because React bubbles them to the
 * actions <td>, whose onClick toggles the row.
 */

interface ConfirmActionDialogProps {
  title: string;
  message: React.ReactNode;
  confirmLabel: string;
  icon: IconType;
  tone?: 'danger' | 'warning';
  onConfirm: () => void;
  onCancel: () => void;
}

const TONE = {
  danger: { badge: 'bg-red-100 text-red-600', button: 'bg-red-600 hover:bg-red-700' },
  warning: { badge: 'bg-amber-100 text-amber-600', button: 'bg-amber-600 hover:bg-amber-700' },
};

const hasClosedBy = typeof HTMLDialogElement !== 'undefined' && 'closedBy' in HTMLDialogElement.prototype;

const ConfirmActionDialog = ({
  title, message, confirmLabel, icon: Icon, tone = 'danger', onConfirm, onCancel,
}: ConfirmActionDialogProps) => {
  const ref = useRef<HTMLDialogElement>(null);
  const id = useId();
  // Latest callbacks, so the close listener (added once) never calls stale ones.
  const handlers = useRef({ onConfirm, onCancel });
  handlers.current = { onConfirm, onCancel };

  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    const onClose = () => {
      const choice = dialog.returnValue;
      dialog.returnValue = ''; // Esc / light dismiss set no value; don't let a stale one leak
      if (choice === 'confirm') handlers.current.onConfirm();
      else handlers.current.onCancel();
    };
    dialog.addEventListener('close', onClose);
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
      dialog.removeEventListener('close', onClose);
      dialog.removeEventListener('pointerdown', down);
      dialog.removeEventListener('pointerup', up);
      // No close() here: unmounting removes it from the top layer anyway, and a close() would
      // queue a `close` event that StrictMode's remount would take as Cancel.
    };
  }, []);

  const t = TONE[tone];
  return (
    <dialog
      ref={ref}
      {...({ closedby: 'any' } as Record<string, string>)}
      aria-labelledby={`${id}-title`}
      aria-describedby={`${id}-desc`}
      onClick={(e) => e.stopPropagation()}
      // text-left: it sits in the actions <td>, which centres its text
      className="lp-confirm text-left w-[calc(100%-2rem)] max-w-sm p-6 rounded-xl border border-gray-300 bg-white text-gray-800
                 shadow-2xl animate-in fade-in zoom-in-95"
    >
      <div className="flex items-center gap-3 mb-3">
        <div className={`w-9 h-9 rounded-full flex items-center justify-center shrink-0 ${t.badge}`}>
          <Icon className="w-4 h-4" aria-hidden="true" />
        </div>
        <h1 id={`${id}-title`} className="text-sm font-semibold text-gray-900">{title}</h1>
      </div>
      <p id={`${id}-desc`} className="text-sm text-gray-600">{message}</p>
      <form method="dialog" className="flex gap-2 mt-5">
        <button
          value="cancel"
          autoFocus
          className="flex-1 px-4 py-2 border border-gray-300 rounded-lg text-sm font-medium text-gray-700 hover:bg-gray-100 transition-colors"
        >
          Cancel
        </button>
        <button
          value="confirm"
          className={`flex-1 px-4 py-2 rounded-lg text-sm font-semibold text-white transition-colors ${t.button}`}
        >
          {confirmLabel}
        </button>
      </form>
    </dialog>
  );
};

export default ConfirmActionDialog;
