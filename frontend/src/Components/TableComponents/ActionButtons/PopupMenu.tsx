import {
  useCallback, useEffect, useId, useRef, useState,
  type CSSProperties, type RefObject, type KeyboardEvent as ReactKeyboardEvent, type ReactNode,
} from 'react';
import type { LucideIcon } from 'lucide-react';

/*
 * Popup menu anchored to a trigger button (the row's ⋮ menu and the Clone menu).
 *
 * Built on platform features, each with a fallback:
 * - popover="auto": top layer (never clipped by the table's scroll container), light
 *   dismiss, Esc, focus return. No Popover API -> shown/hidden from React state.
 * - Invoker commands (commandfor + command="toggle-popover") open it; older browsers
 *   get popovertarget instead.
 * - CSS anchor positioning places it under the trigger and flips at viewport edges
 *   (index.css .lp-menu). No anchor positioning -> placed from script on open.
 * - focusgroup="menu" gives arrow-key navigation natively; elsewhere a keydown handler
 *   does it and the menu/menuitem roles are set explicitly.
 */

export const supportsPopover = typeof HTMLElement !== 'undefined'
  && Object.prototype.hasOwnProperty.call(HTMLElement.prototype, 'popover');
const supportsInvokers = typeof HTMLButtonElement !== 'undefined' && 'commandForElement' in HTMLButtonElement.prototype;
const supportsFocusgroup = typeof HTMLElement !== 'undefined' && 'focusGroup' in HTMLElement.prototype;
export const supportsAnchor = typeof CSS !== 'undefined' && CSS.supports('position-area: block-end');

/**
 * Fallback for browsers without CSS anchor positioning: put a fixed-position top-layer
 * element below the anchor's end edge, flip it above when there is no room, and keep it
 * inside the viewport. No-op where `.lp-menu` anchor positioning does the job.
 */
export const placeUnderAnchor = (anchor: HTMLElement | null, el: HTMLElement | null) => {
  if (supportsAnchor || !anchor || !el) return;
  const r = anchor.getBoundingClientRect();
  const w = el.offsetWidth, h = el.offsetHeight, gap = 4;
  let top = r.bottom + gap;
  if (top + h > window.innerHeight && r.top - gap - h >= 0) top = r.top - gap - h;
  const left = Math.min(Math.max(8, r.right - w), window.innerWidth - w - 8);
  el.style.left = `${left}px`;
  el.style.top = `${top}px`;
};

export interface PopupMenuItem {
  key: string;
  label: string;
  icon?: LucideIcon;
  /** Extra classes for the icon (e.g. a hue). */
  iconClassName?: string;
  onSelect: () => void;
  disabled?: boolean;
  /** Shown under a disabled item to say why. */
  hint?: string;
  /**
   * Unavailable but still focusable (aria-disabled), so arrow keys reach it and its hint is read
   * (e.g. a "coming soon" item). Selecting it does nothing.
   */
  softDisabled?: boolean;
  /** Tooltip. */
  title?: string;
  tone?: 'default' | 'danger';
}

interface PopupMenuProps {
  items: PopupMenuItem[];
  /** Trigger content; a function receives whether the menu is open. */
  children: ReactNode | ((open: boolean) => ReactNode);
  triggerClassName: string;
  triggerStyle?: CSSProperties;
  /** Accessible name when the trigger has no visible text (icon-only). */
  triggerLabel?: string;
  triggerTitle?: string;
  triggerDisabled?: boolean;
  /** Pass to share the trigger (and its anchor) with other anchored UI, e.g. a follow-up popover. */
  triggerRef?: RefObject<HTMLButtonElement>;
  /** CSS anchor name for the trigger; generated when omitted. */
  anchorName?: string;
  wrapperClassName?: string;
  wrapperStyle?: CSSProperties;
  /** Rendered inside the wrapper after the menu (e.g. a portaled dialog), so its clicks are contained too. */
  after?: ReactNode;
}

const enabledItems = (menu: HTMLElement | null) =>
  menu ? Array.from(menu.querySelectorAll<HTMLButtonElement>('button:not(:disabled)')) : [];

