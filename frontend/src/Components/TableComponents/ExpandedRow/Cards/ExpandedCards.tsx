import { useCallback, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react';
import { flushSync } from 'react-dom';
import { ArrowDown, ArrowLeft, ArrowRight, ChevronsLeft, ChevronsRight, GripHorizontal, RotateCcw } from 'lucide-react';
import PopupMenu, { type PopupMenuItem } from '../../ActionButtons/PopupMenu';
import styles from '../../../../CSS/ExpandedArea.module.css';
import { useCardOrder } from './useCardOrder';

export interface ExpandedCard {
  id: string;
  title: string;
  /** Takes a whole line (Firewall: its rules table needs the room). */
  fullWidth?: boolean;
  /** false: not shown now; it keeps its place in the saved order. */
  visible?: boolean;
  content: ReactNode;
}

/*
 * The expanded row's cards.
 *
 * Height: the area is as tall as its first line of cards (what the row showed before the
 * Firewall card existed); further lines scroll vertically inside it. Capped at the old tallest
 * card (600 px content + padding + border) for when a tall full-width card comes first.
 *
 * Order: the user's, from useCardOrder (shared by all rows). Each card has a grip at its top:
 * drag it to move the card (the other cards make room as it passes over them, and a dashed slot
 * shows where it will land; the saved order changes on release), or click it for a menu of moves, which is also the keyboard path. Moves are animated (FLIP, off
 * under reduced motion) and announced once in a polite live region. Cards keep their state when
 * they move: React re-orders the keyed nodes instead of re-creating them.
 */
const MAX_ROW_PX = 642;
const DRAG_THRESHOLD_PX = 5;
const reducedMotion = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches;
const clamp = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v));

interface Drag {
  id: string;
  pointerId: number;
  handle: HTMLButtonElement;
  startX: number;
  startY: number;
  /** Grab point inside the card: a fraction of its width (it may change size when it lands
   *  on another line) and px from its top. */
  fx: number;
  gy: number;
  /** Visible ids when the drag started; a change mid-drag (a card shown or hidden) cancels it. */
  baseKey: string;
  /** The order shown while dragging, applied with CSS `order` so no DOM node moves. */
  preview: string[];
  /** Cards just traded places with: ignored until the pointer is over no card (or its own
   *  slot), so cards of different sizes can't swap back and forth under a still pointer. */
  locked: Set<string>;
  x: number;
  y: number;
  active: boolean;
  raf: number;
  lastT: number;
  cleanup: () => void;
}

