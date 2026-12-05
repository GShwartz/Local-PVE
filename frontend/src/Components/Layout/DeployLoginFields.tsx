import { useEffect, useId, useRef, useState, type RefObject } from 'react';
import { Eye, EyeOff } from 'lucide-react';
import '../../CSS/ci-vars.css';
import { useUserInvalidAria } from '../Settings/AgentsSettings';
import { LINUX_USER, SSH_KEY } from './CreateVMModal/UnattendedCard';

/*
 * Deploy App → Login: the Cloud-Init user, password and SSH key Proxmox sets on the VM (ciuser, cipassword,
 * sshkeys), so the deployed VM can be signed in to. Same rules as Create VM and the backend
 * (vm_create_payload._safe_ci_user). A password or a key is required: a cloud image has no other way in.
 * Errors show only after the user leaves a field or tries to deploy (:user-invalid, via setCustomValidity);
 * the caller runs formRef.current.requestSubmit() when loginProblems() isn't empty.
 */

export interface DeployLogin {
  user: string;
  password: string;
  sshKey: string;
}

export const EMPTY_LOGIN: DeployLogin = { user: '', password: '', sshKey: '' };

/** The image's own user for a Deploy App base OS label (what an empty Login user means). */
export const imageUserFor = (os: string): string =>
  /ubuntu/i.test(os) ? 'ubuntu' : /debian/i.test(os) ? 'debian' : /rocky/i.test(os) ? 'rocky' : '';

export const loginProblems = (l: DeployLogin): Partial<Record<keyof DeployLogin, string>> => {
  const p: Partial<Record<keyof DeployLogin, string>> = {};
  if (l.user && !LINUX_USER.test(l.user)) {
    p.user = 'Use lower-case letters, digits, - or _, starting with a letter or _ (at most 32).';
  }
  const keys = l.sshKey.split('\n').map((k) => k.trim()).filter(Boolean);
  if (keys.some((k) => !SSH_KEY.test(k))) p.sshKey = 'One OpenSSH public key per line (ssh-ed25519 AAAA… you@host).';
  if (l.password && l.password.length < 8) p.password = 'At least 8 characters.';
  else if (!l.password && keys.length === 0) p.password = 'Set a password or an SSH key, or nobody can sign in to the VM.';
  return p;
};

interface Props {
  value: DeployLogin;
  onChange: (patch: Partial<DeployLogin>) => void;
  /** Shown as the user field's placeholder: the image's own user. */
  imageUser: string;
  formRef: RefObject<HTMLFormElement>;
}

const DeployLoginFields = ({ value, onChange, imageUser, formRef }: Props) => {
  const id = useId();
  const announcerRef = useRef<HTMLDivElement>(null);
  useUserInvalidAria(formRef, announcerRef);
  const [shown, setShown] = useState(false);

  const problems = loginProblems(value);
  const userRef = useRef<HTMLInputElement>(null);
  const passRef = useRef<HTMLInputElement>(null);
  const keyRef = useRef<HTMLTextAreaElement>(null);
  useEffect(() => { userRef.current?.setCustomValidity(problems.user ?? ''); }, [problems.user]);
  useEffect(() => {
    const el = passRef.current;
    if (!el) return;
    el.setCustomValidity(problems.password ?? '');
    // The password's rule also depends on the SSH key field. useUserInvalidAria syncs aria-invalid on the field's
    // own events only, so when typing a key fixes the password, tell it (React ignores this: the value is unchanged).
    if (el.getAttribute('aria-invalid') === 'true' && !el.matches(':user-invalid')) {
      el.dispatchEvent(new Event('input', { bubbles: true }));
    }
  }, [problems.password]);
  useEffect(() => { keyRef.current?.setCustomValidity(problems.sshKey ?? ''); }, [problems.sshKey]);

  return (
    <form ref={formRef} className="lp-civ" onSubmit={(e) => e.preventDefault()} aria-labelledby={`${id}-title`}>
      <p id={`${id}-title`} className="lp-civ-title">Login</p>
      <p className="lp-civ-intro">How you sign in to the VM. Set a password, an SSH key, or both.</p>
      <div className="lp-civ-grid">
        <div className="lp-civ-field">
          <label htmlFor={`${id}-user`} className="lp-civ-label">
            User<span className="lp-civ-opt"> (optional)</span>
          </label>
          <span id={`${id}-user-hint`} className="lp-civ-hint">
            Empty = the image's own user{imageUser ? ` (${imageUser})` : ''}. It gets sudo.
          </span>
          <input
            ref={userRef}
            id={`${id}-user`}
            name="ci_user"
            className="lp-civ-input"
            value={value.user}
            placeholder={imageUser || undefined}
            autoComplete="off"
            spellCheck={false}
            autoCapitalize="off"
            aria-describedby={`${id}-user-hint`}
            data-error={`${id}-user-err`}
            onChange={(e) => onChange({ user: e.target.value })}
          />
          <span id={`${id}-user-err`} className="lp-civ-err">Error: {problems.user ?? ''}</span>
        </div>

        <div className="lp-civ-field">
          <label htmlFor={`${id}-pass`} className="lp-civ-label">Password</label>
          <span id={`${id}-pass-hint`} className="lp-civ-hint">For the console and SSH (8+ characters). Never stored.</span>
          <span className="lp-civ-secret">
            <input
              ref={passRef}
              id={`${id}-pass`}
              name="ci_password"
              type={shown ? 'text' : 'password'}
              className="lp-civ-input"
              value={value.password}
              autoComplete="new-password"
              spellCheck={false}
              autoCapitalize="off"
              aria-describedby={`${id}-pass-hint`}
              data-error={`${id}-pass-err`}
              onChange={(e) => onChange({ password: e.target.value })}
            />
            <button
              type="button"
              className="lp-civ-show"
              aria-pressed={shown}
              aria-controls={`${id}-pass`}
              title={shown ? 'Hide' : 'Show'}
              onClick={() => setShown((s) => !s)}
            >
              {shown ? <EyeOff size={14} aria-hidden="true" /> : <Eye size={14} aria-hidden="true" />}
              <span className="sr-only">Show password</span>
            </button>
          </span>
          <span id={`${id}-pass-err`} className="lp-civ-err">Error: {problems.password ?? ''}</span>
        </div>

        <div className="lp-civ-field lp-civ-wide">
          <label htmlFor={`${id}-key`} className="lp-civ-label">
            SSH public key<span className="lp-civ-opt"> (optional)</span>
          </label>
          <span id={`${id}-key-hint`} className="lp-civ-hint">One per line, such as the contents of ~/.ssh/id_ed25519.pub.</span>
          <textarea
            ref={keyRef}
            id={`${id}-key`}
            name="ci_ssh_key"
            className="lp-civ-input lp-civ-textarea"
            value={value.sshKey}
            rows={3}
            placeholder="ssh-ed25519 AAAA… you@host"
            spellCheck={false}
            autoCapitalize="off"
            aria-describedby={`${id}-key-hint`}
            data-error={`${id}-key-err`}
            onChange={(e) => onChange({ sshKey: e.target.value })}
          />
          <span id={`${id}-key-err`} className="lp-civ-err">Error: {problems.sshKey ?? ''}</span>
        </div>
      </div>
      <div ref={announcerRef} className="sr-only" aria-live="polite" />
    </form>
  );
};

export default DeployLoginFields;
