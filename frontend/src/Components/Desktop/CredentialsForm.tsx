import { useEffect, useRef, type FormEvent, type ReactNode } from 'react';
import { Monitor } from 'lucide-react';
import { Btn } from './PreflightCard';

/*
 * Windows credentials for one connection (docs/REMOTE_DESKTOP_DESIGN.md §16.6.6). Typed per session:
 * the page keeps them in React state only, never in storage, and clears the password as soon as the
 * connect attempt ends. CredSSP runs in the browser, so the backend never sees the password.
 *
 * Errors show only after the user has interacted (:user-invalid); a small listener keeps
 * aria-invalid and the error link in step with that state, and one polite region announces an error
 * that appears when the user leaves a field.
 */

interface CredentialsFormProps {
  name: string;
  username: string;
  domain: string;
  password: string;
  onUsername: (v: string) => void;
  onDomain: (v: string) => void;
  onPassword: (v: string) => void;
  /** Shown when this connect takes over another admin's viewer. */
  takeoverFrom: string | null;
  error: string | null;
  busy: boolean;
  onSubmit: () => void;
  notes?: ReactNode;
}

const ERRORS: Record<string, string> = {
  'desktop-user': 'Enter the Windows user name.',
  'desktop-password': 'Enter the password.',
};

const CredentialsForm = ({
  name, username, domain, password, onUsername, onDomain, onPassword, takeoverFrom,
  error, busy, onSubmit, notes,
}: CredentialsFormProps) => {
  const formRef = useRef<HTMLFormElement>(null);
  const announcerRef = useRef<HTMLDivElement>(null);
  const errorRef = useRef<HTMLParagraphElement>(null);

  useEffect(() => {
    const form = formRef.current;
    if (!form) return;
    let timer: number | undefined;
    const sync = (el: EventTarget | null, announce: boolean) => {
      if (!(el instanceof HTMLInputElement) || !ERRORS[el.id]) return;
      const invalid = el.matches(':user-invalid');
      const errId = `${el.id}-error`;
      el.setAttribute('aria-invalid', String(invalid));
      if (invalid) el.setAttribute('aria-describedby', errId);
      else el.removeAttribute('aria-describedby');
      if (invalid && announce && announcerRef.current) {
        const region = announcerRef.current;
        window.clearTimeout(timer);
        region.textContent = '';
        timer = window.setTimeout(() => { region.textContent = ERRORS[el.id]; }, 500);
      }
    };
    form.querySelectorAll('input').forEach((el) => sync(el, false));
    const onBlur = (e: Event) => sync(e.target, true);
    const onInput = (e: Event) => sync(e.target, false);
    const onInvalid = (e: Event) => { const t = e.target; queueMicrotask(() => sync(t, false)); };
    form.addEventListener('blur', onBlur, true);
    form.addEventListener('input', onInput);
    form.addEventListener('change', onInput);
    form.addEventListener('invalid', onInvalid, true);
    return () => {
      window.clearTimeout(timer);
      form.removeEventListener('blur', onBlur, true);
      form.removeEventListener('input', onInput);
      form.removeEventListener('change', onInput);
      form.removeEventListener('invalid', onInvalid, true);
    };
  }, []);

  // A connect error (wrong password…) is read out and the password field gets focus for a retry.
  useEffect(() => {
    if (error) document.getElementById('desktop-password')?.focus();
  }, [error]);

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (!busy) onSubmit();
  };

  return (
    <section className="lp-desktop-card lp-desktop-form-card" aria-labelledby="desktop-form-title">
      <div className="lp-desktop-card-head">
        <span className="lp-desktop-card-icon" aria-hidden="true"><Monitor size={18} /></span>
        <h2 id="desktop-form-title">Sign in to {name}</h2>
      </div>
      {notes}
      {takeoverFrom && (
        <p className="lp-desktop-warning">
          <span>Connecting takes over {takeoverFrom}'s viewer. This is recorded in the audit log.</span>
        </p>
      )}
      {error && <p ref={errorRef} role="alert" className="lp-desktop-error">{error}</p>}

      <form ref={formRef} autoComplete="off" onSubmit={submit} className="lp-desktop-form">
        <div className="lp-desktop-field">
          <label htmlFor="desktop-user">User name</label>
          <input id="desktop-user" name="desktop-user" type="text" required autoComplete="off" spellCheck={false}
            autoCapitalize="none" value={username} onChange={(e) => onUsername(e.target.value)} autoFocus />
          <p id="desktop-user-error" className="lp-desktop-field-error">{ERRORS['desktop-user']}</p>
        </div>
        <div className="lp-desktop-field">
          <label htmlFor="desktop-domain">Domain <span className="lp-desktop-muted">(optional)</span></label>
          <input id="desktop-domain" name="desktop-domain" type="text" autoComplete="off" spellCheck={false}
            autoCapitalize="none" value={domain} onChange={(e) => onDomain(e.target.value)} />
        </div>
        <div className="lp-desktop-field">
          <label htmlFor="desktop-password">Password</label>
          <input id="desktop-password" name="desktop-password" type="password" required autoComplete="new-password"
            value={password} onChange={(e) => onPassword(e.target.value)} />
          <p id="desktop-password-error" className="lp-desktop-field-error">{ERRORS['desktop-password']}</p>
          <p className="lp-desktop-hint">Microsoft accounts use their password, not the PIN.</p>
        </div>
        <div className="lp-desktop-card-actions">
          <Btn type="submit" tone="primary" busy={busy}>Connect</Btn>
        </div>
      </form>
      <div ref={announcerRef} aria-live="polite" className="sr-only" />
    </section>
  );
};

export default CredentialsForm;
