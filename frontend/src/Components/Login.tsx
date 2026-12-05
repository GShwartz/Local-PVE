import { useEffect, useRef, useState } from 'react';
import { AlertCircle, ArrowRight, Eye, EyeOff, Info, Loader2, Server, WifiOff } from 'lucide-react';
import api from '../api';
import { markActive } from '../idleLogout';
import { isLoginMode, LOGIN_MODES, LoginMode, modeForUser, rememberModeFor, SESSION_KEY, SessionKind, setLoginMode } from '../mode';
import { Auth } from '../types';
import '../CSS/login-mode.css';
import '../CSS/offline-login.css';

/** What /login answers besides the ticket (agents-only sign-in: app session, no Proxmox ticket). */
type LoginAnswer = Auth & { mode?: string; session?: SessionKind; agents_only?: boolean; proxmox?: 'up' | 'down' };

/** How often the login page asks whether Proxmox answers (GET /auth/status). */
const STATUS_EVERY_MS = 20_000;

const ADMIN_MODE_REFUSED =
  'Admin mode needs an administrator account. Choose PVE management or Agent management.';

interface LoginProps {
  onLoginSuccess: (authData: Auth) => void;
  /** Why the last session ended (idle logout, expired ticket); shown above the form. */
  notice?: string | null;
}

type Field = 'username' | 'password';

const FIELDS: Record<Field, { label: string; error: string }> = {
  username: { label: 'User name', error: 'Enter your user name.' },
  password: { label: 'Password', error: 'Enter your password.' },
};
const id = (field: Field, part?: string) => `login-${field}${part ? `-${part}` : ''}`;

/**
 * Keeps aria-invalid and the error link in step with the CSS :user-invalid state, which
 * only matches once the user has left a field or tried to submit. One polite live region
 * announces an error that appears when the user leaves a field; after a failed submit the
 * browser moves focus to the first invalid field, which reads its error instead.
 */
function useUserInvalid(form: React.RefObject<HTMLFormElement>, announcer: React.RefObject<HTMLDivElement>) {
  const [invalid, setInvalid] = useState<Record<Field, boolean>>({ username: false, password: false });

  useEffect(() => {
    const root = form.current;
    if (!root) return;
    const announced = new WeakSet<Element>();
    let timer: number | undefined;
    let announcedField: Element | null = null;

    const fieldOf = (t: EventTarget | null): Field | null =>
      t instanceof HTMLInputElement && (t.name === 'username' || t.name === 'password') ? t.name : null;

    const sync = (el: HTMLInputElement, announce: boolean) => {
      const field = fieldOf(el);
      if (!field) return;
      const isInvalid = el.matches(':user-invalid');
      setInvalid(prev => (prev[field] === isInvalid ? prev : { ...prev, [field]: isInvalid }));
      const region = announcer.current;
      if (isInvalid && announce && !announced.has(el) && region) {
        announced.add(el);
        announcedField = el;
        window.clearTimeout(timer);
        region.textContent = '';
        // Wait until the screen reader has read the field that receives focus next.
        timer = window.setTimeout(() => {
          region.textContent = `${FIELDS[field].label}: Error: ${FIELDS[field].error}`;
        }, 500);
      } else if (!isInvalid) {
        announced.delete(el);
        if (announcedField === el && region) {
          window.clearTimeout(timer);
          region.textContent = '';
        }
      }
    };

    const onBlur = (e: Event) => sync(e.target as HTMLInputElement, true);
    const onInput = (e: Event) => {
      const el = e.target as HTMLInputElement;
      // Drop the custom message (set on 'invalid') first, or the field still counts as invalid.
      // This runs before React's own handlers, which listen at the app root.
      if (fieldOf(el)) el.setCustomValidity('');
      sync(el, false);
    };
    // A failed submit fires 'invalid' (it doesn't bubble) on every failing field; focus
    // then moves to the first one, which announces it, so don't announce these.
    const onInvalid = (e: Event) => {
      announced.add(e.target as Element);
      // :user-invalid starts matching right after the event.
      const el = e.target as HTMLInputElement;
      queueMicrotask(() => sync(el, false));
    };
    root.addEventListener('blur', onBlur, true);
    root.addEventListener('input', onInput);
    root.addEventListener('invalid', onInvalid, true);
    return () => {
      window.clearTimeout(timer);
      root.removeEventListener('blur', onBlur, true);
      root.removeEventListener('input', onInput);
      root.removeEventListener('invalid', onInvalid, true);
    };
  }, [form, announcer]);

  return invalid;
}