const ExpandedCards = ({ cards, label, orderKey }: {
  cards: ExpandedCard[];
  label: string;
  /** Names this table's saved card order (useCardOrder); the VM table's when omitted. */
  orderKey?: string;
}) => {
  const byId = new Map(cards.map((c) => [c.id, c]));
  const { order, setOrder, resetOrder, isDefault } = useCardOrder(cards.map((c) => c.id), orderKey);
  const visible = order.filter((id) => byId.get(id) && byId.get(id)!.visible !== false);
  const visibleKey = visible.join('|');

  const containerRef = useRef<HTMLDivElement>(null);
  const slotRef = useRef<HTMLDivElement>(null);
  const measureRef = useRef<() => void>(() => {});
  const cardEls = useRef(new Map<string, HTMLDivElement>());
  const handleEls = useRef(new Map<string, HTMLButtonElement>());
  const drag = useRef<Drag | null>(null);
  const suppressClick = useRef(false);
  const statusTimer = useRef<number>();
  const [status, setStatus] = useState('');
  const [below, setBelow] = useState<string[]>([]);

  // Latest render's values for native listeners and callbacks created earlier.
  const latest = useRef({ visible, order, byId });
  latest.current = { visible, order, byId };

  const announce = useCallback((msg: string) => {
    // Cleared first and set after a pause: a refocused handle is announced too, and would
    // otherwise swallow the message.
    setStatus('');
    window.clearTimeout(statusTimer.current);
    statusTimer.current = window.setTimeout(() => setStatus(msg), 500);
  }, []);
  useEffect(() => () => window.clearTimeout(statusTimer.current), []);

  // ── Height of the first line, and which cards are below the fold ───────────

  const updateBelow = useCallback(() => {
    const c = containerRef.current;
    if (!c) return;
    const fold = c.scrollTop + c.clientHeight - 8;
    const names = latest.current.visible
      .filter((id) => { const el = cardEls.current.get(id); return el && el.offsetTop >= fold; })
      .map((id) => latest.current.byId.get(id)!.title);
    setBelow((prev) => (prev.join('|') === names.join('|') ? prev : names));
  }, []);

  useLayoutEffect(() => {
    const c = containerRef.current;
    if (!c) return;
    const measure = () => {
      // Frozen while a card is lifted: the live re-flow would make the area jump.
      if (drag.current?.active) return;
      const els = latest.current.visible.map((id) => cardEls.current.get(id)).filter(Boolean) as HTMLDivElement[];
      if (!els.length) return;
      const top = Math.min(...els.map((e) => e.offsetTop));
      const line = Math.max(...els.filter((e) => Math.abs(e.offsetTop - top) < 2).map((e) => e.offsetHeight));
      const cs = getComputedStyle(c);
      const h = Math.ceil(Math.min(line, MAX_ROW_PX) + parseFloat(cs.paddingTop) + parseFloat(cs.paddingBottom));
      if (c.style.maxHeight !== `${h}px`) c.style.maxHeight = `${h}px`;
      updateBelow();
    };
    measureRef.current = measure;
    measure();
    const ro = new ResizeObserver(measure);
    cardEls.current.forEach((el) => ro.observe(el));
    return () => ro.disconnect();
  }, [visibleKey, updateBelow]);

  // ── Moving ──────────────────────────────────────────────────────────────────

  /** Every card's box on screen now (mid-animation boxes included). */
  const captureRects = () => {
    const rects = new Map<string, DOMRect>();
    cardEls.current.forEach((el, id) => rects.set(id, el.getBoundingClientRect()));
    return rects;
  };

  const stopAnimations = (skip?: string) =>
    cardEls.current.forEach((el, id) => { if (id !== skip) el.getAnimations().forEach((a) => a.cancel()); });

  /** FLIP: animate each card (but `skip`) from its box in `before` to where it is now. */
  const flip = (before: Map<string, DOMRect>, skip?: string, duration = 280) => {
    if (reducedMotion()) return;
    cardEls.current.forEach((el, id) => {
      const b = before.get(id);
      if (!b || id === skip) return;
      const a = el.getBoundingClientRect();
      const dx = b.left - a.left;
      const dy = b.top - a.top;
      if (Math.abs(dx) < 1 && Math.abs(dy) < 1) return;
      el.animate([{ translate: `${dx}px ${dy}px` }, { translate: '0 0' }],
        { duration, easing: 'cubic-bezier(.2,.8,.2,1)' });
    });
  };

  /** Re-order with FLIP. `before` defaults to the boxes now (a drop passes the boxes it had
   *  while the card was still lifted). */
  const applyOrder = (next: string[], focusId: string, before = captureRects()) => {
    stopAnimations();
    flushSync(() => { if (next.length) setOrder(next); else resetOrder(); });
    cardEls.current.get(focusId)?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
    flip(before);
    // React re-inserts moved nodes, which drops focus inside them: put it back on the grip.
    handleEls.current.get(focusId)?.focus({ preventScroll: true });
  };

  /** Move a card to `index` among the visible cards. Hidden cards keep their saved places. */
  const moveCard = (id: string, index: number, before?: Map<string, DOMRect>): boolean => {
    const { visible: vis, order: all, byId: cardsById } = latest.current;
    const rest = vis.filter((x) => x !== id);
    const target = clamp(index, 0, rest.length);
    if (target === vis.indexOf(id)) return false;
    rest.splice(target, 0, id);
    const full = [...rest];
    all.forEach((x, i) => { if (!rest.includes(x)) full.splice(Math.min(i, full.length), 0, x); });
    applyOrder(full, id, before);
    announce(`${cardsById.get(id)?.title} card moved to position ${target + 1} of ${rest.length}.`);
    return true;
  };

  const reset = (focusId: string) => {
    applyOrder([], focusId);
    announce('Card order reset.');
  };

  // ── Dragging ────────────────────────────────────────────────────────────────
  //
  // While a card is lifted the others re-flow live: the preview order is applied with CSS
  // `order` (no React render, no DOM move, so pointer capture and focus hold), the cards that
  // shift are FLIP-animated, and a dashed slot shows the free space the card will land in.
  // Geometry comes from layout (offsetLeft/Top), which ignores the animations' translate.

  /** The pointer in the scroll area's content coordinates (what offsetLeft/Top use). */
  const contentPoint = (d: Drag, clampToView: boolean) => {
    const c = containerRef.current!;
    const cr = c.getBoundingClientRect();
    const x = clampToView ? clamp(d.x, cr.left + 1, cr.right - 1) : d.x;
    const y = clampToView ? clamp(d.y, cr.top + 1, cr.bottom - 1) : d.y;
    return { x: x - cr.left - c.clientLeft + c.scrollLeft, y: y - cr.top - c.clientTop + c.scrollTop };
  };

  const layoutBox = (id: string) => {
    const el = cardEls.current.get(id);
    return el && { l: el.offsetLeft, t: el.offsetTop, r: el.offsetLeft + el.offsetWidth, b: el.offsetTop + el.offsetHeight };
  };

  /** How far the area can scroll, from layout: the lifted card's translate would add overflow. */
  const layoutMaxScroll = () => {
    const c = containerRef.current!;
    let bottom = 0;
    cardEls.current.forEach((el) => { bottom = Math.max(bottom, el.offsetTop + el.offsetHeight); });
    return Math.max(0, bottom + parseFloat(getComputedStyle(c).paddingBottom) - c.clientHeight);
  };

  /** The dashed slot where the lifted card will land: its own layout box. */
  const placeSlot = (d: Drag | null) => {
    const slot = slotRef.current;
    if (!slot) return;
    const el = d && cardEls.current.get(d.id);
    if (!el) { slot.hidden = true; return; }
    slot.style.left = `${el.offsetLeft}px`;
    slot.style.top = `${el.offsetTop}px`;
    slot.style.width = `${el.offsetWidth}px`;
    slot.style.height = `${el.offsetHeight}px`;
    slot.hidden = false;
  };

  const showPreview = (d: Drag, next: string[]) => {
    const before = captureRects();
    stopAnimations(d.id);
    next.forEach((id, i) => { const el = cardEls.current.get(id); if (el) el.style.order = String(i); });
    d.preview = next;
    flip(before, d.id, 220);
  };

  /** Over another card: the lifted card takes its place, and it moves to the freed one. Past
   *  the last card: the lifted card goes last. Elsewhere (gaps, its own slot): no change. */
  const updatePreview = (d: Drag) => {
    const p = contentPoint(d, true);
    const hit = d.preview.find((id) => {
      if (id === d.id) return false;
      const b = layoutBox(id);
      return !!b && p.x >= b.l && p.x <= b.r && p.y >= b.t && p.y <= b.b;
    });
    if (!hit) {
      d.locked.clear();
      const lastId = d.preview[d.preview.length - 1];
      const last = lastId !== d.id && layoutBox(lastId);
      if (last && (p.y > last.b || (p.y >= last.t && p.x > last.r))) {
        showPreview(d, [...d.preview.filter((x) => x !== d.id), d.id]);
      }
      return;
    }
    if (d.locked.has(hit)) return;
    d.locked.add(hit);
    const next = d.preview.filter((x) => x !== d.id);
    next.splice(d.preview.indexOf(hit), 0, d.id);
    showPreview(d, next);
  };

  const follow = (d: Drag) => {
    if (latest.current.visible.join('|') !== d.baseKey) { endDrag(false); return; }
    updatePreview(d);
    const el = cardEls.current.get(d.id)!;
    const p = contentPoint(d, false);
    // Pointer minus grab point minus the card's (possibly new) slot.
    el.style.translate = `${p.x - d.fx * el.offsetWidth - el.offsetLeft}px ${p.y - d.gy - el.offsetTop}px`;
    placeSlot(d);
  };

  /** Scroll the area while the pointer is near or past its top/bottom edge. */
  const autoScroll = (t: number) => {
    const d = drag.current;
    if (!d || !d.active) return;
    const dt = d.lastT ? Math.min(50, t - d.lastT) : 16;
    d.lastT = t;
    const c = containerRef.current!;
    const r = c.getBoundingClientRect();
    const zone = Math.min(80, r.height / 3);
    let v = 0;
    if (d.y < r.top + zone) v = -(r.top + zone - d.y) / zone;
    else if (d.y > r.bottom - zone) v = (d.y - (r.bottom - zone)) / zone;
    v = clamp(v, -2, 2);
    if (v) {
      const prev = c.scrollTop;
      c.scrollTop = clamp(prev + v * 0.9 * dt, 0, Math.max(prev, layoutMaxScroll()));
      if (c.scrollTop !== prev) follow(d);
    }
    if (drag.current === d) d.raf = requestAnimationFrame(autoScroll);
  };

  function endDrag(commit: boolean) {
    const d = drag.current;
    if (!d) return;
    drag.current = null;
    d.cleanup();
    cancelAnimationFrame(d.raf);
    if (d.handle.hasPointerCapture(d.pointerId)) d.handle.releasePointerCapture(d.pointerId);
    if (!d.active) return; // just a click: the menu opens
    document.documentElement.classList.remove('lp-card-dragging');
    placeSlot(null);
    // Swallow the click that follows the pointerup, so the menu doesn't open after a drag.
    window.setTimeout(() => { suppressClick.current = false; }, 350);

    // Boxes as they look now (the lifted card where it was let go), then back to plain layout.
    const before = captureRects();
    stopAnimations();
    cardEls.current.forEach((el) => { el.style.order = ''; });
    const el = cardEls.current.get(d.id);
    if (el) { el.style.translate = ''; delete el.dataset.lifted; }

    const changed = commit && d.preview.join('|') !== d.baseKey;
    if (changed && moveCard(d.id, d.preview.indexOf(d.id), before)) return;
    flip(before, undefined, 220); // everything glides back to where it was
    measureRef.current();
    if (!commit) {
      const { visible: vis, byId: cardsById } = latest.current;
      announce(`Move cancelled. ${cardsById.get(d.id)?.title} card stays at position ${vis.indexOf(d.id) + 1}.`);
    }
  }

  const onGripPointerDown = (id: string, handle: HTMLButtonElement, e: PointerEvent) => {
    if (e.button !== 0 || drag.current || latest.current.visible.length < 2) return;
    const card = cardEls.current.get(id);
    if (!card) return;
    const onMove = (ev: PointerEvent) => {
      const d = drag.current;
      if (!d || ev.pointerId !== d.pointerId) return;
      d.x = ev.clientX;
      d.y = ev.clientY;
      if (!d.active) {
        if (Math.hypot(d.x - d.startX, d.y - d.startY) < DRAG_THRESHOLD_PX) return;
        d.active = true;
        suppressClick.current = true;
        cardEls.current.get(d.id)!.dataset.lifted = '';
        document.documentElement.classList.add('lp-card-dragging');
        d.raf = requestAnimationFrame(autoScroll);
      }
      follow(d);
    };
    const onUp = (ev: PointerEvent) => { if (ev.pointerId === drag.current?.pointerId) endDrag(true); };
    const onCancel = (ev: PointerEvent) => { if (ev.pointerId === drag.current?.pointerId) endDrag(false); };
    const onKey = (ev: KeyboardEvent) => {
      if (ev.key === 'Escape' && drag.current?.active) { ev.preventDefault(); ev.stopPropagation(); endDrag(false); }
    };
    handle.addEventListener('pointermove', onMove);
    handle.addEventListener('pointerup', onUp);
    handle.addEventListener('pointercancel', onCancel);
    handle.addEventListener('lostpointercapture', onCancel);
    document.addEventListener('keydown', onKey, true);
    const d: Drag = {
      id, pointerId: e.pointerId, handle, startX: e.clientX, startY: e.clientY, fx: 0.5, gy: 0,
      baseKey: latest.current.visible.join('|'), preview: [...latest.current.visible], locked: new Set(),
      x: e.clientX, y: e.clientY, active: false, raf: 0, lastT: 0,
      cleanup: () => {
        handle.removeEventListener('pointermove', onMove);
        handle.removeEventListener('pointerup', onUp);
        handle.removeEventListener('pointercancel', onCancel);
        handle.removeEventListener('lostpointercapture', onCancel);
        document.removeEventListener('keydown', onKey, true);
      },
    };
    const p = contentPoint(d, false);
    d.fx = clamp((p.x - card.offsetLeft) / (card.offsetWidth || 1), 0, 1);
    d.gy = p.y - card.offsetTop;
    drag.current = d;
    handle.setPointerCapture(e.pointerId);
  };

  // A drag still running when the area unmounts (row collapsed, page change).
  useEffect(() => () => {
    const d = drag.current;
    if (!d) return;
    drag.current = null;
    d.cleanup();
    cancelAnimationFrame(d.raf);
    document.documentElement.classList.remove('lp-card-dragging');
  }, []);

  // Callbacks for the frames' native listeners (attached once per frame).
  const api = useRef({ onGripPointerDown });
  api.current = { onGripPointerDown };

  // ── Render ──────────────────────────────────────────────────────────────────

  const scrollToCard = (title: string) => {
    const id = visible.find((v) => byId.get(v)?.title === title);
    const el = id && cardEls.current.get(id);
    const c = containerRef.current;
    if (!el || !c) return;
    c.scrollTo({ top: el.offsetTop - parseFloat(getComputedStyle(c).paddingTop), behavior: reducedMotion() ? 'auto' : 'smooth' });
  };

  return (
    <div className={styles.cardsFrame}>
      <div
        ref={containerRef}
        role="region"
        aria-label={label}
        onScroll={updateBelow}
        className={`${styles.container} ${styles.cardsScroll}`}
      >
        {visible.map((id, i) => (
          <CardFrame
            key={id}
            card={byId.get(id)!}
            index={i}
            count={visible.length}
            isDefault={isDefault}
            api={api}
            suppressClick={suppressClick}
            registerCard={(el) => { if (el) cardEls.current.set(id, el); else cardEls.current.delete(id); }}
            registerHandle={(el) => { if (el) handleEls.current.set(id, el); else handleEls.current.delete(id); }}
            onMove={(to) => moveCard(id, to)}
            onReset={() => reset(id)}
          />
        ))}
        <div ref={slotRef} className={styles.dropSlot} aria-hidden="true" hidden />
        <p role="status" className="sr-only">{status}</p>
      </div>

      {below.length > 0 && (
        <button
          type="button"
          className={styles.moreBelow}
          onClick={() => scrollToCard(below[0])}
          title={`Scroll to ${below.join(', ')}`}
        >
          <ArrowDown size={13} aria-hidden="true" />
          {below[0]}{below.length > 1 ? ` +${below.length - 1}` : ''}
        </button>
      )}
    </div>
  );
};