const PopupMenu = ({
  items, children, triggerClassName, triggerStyle, triggerLabel, triggerTitle, triggerDisabled,
  triggerRef: externalTriggerRef, anchorName: externalAnchorName,
  wrapperClassName = 'relative', wrapperStyle, after,
}: PopupMenuProps) => {
  const uid = useId().replace(/[^a-zA-Z0-9_-]/g, '');
  const triggerId = `menu-trigger-${uid}`;
  const menuId = `menu-${uid}`;
  const anchorName = externalAnchorName ?? `--menu-${uid}`;

  const ownTriggerRef = useRef<HTMLButtonElement>(null);
  const triggerRef = externalTriggerRef ?? ownTriggerRef;
  const popoverRef = useRef<HTMLDivElement>(null);
  const groupRef = useRef<HTMLDivElement>(null);
  const [open, setOpen] = useState(false);
  // Set on pointerdown: a pointer open keeps focus on the trigger; a keyboard open enters the menu.
  const openedByPointer = useRef(false);

  const afterOpen = useCallback(() => {
    placeUnderAnchor(triggerRef.current, popoverRef.current);
    if (!openedByPointer.current) enabledItems(groupRef.current)[0]?.focus();
    openedByPointer.current = false;
  }, [triggerRef]);

  const close = useCallback((restoreFocus: boolean) => {
    if (supportsPopover) popoverRef.current?.hidePopover();
    else setOpen(false);
    if (restoreFocus) triggerRef.current?.focus();
  }, [triggerRef]);

  // Popover path: mirror the native open state (for aria-expanded) and run open-time work.
  useEffect(() => {
    const m = popoverRef.current;
    if (!supportsPopover || !m) return;
    const onToggle = (e: Event) => {
      const isOpen = (e as ToggleEvent).newState === 'open';
      setOpen(isOpen);
      if (isOpen) afterOpen();
    };
    m.addEventListener('toggle', onToggle);
    return () => m.removeEventListener('toggle', onToggle);
  }, [afterOpen]);

  // While open: close when focus moves outside (Tab away). Without the Popover API, also
  // handle outside clicks, Esc and the open-time work.
  useEffect(() => {
    if (!open) return;
    const inside = (n: EventTarget | null) =>
      n instanceof Node && (popoverRef.current?.contains(n) || triggerRef.current?.contains(n));
    const onFocusIn = (e: FocusEvent) => { if (!inside(e.target)) close(false); };
    document.addEventListener('focusin', onFocusIn);
    if (supportsPopover) return () => document.removeEventListener('focusin', onFocusIn);

    afterOpen();
    const onPointerDown = (e: PointerEvent) => { if (!inside(e.target)) close(false); };
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') close(true); };
    document.addEventListener('pointerdown', onPointerDown);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('focusin', onFocusIn);
      document.removeEventListener('pointerdown', onPointerDown);
      document.removeEventListener('keydown', onKey);
    };
  }, [open, afterOpen, close, triggerRef]);

  const onTriggerKeyDown = (e: ReactKeyboardEvent) => {
    if (e.key === 'Enter' || e.key === ' ') openedByPointer.current = false;
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      openedByPointer.current = false;
      if (open) enabledItems(groupRef.current)[0]?.focus();
      else triggerRef.current?.click(); // one open path: the invoker
    }
  };

  // Arrow keys inside the menu when focusgroup is not native.
  const onMenuKeyDown = (e: ReactKeyboardEvent) => {
    if (supportsFocusgroup || !['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(e.key)) return;
    const list = enabledItems(groupRef.current);
    const current = list.indexOf(document.activeElement as HTMLButtonElement);
    if (current < 0 || list.length === 0) return;
    e.preventDefault();
    const next = e.key === 'Home' ? 0 : e.key === 'End' ? list.length - 1
      : (current + (e.key === 'ArrowUp' ? -1 : 1) + list.length) % list.length;
    list[next].focus({ preventScroll: true });
  };

  // Trigger wiring: invoker commands, else popovertarget, else React state.
  const triggerOpenProps: Record<string, unknown> = supportsPopover
    ? (supportsInvokers ? { commandfor: menuId, command: 'toggle-popover' } : { popovertarget: menuId })
    : { onClick: () => setOpen(v => !v) };
  const groupRoleProps: Record<string, unknown> = supportsFocusgroup
    ? { focusgroup: 'menu nomemory' }
    : { focusgroup: 'menu nomemory', role: 'menu' };
  const itemRoleProps: Record<string, unknown> = supportsFocusgroup ? {} : { role: 'menuitem' };

  return (
    // Clicks here (menu, trigger, and anything in `after`) must not reach the row's toggle handler.
    <div className={wrapperClassName} style={wrapperStyle} onClick={e => e.stopPropagation()}>
      <button
        ref={triggerRef}
        id={triggerId}
        type="button"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={triggerLabel}
        title={triggerTitle}
        disabled={triggerDisabled}
        onPointerDown={() => { openedByPointer.current = true; }}
        onKeyDown={onTriggerKeyDown}
        {...triggerOpenProps}
        style={{ ...triggerStyle, anchorName } as CSSProperties}
        className={triggerClassName}
      >
        {typeof children === 'function' ? children(open) : children}
      </button>

      {/* Immediately after its trigger, so browsers add no implicit aria-details. */}
      <div
        ref={popoverRef}
        id={menuId}
        {...(supportsPopover ? { popover: 'auto' } : {})}
        hidden={!supportsPopover && !open}
        className="lp-menu min-w-[9.5rem] rounded-lg border border-gray-300 bg-white p-1 text-left shadow-lg"
        style={{ positionAnchor: anchorName } as CSSProperties}
      >
        <div ref={groupRef} aria-labelledby={triggerId} onKeyDown={onMenuKeyDown} {...groupRoleProps}>
          {items.map(({ key, label, icon: Icon, iconClassName = '', onSelect, disabled, hint, softDisabled, title, tone = 'default' }) => (
            <button
              key={key}
              type="button"
              {...itemRoleProps}
              disabled={disabled}
              aria-disabled={softDisabled || undefined}
              title={title}
              onClick={() => { if (softDisabled) return; close(false); onSelect(); }}
              onPointerMove={e => { if (!e.currentTarget.disabled) e.currentTarget.focus({ preventScroll: true }); }}
              className={`flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-xs font-medium
                          transition-colors focus:outline-none disabled:cursor-not-allowed disabled:text-gray-400
                          disabled:hover:bg-transparent aria-disabled:cursor-not-allowed aria-disabled:text-gray-400
                          aria-disabled:hover:bg-transparent
                          ${tone === 'danger'
                            ? 'text-red-600 hover:bg-red-50 focus:bg-red-50'
                            : 'text-gray-700 hover:bg-gray-100 focus:bg-gray-100'}`}
            >
              {Icon && <Icon size={14} strokeWidth={2} className={`flex-shrink-0 ${iconClassName}`} aria-hidden="true" />}
              <span className="flex min-w-0 flex-col">
                <span className="whitespace-nowrap">{label}</span>
                {(disabled || softDisabled) && hint && <span className="text-[11px] font-normal leading-tight text-gray-500">{hint}</span>}
              </span>
            </button>
          ))}
        </div>
      </div>

      {after}
    </div>
  );
};

export default PopupMenu;
