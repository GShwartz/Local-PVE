import { useEffect, useId, useRef, useState, type ReactNode } from 'react';
import { Loader2 } from 'lucide-react';
import { Btn, Field, FormDialog, Note, inputCls } from '../../ui';

/*
 * Dialog pieces for the Disks page: field validity (custom message → :user-invalid, aria-invalid kept in step),
 * the type-the-name confirmation for destructive writes, and a read-only info dialog (S.M.A.R.T., pool detail).
 */

type Ctl = HTMLInputElement | HTMLSelectElement;

/**
 * Keep a control's custom validity equal to `message` ('' = valid), so the form's native validation blocks the
 * submit; the error shows after the user leaves the field or tries to submit (:user-invalid). aria-invalid and
 * aria-describedby (the error's id) follow :user-invalid, not the raw validity, so nothing is announced early.
 */
export const useValidity = <T extends Ctl>(message: string, errorId: string) => {
  const ref = useRef<T>(null);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    el.setCustomValidity(message);
    sync(el, errorId);
  }, [message, errorId]);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    if (!el.hasAttribute('aria-invalid')) el.setAttribute('aria-invalid', 'false');
    const on = () => sync(el, errorId);
    const evs = ['blur', 'input', 'change', 'invalid'];
    evs.forEach((e) => el.addEventListener(e, on));
    return () => evs.forEach((e) => el.removeEventListener(e, on));
  }, [errorId]);
  return ref;
};

const sync = (el: Ctl, errorId: string) => {
  const bad = el.matches(':user-invalid');
  el.setAttribute('aria-invalid', bad ? 'true' : 'false');
  const ids = (el.getAttribute('aria-describedby') || '').split(/\s+/).filter((i) => i && i !== errorId);
  if (bad) ids.push(errorId);
  if (ids.length) el.setAttribute('aria-describedby', ids.join(' '));
  else el.removeAttribute('aria-describedby');
};

/** The error under a field: shown by CSS while the field before it is :user-invalid. */
export const ErrorText = ({ id, children }: { id: string; children: ReactNode }) => (
  <span id={id} className="lp-pdk-err"><span role="img" aria-label="Error">⚠</span> {children}</span>
);

/** Shown while a write's Proxmox task runs. */
export const TaskWait = ({ busy, what }: { busy?: boolean; what: string }) => (
  <p role="status" className="lp-pdk-wait">
    {busy ? <><Loader2 size={14} className="animate-spin" aria-hidden="true" /> {what}: waiting for the Proxmox task…</> : null}
  </p>
);

/**
 * Destructive confirmation: the user types `expected` (a device path or a name) before the red button works.
 * `children` adds options (cleanup checkboxes) above the field.
 */
export const TypeConfirmDialog = ({
  title, message, expected, what, confirmLabel, busy, onConfirm, onClose, children,
}: {
  title: string;
  message: ReactNode;
  expected: string;
  /** "device path" or "name", for the label. */
  what: string;
  confirmLabel: string;
  busy?: boolean;
  onConfirm: () => void | Promise<void>;
  onClose: () => void;
  children?: ReactNode;
}) => {
  const [typed, setTyped] = useState('');
  const id = useId();
  const errId = `${id}-err`;
  const ref = useValidity<HTMLInputElement>(typed.trim() === expected ? '' : `Type ${expected} exactly.`, errId);
  // FormDialog opens the modal in its own effect, after this one: focus the field once it is open.
  useEffect(() => {
    const t = requestAnimationFrame(() => ref.current?.focus());
    return () => cancelAnimationFrame(t);
  }, [ref]);
  return (
    <FormDialog title={title} danger submitLabel={confirmLabel} busy={busy} onSubmit={onConfirm} onClose={onClose}>
      <Note tone="warn"><div>{message}</div></Note>
      {children}
      <Field label={`Type the ${what} to confirm`} hint={<>Type <code className="lp-pdk-code">{expected}</code></>}>
        <input
          ref={ref}
          className={`${inputCls} font-mono`}
          value={typed}
          onChange={(e) => setTyped(e.target.value)}
          required
          autoComplete="off"
          spellCheck={false}
          autoCapitalize="off"
          data-confirm-for={expected}
        />
        <ErrorText id={errId}>Type {expected} exactly.</ErrorText>
      </Field>
      <TaskWait busy={busy} what={confirmLabel} />
    </FormDialog>
  );
};

const hasClosedBy = typeof HTMLDialogElement !== 'undefined' && 'closedBy' in HTMLDialogElement.prototype;

/** Read-only modal with a Close button (Esc and a click outside close it too). Mount it only while open. */
export const InfoDialog = ({ title, children, onClose, wide }: { title: string; children: ReactNode; onClose: () => void; wide?: boolean }) => {
  const ref = useRef<HTMLDialogElement>(null);
  const id = useId();
  const closeRef = useRef(onClose);
  closeRef.current = onClose;
  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    const onCloseEv = () => closeRef.current();
    d.addEventListener('close', onCloseEv);
    if (!d.open) d.showModal();
    let pressedOutside = false;
    const outside = (e: PointerEvent) => {
      const r = d.getBoundingClientRect();
      return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
    };
    const down = (e: PointerEvent) => { pressedOutside = outside(e); };
    const up = (e: PointerEvent) => { if (pressedOutside && outside(e)) d.close(); };
    if (!hasClosedBy) {
      d.addEventListener('pointerdown', down);
      d.addEventListener('pointerup', up);
    }
    return () => {
      d.removeEventListener('close', onCloseEv);
      d.removeEventListener('pointerdown', down);
      d.removeEventListener('pointerup', up);
    };
  }, []);
  return (
    <dialog
      ref={ref}
      {...({ closedby: 'any' } as Record<string, string>)}
      aria-labelledby={`${id}-t`}
      className={`lp-pa-dialog ${wide ? 'lp-pa-dialog-wide' : ''}`}
      onClick={(e) => e.stopPropagation()}
    >
      <form method="dialog" className="flex flex-col min-h-0">
        <h1 id={`${id}-t`} className="lp-pa-dialog-title">{title}</h1>
        <div className="lp-pa-dialog-body">{children}</div>
        <div className="lp-pa-dialog-foot">
          <Btn type="submit">Close</Btn>
        </div>
      </form>
    </dialog>
  );
};

/** A create dialog when the node has no unused disk: say so and how to get one. */
export const NoFreeDisks = ({ title, onClose }: { title: string; onClose: () => void }) => (
  <InfoDialog title={title} onClose={onClose}>
    <Note tone="warn">
      <div>
        <p className="font-semibold">No unused disks on this node.</p>
        <p>
          Every disk is in use, holds partitions or is mounted. Add a disk to the node, or wipe one you no longer
          need on the <strong>Disks</strong> tab (that erases it), then try again.
        </p>
      </div>
    </Note>
  </InfoDialog>
);