/** One card: the grip (drag it, or click it for the move menu) and the card's own content. */
const CardFrame = ({
  card, index, count, isDefault, api, suppressClick, registerCard, registerHandle, onMove, onReset,
}: {
  card: ExpandedCard;
  index: number;
  count: number;
  isDefault: boolean;
  api: React.MutableRefObject<{ onGripPointerDown: (id: string, h: HTMLButtonElement, e: PointerEvent) => void }>;
  suppressClick: React.MutableRefObject<boolean>;
  registerCard: (el: HTMLDivElement | null) => void;
  registerHandle: (el: HTMLButtonElement | null) => void;
  onMove: (index: number) => void;
  onReset: () => void;
}) => {
  const gripRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    const h = gripRef.current;
    if (!h) return;
    registerHandle(h);
    const down = (e: PointerEvent) => api.current.onGripPointerDown(card.id, h, e);
    // Capture phase on the grip itself: cancelling here stops the popover command (and the
    // React fallback handler) for the click that ends a drag.
    const click = (e: MouseEvent) => {
      if (suppressClick.current) { e.preventDefault(); e.stopImmediatePropagation(); }
    };
    h.addEventListener('pointerdown', down);
    h.addEventListener('click', click, true);
    return () => {
      h.removeEventListener('pointerdown', down);
      h.removeEventListener('click', click, true);
      registerHandle(null);
    };
  }, [card.id]); // eslint-disable-line react-hooks/exhaustive-deps

  const first = index === 0;
  const last = index === count - 1;
  const items: PopupMenuItem[] = [
    { key: 'earlier', label: 'Move earlier', icon: ArrowLeft, disabled: first, onSelect: () => onMove(index - 1) },
    { key: 'later', label: 'Move later', icon: ArrowRight, disabled: last, onSelect: () => onMove(index + 1) },
    { key: 'first', label: 'Move to first', icon: ChevronsLeft, disabled: first, onSelect: () => onMove(0) },
    { key: 'last', label: 'Move to last', icon: ChevronsRight, disabled: last, onSelect: () => onMove(count - 1) },
    { key: 'reset', label: 'Reset card order', icon: RotateCcw, disabled: isDefault, onSelect: onReset },
  ];

  return (
    <div
      ref={registerCard}
      role="group"
      aria-label={`${card.title} card`}
      data-card={card.id}
      className={`${styles.column} ${styles.card} ${card.fullWidth ? styles.fullRow : ''}`}
    >
      <PopupMenu
        items={items}
        triggerRef={gripRef}
        triggerLabel={`Move ${card.title} card (position ${index + 1} of ${count})`}
        triggerTitle="Drag to move this card, or click for options"
        triggerDisabled={count < 2}
        triggerClassName={styles.grip}
        wrapperClassName={styles.gripWrap}
      >
        <GripHorizontal size={16} aria-hidden="true" />
      </PopupMenu>
      {card.content}
    </div>
  );
};

export default ExpandedCards;
