import { Check, Copy, X } from 'lucide-react';

/*
 * Copy button (modern-web-guidance "copy-button"): an invoker command (`--copy`) names the
 * element whose text is copied; one capture listener on the document handles every button.
 * Browsers without invoker commands get a click listener instead (only one path is registered).
 * The bubble next to the button is the visible feedback and the live region at once; it is shown
 * with opacity so it stays in the accessibility tree, and cleared after 2 s. The button is never
 * disabled while showing feedback (copying is idempotent).
 */

let lastMessage = '';
const timers = new WeakMap<HTMLElement, number>();

const report = (button: HTMLElement, ok: boolean) => {
  const tip = button.nextElementSibling as HTMLElement | null;
  window.clearTimeout(timers.get(button));
  button.removeAttribute('data-copied');
  button.removeAttribute('data-failed');
  let message = ok ? 'Copied' : 'Copy failed';
  if (message === lastMessage) message += ' '; // VoiceOver skips a repeat of the same text
  lastMessage = message;
  if (tip) tip.textContent = '';
  void button.offsetWidth; // restart the CSS animation
  button.setAttribute(ok ? 'data-copied' : 'data-failed', '');
  requestAnimationFrame(() => { if (tip) tip.textContent = message; });
  timers.set(button, window.setTimeout(() => {
    button.removeAttribute('data-copied');
    button.removeAttribute('data-failed');
    if (tip) tip.textContent = '';
  }, 2000));
};

const copyFrom = async (button: HTMLElement, target: HTMLElement) => {
  const text = target.matches('input, textarea')
    ? (target as HTMLInputElement).value
    : target.innerText.trim();
  if (!text) return;
  try {
    await navigator.clipboard.writeText(text);
    report(button, true);
  } catch {
    report(button, false); // denied, or not a secure context
  }
};

if (typeof window !== 'undefined' && !(window as unknown as { __lpveCopy?: boolean }).__lpveCopy) {
  (window as unknown as { __lpveCopy?: boolean }).__lpveCopy = true;
  if ('CommandEvent' in window) {
    // `command` events don't bubble: listen in the capture phase.
    document.addEventListener('command', (event) => {
      const e = event as Event & { command?: string; source?: HTMLElement };
      if (e.command === '--copy' && e.source && e.target instanceof HTMLElement) void copyFrom(e.source, e.target);
    }, true);
  } else {
    document.addEventListener('click', (event) => {
      if (event.defaultPrevented) return;
      const button = (event.target as Element | null)?.closest?.('button[command="--copy"]') as HTMLElement | null;
      if (!button) return;
      const target = document.getElementById(button.getAttribute('commandfor') ?? '');
      if (target) void copyFrom(button, target);
    });
  }
}

/** `targetId`: the element whose text (or value) is copied. `label`: what is copied, for screen readers. */
const CopyButton = ({ targetId, label, className = '' }: { targetId: string; label: string; className?: string }) => (
  <span className="lp-copy">
    <button
      type="button"
      {...({ command: '--copy', commandfor: targetId } as Record<string, string>)}
      aria-label={label}
      title={label}
      className={`lp-copy-btn ${className}`}
    >
      <Copy size={14} aria-hidden="true" className="lp-copy-idle" />
      <Check size={14} aria-hidden="true" className="lp-copy-ok" />
      <X size={14} aria-hidden="true" className="lp-copy-fail" />
    </button>
    <span className="lp-copy-tip" role="status" />
  </span>
);

export default CopyButton;
