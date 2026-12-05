import {
  Children, isValidElement, useEffect, useId, useRef, useState,
  type CSSProperties, type ReactNode,
} from 'react';
import { placeUnderAnchor, supportsPopover } from '../TableComponents/ActionButtons/PopupMenu';
import '../../CSS/help-tip.css';

/*
 * HelpTip: a small rounded "i" button that opens a help window (a toggletip) next to it.
 * Use it for explanations too long for a `title` tooltip: what an action does, where it runs,
 * as whom, and its side effects. Short clarifications stay in `title` attributes.
 *
 * Built on platform features, each with a fallback (modern-web-guidance:
 * interest-triggered-tooltips, declarative-dialog-popover-control, viewport-aware-dropdowns):
 * - popover="hint": top layer (never clipped by a card's overflow), light dismiss, Esc, and it
 *   doesn't close an open menu. Where "hint" isn't supported it falls back to popover="auto"
 *   (a "manual" fallback would never close after a click). No Popover API at all: shown from
 *   React state, with Esc / outside click / focus leaving handled here.
 * - The button opens it on click / Enter / Space (popovertarget). Where interest invokers are
 *   native (`interestfor`), hover, focus and long-press open it too, and the click uses
 *   popovertargetaction="show" so it doesn't close what hover just opened. No polyfill is
 *   loaded: the click path works everywhere.
 * - CSS anchor positioning places it below the button and flips at the viewport edges
 *   (help-tip.css, gated by @supports). Without it, it's placed from script on open.
 * - ARIA (toggletip rule): role="tooltip" on the window, aria-expanded on the button kept in
 *   sync from the popover's `toggle` event; the window sits right after the button in the DOM so
 *   reading keys reach it. Focus is never moved into it.
 *
 * Don't put it inside a <fieldset disabled> (the button would be disabled too) or a <label>.
 */

const supportsInterest = typeof HTMLButtonElement !== 'undefined' && 'interestForElement' in HTMLButtonElement.prototype;

/** The `popover` property reports the type the browser really uses: "manual" when "hint" is unsupported. */
const supportsHint = (() => {
  if (!supportsPopover || typeof document === 'undefined') return false;
  try {
    const probe = document.createElement('div') as HTMLDivElement & { popover: string | null };
    probe.popover = 'hint';
    return probe.popover === 'hint';
  } catch {
    return false;
  }
})();

export interface HelpTipProps {
  /** What the help is about, e.g. "Command shell". The button is named "About <label>". */
  label: string;
  /** The explanation: a string, or HelpP paragraphs / HelpList lists (spans, valid anywhere). */
  children: ReactNode;
  /** First line of the window; defaults to `label`. */
  heading?: string;
  /** Overrides the button's accessible name (default "About <label>"). */
  buttonLabel?: string;
  /** Extra classes for the wrapper. */
  className?: string;
}

const HelpTip = ({ label, children, heading, buttonLabel, className = '' }: HelpTipProps) => {
  const uid = useId().replace(/[^a-zA-Z0-9_-]/g, '');
  const popId = `help-${uid}`;
  const anchorName = `--help-${uid}`;
  const btnRef = useRef<HTMLButtonElement>(null);
  const popRef = useRef<HTMLSpanElement>(null);
  const [open, setOpen] = useState(false);

  // Popover path: the popover is the source of truth (Esc, light dismiss, hover can all close it).
  useEffect(() => {
    const el = popRef.current;
    if (!supportsPopover || !el) return;
    const onToggle = (e: Event) => {
      const isOpen = (e as ToggleEvent).newState === 'open';
      setOpen(isOpen);
      if (isOpen) placeUnderAnchor(btnRef.current, el);
    };
    el.addEventListener('toggle', onToggle);
    return () => el.removeEventListener('toggle', onToggle);
  }, []);

  // No Popover API: place it, and close on Esc, an outside click, or focus moving away.
  useEffect(() => {
    if (supportsPopover || !open) return;
    placeUnderAnchor(btnRef.current, popRef.current);
    const inside = (n: EventTarget | null) =>
      n instanceof Node && (popRef.current?.contains(n) || btnRef.current?.contains(n));
    const onPointerDown = (e: PointerEvent) => { if (!inside(e.target)) setOpen(false); };
    const onFocusIn = (e: FocusEvent) => { if (!inside(e.target)) setOpen(false); };
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return;
      setOpen(false);
      btnRef.current?.focus();
    };
    document.addEventListener('pointerdown', onPointerDown);
    document.addEventListener('focusin', onFocusIn);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('pointerdown', onPointerDown);
      document.removeEventListener('focusin', onFocusIn);
      document.removeEventListener('keydown', onKey);
    };
  }, [open]);

  const triggerProps: Record<string, unknown> = supportsPopover
    ? (supportsInterest
      ? { interestfor: popId, popovertarget: popId, popovertargetaction: 'show' }
      : { popovertarget: popId })
    : { onClick: () => setOpen((v) => !v), 'aria-controls': popId };

  // Plain strings become a paragraph; elements are used as they are.
  const body = Children.toArray(children).every((c) => !isValidElement(c))
    ? <span className="lp-help-p">{children}</span>
    : children;

  return (
    // Clicks here must not reach a row's or card's own click handlers.
    <span className={`lp-help ${className}`} onClick={(e) => e.stopPropagation()}>
      <button
        ref={btnRef}
        type="button"
        className="lp-help-btn"
        aria-label={buttonLabel ?? `About ${label}`}
        aria-expanded={open}
        {...triggerProps}
        style={{ anchorName } as CSSProperties}
      >
        <span aria-hidden="true">i</span>
      </button>
      {/* Right after its button, so reading keys reach it once open. */}
      <span
        ref={popRef}
        id={popId}
        role="tooltip"
        {...(supportsPopover ? { popover: supportsHint ? 'hint' : 'auto' } : {})}
        hidden={!supportsPopover && !open}
        data-open={!supportsPopover && open ? '' : undefined}
        className="lp-help-pop"
        style={{ positionAnchor: anchorName } as CSSProperties}
      >
        <span className="lp-help-title">{heading ?? label}</span>
        {body}
      </span>
    </span>
  );
};

/** A paragraph inside a HelpTip (a block span, so a HelpTip is valid in any phrasing context). */
export const HelpP = ({ children }: { children: ReactNode }) => <span className="lp-help-p">{children}</span>;

/** A bulleted list inside a HelpTip. */
export const HelpList = ({ items }: { items: ReactNode[] }) => (
  <span role="list" className="lp-help-list">
    {items.map((item, i) => <span role="listitem" key={i}>{item}</span>)}
  </span>
);

export default HelpTip;
