import { useEffect, useRef, type InputHTMLAttributes } from 'react';

/*
 * Form fields for Create LXC. The message from lxcProblems() becomes the field's custom validity, so the browser's
 * own checks run on submit and the error text shows only after the user leaves the field or tries to create
 * (:user-invalid; aria-invalid and aria-describedby follow through useUserInvalidAria on the dialog).
 */

type Field = HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement;

/** Keep a field's custom validity equal to `message`. */
export const useValidity = <T extends Field>(message?: string) => {
  const ref = useRef<T>(null);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    el.setCustomValidity(message ?? '');
    // Fixed by another field (aria-invalid only syncs on the field's own events): tell it. React ignores the event,
    // because the value didn't change.
    if (el.getAttribute('aria-invalid') === 'true' && !el.matches(':user-invalid')) {
      el.dispatchEvent(new Event('input', { bubbles: true }));
    }
  }, [message]);
  return ref;
};

export const ErrorText = ({ id, message }: { id: string; message?: string }) => (
  <span id={id} className="lp-lxc-err"><span role="img" aria-label="Error">⚠</span> {message ?? ''}</span>
);

interface InputProps extends Omit<InputHTMLAttributes<HTMLInputElement>, 'onChange' | 'value' | 'id'> {
  id: string;
  label: string;
  hint?: string;
  optional?: boolean;
  error?: string;
  value: string;
  onChange: (value: string) => void;
  wide?: boolean;
}

/** Label, hint (above the field, so autofill popups don't cover it), input and its error. */
export const ValidatedInput = ({ id, label, hint, optional, error, value, onChange, wide, className, ...rest }: InputProps) => {
  const ref = useValidity<HTMLInputElement>(error);
  return (
    <div className={`lp-lxc-field${wide ? ' lp-lxc-wide' : ''}`}>
      <label className="lp-lxc-label" htmlFor={id}>
        {label}{optional && <span className="lp-lxc-opt"> (optional)</span>}
      </label>
      {hint && <span id={`${id}-hint`} className="lp-lxc-hint">{hint}</span>}
      <input
        ref={ref}
        id={id}
        className={`lp-lxc-input ${className ?? ''}`}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        aria-describedby={hint ? `${id}-hint` : undefined}
        data-error={`${id}-err`}
        spellCheck={false}
        autoCapitalize="off"
        autoComplete="off"
        {...rest}
      />
      <ErrorText id={`${id}-err`} message={error} />
    </div>
  );
};

interface SwitchProps {
  id: string;
  label: string;
  hint: string;
  checked: boolean;
  onChange: (on: boolean) => void;
  disabled?: boolean;
  error?: string;
}

/** A checkbox styled as a switch (native: keyboard, forms and forced colours keep working). */
export const Switch = ({ id, label, hint, checked, onChange, disabled, error }: SwitchProps) => {
  const ref = useValidity<HTMLInputElement>(error);
  return (
    <div className="lp-lxc-switch-row lp-lxc-field">
      <span className="min-w-0">
        <label htmlFor={id} className="lp-lxc-switch-label">{label}</label>
        <span id={`${id}-hint`} className="lp-lxc-hint">{hint}</span>
      </span>
      <input ref={ref} id={id} type="checkbox" role="switch" className="lp-lxc-switch" checked={checked} disabled={disabled}
        aria-describedby={`${id}-hint`} data-error={`${id}-err`} onChange={(e) => onChange(e.target.checked)} />
      <ErrorText id={`${id}-err`} message={error} />
    </div>
  );
};
