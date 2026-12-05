import { useEffect, useRef, type KeyboardEvent, type ReactNode } from 'react';

const supportsFocusgroup = typeof HTMLElement !== 'undefined' && 'focusGroup' in HTMLElement.prototype;

/** The toolbar's own buttons (not the items of a menu popover opened from it). */
const items = (bar: HTMLElement) =>
  Array.from(bar.querySelectorAll<HTMLButtonElement>('button')).filter((b) => !b.closest('[popover]'));

/*
 * A row of icon buttons that is one tab stop: role="toolbar" + focusgroup="toolbar" (arrow keys, Home/End), with
 * a roving-tabindex fallback where focusgroup isn't native (same as the remote-desktop toolbar). Disable buttons
 * with aria-disabled, not disabled, so arrow keys still reach them and their title explains why.
 */
const RowToolbar = ({ label, className, children }: { label: string; className?: string; children: ReactNode }) => {
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const bar = ref.current;
    if (supportsFocusgroup || !bar) return;
    const list = items(bar);
    if (!list.some((b) => b.tabIndex === 0)) list.forEach((b, i) => { b.tabIndex = i ? -1 : 0; });
    const onFocusIn = (e: FocusEvent) => {
      const all = items(bar);
      if (all.includes(e.target as HTMLButtonElement)) all.forEach((b) => { b.tabIndex = b === e.target ? 0 : -1; });
    };
    bar.addEventListener('focusin', onFocusIn);
    return () => bar.removeEventListener('focusin', onFocusIn);
  });

  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    if (supportsFocusgroup || !ref.current) return;
    const list = items(ref.current);
    const i = list.indexOf(document.activeElement as HTMLButtonElement);
    if (i < 0) return;
    const rtl = getComputedStyle(e.currentTarget).direction === 'rtl';
    const step: Record<string, number> = { ArrowRight: rtl ? -1 : 1, ArrowLeft: rtl ? 1 : -1 };
    let next = -1;
    if (e.key in step) next = (i + step[e.key] + list.length) % list.length;
    else if (e.key === 'Home') next = 0;
    else if (e.key === 'End') next = list.length - 1;
    if (next < 0) return;
    e.preventDefault();
    list[next].focus();
  };

  return (
    <div
      ref={ref}
      role="toolbar"
      aria-label={label}
      className={className}
      onKeyDown={onKeyDown}
      {...({ focusgroup: 'toolbar' } as Record<string, string>)}
    >
      {children}
    </div>
  );
};

export default RowToolbar;
