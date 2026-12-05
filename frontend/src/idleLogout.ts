// Log the user out of the app after IDLE_LIMIT_MS without any interaction.
//
// The last-activity time is kept in localStorage, so activity in any open tab keeps all tabs signed in,
// and reopening the app after a long break logs out straight away. This is client-side only: the
// Proxmox ticket itself stays valid until it expires (at most 2 hours after the last renewal).
// Agents-only app sessions (`LPVE:` tokens) also expire on the server after 30 minutes without a
// request, and logout revokes them there (App.tsx revokeSession).

export const IDLE_LIMIT_MS = 30 * 60 * 1000;
const LAST_ACTIVITY_KEY = 'lpve-last-activity';
const WRITE_EVERY_MS = 15_000;  // throttle localStorage writes from frequent events like pointermove
const CHECK_EVERY_MS = 30_000;
const ACTIVITY_EVENTS = ['pointerdown', 'pointermove', 'keydown', 'wheel', 'touchstart', 'scroll'] as const;

/** Record activity now (call on login so an old timestamp from a previous session is not used). */
export const markActive = () => localStorage.setItem(LAST_ACTIVITY_KEY, String(Date.now()));

/** Forget the activity record (call on logout). */
export const clearActivity = () => localStorage.removeItem(LAST_ACTIVITY_KEY);

const lastActivity = () => Number(localStorage.getItem(LAST_ACTIVITY_KEY)) || 0;

/** Watch for inactivity; calls onIdle once when the limit is reached. Returns a stop function. */
export const startIdleLogout = (onIdle: () => void): (() => void) => {
  if (!lastActivity()) markActive(); // session restored from before this feature existed

  let lastWrite = 0;
  let fired = false;

  const onActivity = () => {
    const now = Date.now();
    if (now - lastWrite >= WRITE_EVERY_MS) {
      lastWrite = now;
      markActive();
    }
  };
  const check = () => {
    if (!fired && Date.now() - lastActivity() >= IDLE_LIMIT_MS) {
      fired = true;
      onIdle();
    }
  };
  const onVisible = () => {
    if (document.visibilityState === 'visible') check();
  };

  check(); // reopened after a long break: log out before anything else happens
  const opts: AddEventListenerOptions = { passive: true, capture: true }; // capture: scroll does not bubble
  ACTIVITY_EVENTS.forEach(ev => document.addEventListener(ev, onActivity, opts));
  document.addEventListener('visibilitychange', onVisible);
  const timer = window.setInterval(check, CHECK_EVERY_MS);

  return () => {
    window.clearInterval(timer);
    ACTIVITY_EVENTS.forEach(ev => document.removeEventListener(ev, onActivity, opts));
    document.removeEventListener('visibilitychange', onVisible);
  };
};