function errorMessage(error: any): string {
  if (!error?.response) return "Can't reach the Local-PVE server. Check that the backend is running, then try again.";
  const detail = error.response.data?.detail;
  // Proxmox is down and no agents-only sign-in matched: the backend explains what still works.
  if (error.response.status === 401 && typeof detail === 'string' && detail.includes('unreachable')) return detail;
  if (error.response.status === 401) return 'The user name or password is wrong.';
  return typeof detail === 'string' && detail ? detail : 'Sign-in failed. Try again.';
}

const inputClass =
  'lp-login-input block w-full min-h-12 rounded-lg border border-gray-400 bg-white px-3.5 text-base text-gray-900 ' +
  'placeholder:text-gray-400 transition-colors ' +
  'focus-visible:border-blue-600 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600';

const Login = ({ onLoginSuccess, notice }: LoginProps) => {
  const formRef = useRef<HTMLFormElement>(null);
  const announcerRef = useRef<HTMLDivElement>(null);
  const passwordRef = useRef<HTMLInputElement>(null);
  const invalid = useUserInvalid(formRef, announcerRef);

  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [showPassword, setShowPassword] = useState(false);
  const [capsLock, setCapsLock] = useState(false);
  // The mode this user last signed in with (per user name, set as the name is typed), else PVE management.
  const [mode, setMode] = useState<LoginMode>('pve');
  const modeGroupRef = useRef<HTMLFieldSetElement>(null);
  // Proxmox reachability: while it's down only Agent management can be signed in to.
  const [proxmox, setProxmox] = useState<'up' | 'down' | null>(null);
  const [offlineDays, setOfflineDays] = useState(30);
  const proxmoxDown = proxmox === 'down';
  const effectiveMode: LoginMode = proxmoxDown ? 'agent' : mode;

  useEffect(() => {
    let alive = true;
    const probe = async () => {
      try {
        const { data } = await api.get<{ proxmox: 'up' | 'down'; offline_login_days?: number }>('/auth/status');
        if (!alive) return;
        setProxmox(data.proxmox);
        if (typeof data.offline_login_days === 'number') setOfflineDays(data.offline_login_days);
      } catch {
        // Backend unreachable: sign-in will say so.
      }
    };
    void probe();
    const timer = window.setInterval(probe, STATUS_EVERY_MS);
    return () => { alive = false; window.clearInterval(timer); };
  }, []);

  // Preselect the mode this user last used here; a name never used here gets PVE management.
  const onUsernameInput = (e: React.FormEvent<HTMLInputElement>) => {
    setMode(modeForUser(e.currentTarget.value) ?? 'pve');
    if (error === ADMIN_MODE_REFUSED) setError(null);
  };

  const describedBy = (field: Field, extra: (string | false)[] = []) =>
    [...extra, invalid[field] && id(field, 'error')].filter(Boolean).join(' ') || undefined;

  const handleSubmit = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    if (isLoading) return; // the button stays focusable while busy, so ignore repeat presses
    const data = new FormData(e.currentTarget);
    const username = String(data.get('username') ?? '').trim();
    const password = String(data.get('password') ?? '');

    setIsLoading(true);
    setError(null);
    try {
      const { data: auth } = await api.post<LoginAnswer>('/login', { username, password, mode: effectiveMode });
      // A backend from before login modes ignores `mode`: refuse Admin mode here as well.
      if (effectiveMode === 'admin' && auth.role !== 'admin') {
        throw { response: { status: 403, data: { detail: ADMIN_MODE_REFUSED } } };
      }
      const signedMode = isLoginMode(auth.mode) ? auth.mode : effectiveMode;
      setLoginMode(signedMode);
      const kind: SessionKind = auth.session === 'local' || auth.session === 'offline' ? auth.session : 'proxmox';
      localStorage.setItem(SESSION_KEY, kind);
      // Remember the choice for this user, unless the outage forced Agent mode on a Proxmox account.
      if (kind !== 'offline') rememberModeFor([username, auth.username], signedMode);
      if (auth.proxmox) setProxmox(auth.proxmox);

      document.cookie = `PVEAuthCookie=${auth.ticket}; path=/; SameSite=Strict; Secure`;
      document.cookie = `CSRFPreventionToken=${auth.csrf_token}; path=/; SameSite=Strict; Secure`;
      localStorage.setItem('csrf_token', auth.csrf_token);
      localStorage.setItem('ticket', auth.ticket);
      const name = auth.username ?? username;
      localStorage.setItem('username', name);
      localStorage.setItem('role', auth.role ?? 'viewer');
      if (auth.user_dir) localStorage.setItem('user_dir', auth.user_dir);
      markActive(); // start the idle timer fresh, not from a previous session

      onLoginSuccess({ ...auth, username: name, role: auth.role ?? 'viewer' });
    } catch (err: any) {
      setError(errorMessage(err));
      setIsLoading(false);
      setShowPassword(false);
      // Wrong credentials: select the password so typing replaces it. (Clearing it would
      // flag it as empty at once, since the submit already counted as interaction.)
      if (err?.response?.status === 401 && passwordRef.current) {
        passwordRef.current.focus();
        passwordRef.current.select();
        // The sign-in found Proxmox down before the status check did.
        if (String(err?.response?.data?.detail ?? '').includes('unreachable')) setProxmox('down');
      } else if (err?.response?.status === 403 && effectiveMode === 'admin') {
        // Admin mode refused: put the user on the mode choice so they can pick another.
        modeGroupRef.current?.querySelector<HTMLInputElement>('input:checked')?.focus();
      }
    }
  };

  // Field-level messages from the browser's own validation bubble, in our wording.
  const onInvalidField = (field: Field) => (e: React.FormEvent<HTMLInputElement>) => {
    const el = e.currentTarget;
    if (el.validity.valueMissing || el.validity.patternMismatch) el.setCustomValidity(FIELDS[field].error);
  };

  const onPasswordKey = (e: React.KeyboardEvent<HTMLInputElement>) => setCapsLock(e.getModifierState('CapsLock'));

  return (
    <main className="min-h-dvh w-full flex justify-center items-start sm:items-center bg-gray-50 relative overflow-hidden px-4 pt-[10dvh] pb-8 sm:py-8">
      {/* Background: soft tints only, so both themes keep their surface colour. */}
      <div aria-hidden="true" className="absolute inset-0 pointer-events-none">
        <div className="absolute -top-32 -left-24 h-96 w-96 rounded-full bg-blue-100/60 blur-3xl" />
        <div className="absolute -bottom-40 -right-24 h-[28rem] w-[28rem] rounded-full bg-indigo-100/60 blur-3xl" />
        <div className="absolute top-0 inset-x-0 h-1 bg-gradient-to-r from-blue-500 via-indigo-500 to-purple-500" />
      </div>

      <div className="w-full max-w-sm relative z-10 animate-fade-in-up">
        <header className="text-center mb-6">
          <div className="inline-flex items-center justify-center w-12 h-12 rounded-2xl bg-blue-600 text-white shadow-lg shadow-blue-600/20 mb-3">
            <Server size={24} strokeWidth={2} aria-hidden="true" />
          </div>
          <h1 className="text-2xl font-bold text-gray-900">Sign in to Local-PVE</h1>
          <p className="text-gray-600 text-sm mt-1">Use your Proxmox VE account, or a local agent account.</p>
        </header>

        <div className="bg-white rounded-2xl shadow-xl shadow-gray-900/5 border border-gray-200 p-6 sm:p-8">
          {proxmoxDown && (
            <div role="status" className="mb-5 flex gap-2.5 rounded-lg border border-amber-200 bg-amber-50 px-3.5 py-3 text-sm text-amber-900">
              <WifiOff size={18} className="mt-0.5 shrink-0" aria-hidden="true" />
              <div>
                <p className="font-semibold">Proxmox is unreachable — agents only</p>
                <p className="mt-0.5">
                  Sign in with a local agent account, or with your Proxmox account if you signed in here
                  {offlineDays > 0 ? ` within the last ${offlineDays} days` : ''}. PVE management and Admin come back
                  when Proxmox answers again.
                </p>
              </div>
            </div>
          )}

          {notice && !error && (
            <div role="status" className="mb-5 flex gap-2.5 rounded-lg border border-blue-200 bg-blue-50 px-3.5 py-3 text-sm text-blue-900">
              <Info size={18} className="mt-0.5 shrink-0" aria-hidden="true" />
              <p>{notice}</p>
            </div>
          )}

          {/* Always in the page, so a message placed in it is announced. */}
          <div role="alert" className={error ? 'mb-5' : undefined}>
            {error && (
              <div className="flex gap-2.5 rounded-lg border border-red-200 bg-red-50 px-3.5 py-3 text-sm text-red-800">
                <AlertCircle size={18} className="mt-0.5 shrink-0" role="img" aria-label="Error" />
                <p>{error}</p>
              </div>
            )}
          </div>

          <form ref={formRef} method="post" onSubmit={handleSubmit} className="space-y-5">
            <div className="lp-login-field">
              <label htmlFor={id('username')} className="block text-sm font-medium text-gray-800 mb-1.5">
                {FIELDS.username.label}
              </label>
              <input
                id={id('username')}
                name="username"
                type="text"
                required
                pattern=".*\S.*"
                autoComplete="username"
                autoCapitalize="none"
                autoCorrect="off"
                spellCheck={false}
                enterKeyHint="next"
                aria-invalid={invalid.username}
                aria-describedby={describedBy('username', [id('username', 'hint')])}
                onInvalid={onInvalidField('username')}
                onInput={onUsernameInput}
                className={inputClass}
              />
              <p id={id('username', 'hint')} className="mt-1.5 text-xs text-gray-600">
                Just your name, like <span className="font-mono">gil</span> or <span className="font-mono">root</span>.
                Other realms: <span className="font-mono">name@realm</span>.
              </p>
              <p id={id('username', 'error')} className="lp-field-error mt-1.5 items-center gap-1.5 text-sm font-medium text-red-700">
                <AlertCircle size={16} className="shrink-0" role="img" aria-label="Error" />
                {FIELDS.username.error}
              </p>
            </div>

            <div className="lp-login-field">
              <label htmlFor={id('password')} className="block text-sm font-medium text-gray-800 mb-1.5">
                {FIELDS.password.label}
              </label>
              <div className="relative">
                <input
                  ref={passwordRef}
                  id={id('password')}
                  name="password"
                  type={showPassword ? 'text' : 'password'}
                  required
                  autoComplete="current-password"
                  autoCapitalize="none"
                  autoCorrect="off"
                  spellCheck={false}
                  enterKeyHint="done"
                  aria-invalid={invalid.password}
                  aria-describedby={describedBy('password', [capsLock && id('password', 'caps')])}
                  onInvalid={onInvalidField('password')}
                  onKeyDown={onPasswordKey}
                  onKeyUp={onPasswordKey}
                  onBlur={() => setCapsLock(false)}
                  className={`${inputClass} pr-12`}
                />
                <button
                  type="button"
                  aria-pressed={showPassword}
                  aria-label="Show password"
                  aria-describedby={id('password', 'reveal')}
                  title={showPassword ? 'Hide password' : 'Show password'}
                  onClick={() => setShowPassword(v => !v)}
                  className="absolute inset-y-0 right-0 flex w-12 items-center justify-center rounded-r-lg text-gray-500
                             hover:text-gray-800 focus-visible:outline focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-blue-600"
                >
                  {showPassword ? <EyeOff size={18} aria-hidden="true" /> : <Eye size={18} aria-hidden="true" />}
                </button>
                <span id={id('password', 'reveal')} className="sr-only">Shows your password on the screen.</span>
              </div>
              {capsLock && (
                <p id={id('password', 'caps')} className="mt-1.5 text-xs font-medium text-amber-800">
                  Caps Lock is on.
                </p>
              )}
              <p id={id('password', 'error')} className="lp-field-error mt-1.5 items-center gap-1.5 text-sm font-medium text-red-700">
                <AlertCircle size={16} className="shrink-0" role="img" aria-label="Error" />
                {FIELDS.password.error}
              </p>
            </div>

            <fieldset ref={modeGroupRef} className="lp-mode-group">
              <legend className="block text-sm font-medium text-gray-800 mb-1.5">Sign in for</legend>
              <div className="lp-mode-options">
                {LOGIN_MODES.map(m => {
                  const unavailable = proxmoxDown && m.id !== 'agent';
                  return (
                    <label key={m.id} className="lp-mode-option">
                      <input
                        type="radio"
                        name="mode"
                        value={m.id}
                        checked={effectiveMode === m.id}
                        disabled={unavailable}
                        onChange={() => { setMode(m.id); if (error === ADMIN_MODE_REFUSED) setError(null); }}
                        aria-describedby={`login-mode-${m.id}-desc`}
                      />
                      <span>
                        <span className="lp-mode-title">{m.label}</span>
                        <span id={`login-mode-${m.id}-desc`} className="lp-mode-desc">
                          {unavailable ? 'Unavailable: Proxmox is unreachable.' : m.description}
                        </span>
                      </span>
                    </label>
                  );
                })}
              </div>
            </fieldset>

            <button
              type="submit"
              aria-disabled={isLoading || undefined}
              className={`w-full min-h-12 flex items-center justify-center gap-2 rounded-lg bg-blue-600 px-4 font-semibold text-white
                          shadow-sm transition-colors hover:bg-blue-700 active:bg-blue-800
                          focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600
                          ${isLoading ? 'cursor-progress opacity-80 hover:bg-blue-600' : ''}`}
            >
              {isLoading ? (
                <>
                  <Loader2 size={18} className="animate-spin motion-reduce:animate-none" aria-hidden="true" />
                  Signing in…
                </>
              ) : (
                <>
                  Sign in
                  <ArrowRight size={18} aria-hidden="true" />
                </>
              )}
            </button>
          </form>
        </div>

        <p className="text-center text-xs text-gray-500 mt-6">
          © {new Date().getFullYear()} Local-PVE by Gil Shwartz
        </p>
      </div>

      <div ref={announcerRef} aria-live="polite" className="sr-only" />
    </main>
  );
};

export default Login;
