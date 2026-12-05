import { useEffect, useRef, type KeyboardEvent } from 'react';
import type { LucideIcon } from 'lucide-react';

const supportsFocusgroup = typeof HTMLElement !== 'undefined' && 'focusGroup' in HTMLElement.prototype;

export type TabItem = {
  id: string;
  label: string;
  icon?: LucideIcon;
  /** Read before the label by screen readers only (e.g. "Node "). */
  srPrefix?: string;
};

/** The id of a tab's button, for the panel's `aria-labelledby`. */
export const tabDomId = (prefix: string, id: string) => `${prefix}-tab-${id}`;

/**
 * A row of tabs (`.lp-tabs`): one line that scrolls sideways when the tabs don't fit.
 *
 * focusgroup="tablist" gives the tab/tablist roles and arrow keys natively; elsewhere a roving
 * tabindex with a keydown handler does. `nomemory` + `focusgroupstart` on the selected tab make
 * focus entering the row land on the selected tab. A tab is selected on activation (click, Enter,
 * Space), not on focus, so callers whose panels load or remember the choice don't pay for every tab
 * the arrow keys pass. The selected tab is scrolled into view (only the row scrolls).
 */
const TabList = ({
  tabs, selected, onSelect, label, idPrefix, className = '',
}: {
  tabs: TabItem[];
  selected: string;
  onSelect: (id: string) => void;
  /** The tablist's accessible name. */
  label: string;
  /** From useId(): tab ids are `${idPrefix}-tab-${id}`. */
  idPrefix: string;
  className?: string;
}) => {
  const refs = useRef(new Map<string, HTMLButtonElement>());

  useEffect(() => {
    refs.current.get(selected)?.scrollIntoView({ block: 'nearest', inline: 'nearest', container: 'nearest' } as ScrollIntoViewOptions);
  }, [selected]);

  const onKeyDown = (e: KeyboardEvent) => {
    if (supportsFocusgroup || !['ArrowRight', 'ArrowLeft', 'Home', 'End'].includes(e.key)) return;
    const ids = tabs.map((t) => t.id);
    const at = ids.indexOf((document.activeElement as HTMLElement)?.dataset.tab ?? selected);
    const next = e.key === 'Home' ? 0 : e.key === 'End' ? ids.length - 1
      : (at + (e.key === 'ArrowRight' ? 1 : -1) + ids.length) % ids.length;
    e.preventDefault();
    refs.current.get(ids[next])?.focus();
  };

  const groupProps: Record<string, unknown> = supportsFocusgroup
    ? { focusgroup: 'tablist nomemory' }
    : { focusgroup: 'tablist nomemory', role: 'tablist' };

  return (
    <div className={`lp-tabs ${className}`} aria-label={label} onKeyDown={onKeyDown} {...groupProps}>
      {tabs.map((t) => {
        const active = t.id === selected;
        const Icon = t.icon;
        return (
          <button
            key={t.id}
            ref={(el) => { if (el) refs.current.set(t.id, el); else refs.current.delete(t.id); }}
            type="button"
            id={tabDomId(idPrefix, t.id)}
            data-tab={t.id}
            {...(supportsFocusgroup ? {} : { role: 'tab', tabIndex: active ? 0 : -1 })}
            {...(active ? { focusgroupstart: '' } : {})}
            aria-selected={active}
            onClick={() => onSelect(t.id)}
          >
            {Icon && <Icon size={15} aria-hidden="true" />}
            {t.srPrefix && <span className="sr-only">{t.srPrefix}</span>}
            {t.label}
          </button>
        );
      })}
    </div>
  );
};

export default TabList;
