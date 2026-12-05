import {
  useCallback, useEffect, useId, useLayoutEffect, useRef, useState,
  type CSSProperties, type KeyboardEvent as ReactKeyboardEvent, type PointerEvent as ReactPointerEvent, type ReactNode,
} from 'react';
import { flushSync } from 'react-dom';
import {
  ArrowDown, ArrowLeft, ArrowRight, ChevronDown, ChevronsLeft, ChevronsRight,
  FoldHorizontal, GripHorizontal, Minus, RectangleHorizontal, RotateCcw, UnfoldHorizontal,
} from 'lucide-react';
import PopupMenu, { type PopupMenuItem } from '../../ActionButtons/PopupMenu';
import styles from '../../../../CSS/ExpandedArea.module.css';
import { GRID_SPANS, WIDE_SPAN, WIDTH_STEPS, useCardLayout, type CardLayout } from './useCardOrder';

export interface ExpandedCard {
  id: string;
  title: string;
  /** Takes a whole line by default (Firewall: its rules table needs the room). The user may
   *  still narrow it. */
  fullWidth?: boolean;
  /** false: not shown now; it keeps its place in the saved order. */
  visible?: boolean;
  /** Narrowest usable width in px (default 280). Width steps that would be narrower are skipped;
   *  a card never gets narrower than this (or the line, if the line is narrower). */
  minWidth?: number;
  content: ReactNode;
}

/*
 * The expanded row's cards.
 *
 * Height: the area is as tall as its first line of cards (what the row showed before the
 * Firewall card existed); further lines scroll vertically inside it. Capped at the old tallest
 * card (600 px content + padding + border) for when a tall full-width card comes first.
 * Recomputed whenever a card changes size (ResizeObserver), so a resize or a minimize re-fits it.
 *
 * Arrangement: the user's, from useCardLayout (shared by all rows of the table, saved per user).
 *  - Order: each card has a grip at its top: drag it to move the card (the other cards make room
 *    as it passes over them, and a dashed slot shows where it will land; the saved order changes
 *    on release), or click it for a menu of moves, which is also the keyboard path.
 *  - Width: a handle on each card's right edge (a slider: drag it, or arrow keys / Home / End
 *    when focused; double-click = automatic). Widths snap to twelfths of the line (WIDTH_STEPS:
 *    a quarter, a third, half, two thirds, three quarters, full); steps narrower than the card's
 *    minimum are skipped. Cards sit in a wrapping flex line, so a card too wide for what is left
 *    of its line moves down to the next one. A card without a saved width keeps the automatic
 *    width it had before (shares its line with the other automatic cards; `fullWidth`: a line).
 *    The grip menu has Wider / Narrower / Automatic width too.
 *  - Minimize: only wide cards (two thirds of the line or more, incl. automatic `fullWidth`
 *    cards) get a minimize toggle; a minimized card shows its title only. A minimized card made
 *    narrower than wide is expanded again (a narrow card has no toggle to bring it back).
 *  - "Reset layout" in the grip menu restores the default order, widths and minimized state.
 * Changes are animated (FLIP, off under reduced motion) and announced once in a polite live
 * region. Cards keep their state when they move, resize or minimize: React re-orders the keyed
 * nodes instead of re-creating them, and a minimized card's content stays mounted (hidden).
 */
const MAX_ROW_PX = 642;
const DRAG_THRESHOLD_PX = 5;
const RESIZE_THRESHOLD_PX = 4;
const MIN_CARD_PX = 280;
const reducedMotion = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches;
const clamp = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v));

const WIDTH_NAMES: Record<number, string> = {
  3: 'a quarter', 4: 'a third', 6: 'half', 8: 'two thirds', 9: 'three quarters', 12: 'full',
};
const WIDTH_LABELS: Record<number, string> = {
  3: 'Quarter', 4: 'Third', 6: 'Half', 8: 'Two thirds', 9: 'Three quarters', 12: 'Full',
};
/** For sentences ("width: a third"). */
const widthName = (span: number) => WIDTH_NAMES[span] ?? `${Math.round((span / GRID_SPANS) * 100)}%`;
/** Short label ("Third"): the slider value and the badge while dragging. */
const widthLabel = (span: number) => WIDTH_LABELS[span] ?? widthName(span);
const nearestStep = (spanF: number, steps: readonly number[]) =>
  steps.reduce((best, s) => (Math.abs(s - spanF) < Math.abs(best - spanF) ? s : best), steps[0]);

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

interface Resize {
  id: string;
  pointerId: number;
  handle: HTMLElement;
  startX: number;
  startW: number;
  /** The card's top at the start, to tell whether it changed lines. */
  startTop: number;
  line: number;
  gap: number;
  steps: number[];
  /** Span shown now (the preview), and the saved one when the resize started. */
  span: number | null;
  saved: number | null;
  active: boolean;
  cleanup: () => void;
}

const ExpandedCards = ({ cards, label, orderKey }: {
  cards: ExpandedCard[];
  label: string;
  /** Names this table's saved card arrangement (useCardLayout); the VM table's when omitted. */
  orderKey?: string;
}) => {
  const byId = new Map(cards.map((c) => [c.id, c]));
  const { layout, update, resetLayout, isDefault } = useCardLayout(cards.map((c) => c.id), orderKey);
  const { order } = layout;
  const visible = order.filter((id) => byId.get(id) && byId.get(id)!.visible !== false);
  const visibleKey = visible.join('|');

  const containerRef = useRef<HTMLDivElement>(null);
  const slotRef = useRef<HTMLDivElement>(null);
  const measureRef = useRef<() => void>(() => {});
  const cardEls = useRef(new Map<string, HTMLDivElement>());
  const handleEls = useRef(new Map<string, HTMLButtonElement>());
  const drag = useRef<Drag | null>(null);
  const resize = useRef<Resize | null>(null);
  const suppressClick = useRef(false);
  const statusTimer = useRef<number>();
  const [status, setStatus] = useState('');
  const [below, setBelow] = useState<string[]>([]);
  /** Width of a line (the area's content box) and the gap between cards, in px. */
  const [line, setLine] = useState({ w: 0, gap: 24 });
  /** Each card's rendered width in spans (for automatic cards' slider value). */
  const [rendered, setRendered] = useState<Record<string, number>>({});
  /** The width shown while the resize handle is dragged (saved on release). */
  const [preview, setPreview] = useState<{ id: string; span: number } | null>(null);

  /** Span a card is shown at: the drag preview, else its saved width; undefined = automatic. */
  const spanOf = (id: string): number | undefined =>
    (preview?.id === id ? preview.span : layout.widths[id]);
  /** Effective span for "is it wide": automatic full-width cards count as full. */
  const effSpan = (card: ExpandedCard, l: CardLayout = layout) =>
    l.widths[card.id] ?? (card.fullWidth ? GRID_SPANS : 0);
  const isWide = (card: ExpandedCard) => effSpan(card) >= WIDE_SPAN;

  /** Width steps this card can take on the current line (too-narrow ones skipped). */
  const stepsFor = (card: ExpandedCard, l = line): number[] => {
    if (!l.w) return [...WIDTH_STEPS];
    const minPx = Math.min(card.minWidth ?? MIN_CARD_PX, l.w);
    return WIDTH_STEPS.filter((s) => s === GRID_SPANS || (s / GRID_SPANS) * (l.w + l.gap) - l.gap >= minPx - 0.5);
  };

  // Latest render's values for native listeners and callbacks created earlier.
  const latest = useRef({ visible, order, byId, layout, line, rendered });
  latest.current = { visible, order, byId, layout, line, rendered };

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
      // Frozen while a card is lifted or resized: the live re-flow would make the area jump.
      if (drag.current?.active || resize.current?.active) return;
      const cs = getComputedStyle(c);
      const lineW = c.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight);
      const gap = parseFloat(cs.columnGap) || 0;
      setLine((prev) => (Math.abs(prev.w - lineW) < 0.5 && prev.gap === gap ? prev : { w: lineW, gap }));
      const els = latest.current.visible.map((id) => cardEls.current.get(id)).filter(Boolean) as HTMLDivElement[];
      if (!els.length) return;
      const spans: Record<string, number> = {};
      cardEls.current.forEach((el, id) => {
        spans[id] = Math.round(((el.offsetWidth + gap) / (lineW + gap)) * GRID_SPANS * 10) / 10;
      });
      setRendered((prev) => (JSON.stringify(prev) === JSON.stringify(spans) ? prev : spans));
      const top = Math.min(...els.map((e) => e.offsetTop));
      const first = Math.max(...els.filter((e) => Math.abs(e.offsetTop - top) < 2).map((e) => e.offsetHeight));
      const h = Math.ceil(Math.min(first, MAX_ROW_PX) + parseFloat(cs.paddingTop) + parseFloat(cs.paddingBottom));
      if (c.style.maxHeight !== `${h}px`) c.style.maxHeight = `${h}px`;
      updateBelow();
    };
    measureRef.current = measure;
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(c);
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

  /** Re-arrange with FLIP. `before` defaults to the boxes now (a drop passes the boxes it had
   *  while the card was still lifted). */
  const applyLayout = (change: () => void, focusId: string | null, before = captureRects()) => {
    stopAnimations();
    flushSync(change);
    if (focusId) cardEls.current.get(focusId)?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
    flip(before);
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
    applyLayout(() => update((l) => ({ ...l, order: full })), id, before);
    // React re-inserts moved nodes, which drops focus inside them: put it back on the grip.
    handleEls.current.get(id)?.focus({ preventScroll: true });
    announce(`${cardsById.get(id)?.title} card moved to position ${target + 1} of ${rest.length}.`);
    return true;
  };

  const reset = (focusId: string) => {
    applyLayout(resetLayout, focusId);
    handleEls.current.get(focusId)?.focus({ preventScroll: true });
    announce('Card layout reset: default order and widths.');
  };

  // ── Width ───────────────────────────────────────────────────────────────────

  /** "It moved down/up a line" for the announcement, from the card's top before and after. */
  const lineMove = (id: string, topBefore: number | undefined) => {
    const el = cardEls.current.get(id);
    if (!el || topBefore === undefined) return '';
    if (el.offsetTop > topBefore + 1) return ' It moved down to the next line.';
    if (el.offsetTop < topBefore - 1) return ' It moved up a line.';
    return '';
  };

  /** Save a width (null: automatic). A minimized card that is no longer wide is expanded. */
  const setWidth = (id: string, span: number | null, opts: { before?: Map<string, DOMRect>; topBefore?: number } = {}) => {
    const card = latest.current.byId.get(id);
    if (!card) return;
    const topBefore = opts.topBefore ?? cardEls.current.get(id)?.offsetTop;
    let expanded = false;
    applyLayout(() => {
      setPreview(null);
      update((l) => {
        const widths = { ...l.widths };
        if (span === null) delete widths[id]; else widths[id] = span;
        let { minimized } = l;
        if (minimized.includes(id) && effSpan(card, { ...l, widths }) < WIDE_SPAN) {
          minimized = minimized.filter((x) => x !== id);
          expanded = true;
        }
        return { ...l, widths, minimized };
      });
    }, id, opts.before);
    const what = span === null ? 'automatic' : widthName(span);
    announce(`${card.title} card width: ${what}.${lineMove(id, topBefore)}${expanded ? ' It is no longer minimized.' : ''}`);
  };

  /** The step a keyboard / menu change goes to: `dir` -1 narrower, 1 wider; 'min' / 'max'.
   *  `live`: measure an automatic card now (event handlers), else use the last measurement
   *  (render). */
  const stepTo = (id: string, dir: -1 | 1 | 'min' | 'max', live = true): number | null => {
    const card = latest.current.byId.get(id);
    if (!card) return null;
    const steps = stepsFor(card, latest.current.line);
    const saved = latest.current.layout.widths[id];
    // Where the card is now, in spans: its saved step (never below its narrowest allowed one),
    // or for an automatic card the width it is rendered at.
    const el = live ? cardEls.current.get(id) : undefined;
    const { w, gap } = latest.current.line;
    const measured = el && w ? ((el.offsetWidth + gap) / (w + gap)) * GRID_SPANS : latest.current.rendered[id];
    const now = saved !== undefined ? Math.max(saved, steps[0]) : (measured ?? (card.fullWidth ? GRID_SPANS : 4));
    let next: number | undefined;
    if (dir === 'min') next = steps[0];
    else if (dir === 'max') next = GRID_SPANS;
    else if (dir === 1) next = steps.find((s) => s > now + 0.25);
    else next = [...steps].reverse().find((s) => s < now - 0.25);
    if (next === undefined || next === saved) return null;
    return next;
  };

  const onHandleKeyDown = (id: string, e: ReactKeyboardEvent<HTMLElement>) => {
    const dir = ({
      ArrowRight: 1, ArrowUp: 1, PageUp: 1, ArrowLeft: -1, ArrowDown: -1, PageDown: -1, Home: 'min', End: 'max',
    } as const)[e.key as 'Home'];
    if (dir === undefined) return;
    e.preventDefault();
    const next = stepTo(id, dir);
    if (next !== null) setWidth(id, next);
  };

  function endResize(commit: boolean) {
    const r = resize.current;
    if (!r) return;
    resize.current = null;
    r.cleanup();
    if (r.handle.hasPointerCapture(r.pointerId)) r.handle.releasePointerCapture(r.pointerId);
    if (!r.active) return; // a click (or the first click of a double-click)
    document.documentElement.classList.remove('lp-card-resizing');
    delete r.handle.dataset.active;
    if (commit && r.span !== null && r.span !== r.saved) {
      // The preview already shows the new width: save it without another animation.
      setWidth(r.id, r.span, { before: new Map(), topBefore: r.startTop });
    } else {
      applyLayout(() => setPreview(null), null);
      if (!commit) announce(`Resize cancelled. ${latest.current.byId.get(r.id)?.title} card keeps its width.`);
    }
    measureRef.current();
  }

  const onHandlePointerDown = (id: string, e: ReactPointerEvent<HTMLElement>) => {
    if (e.button !== 0 || resize.current || drag.current) return;
    const card = latest.current.byId.get(id);
    const el = cardEls.current.get(id);
    const { w, gap } = latest.current.line;
    if (!card || !el || !w) return;
    const handle = e.currentTarget;
    e.preventDefault(); // no text selection; focus is set by hand
    handle.focus({ preventScroll: true });
    const onMove = (ev: PointerEvent) => {
      const r = resize.current;
      if (!r || ev.pointerId !== r.pointerId) return;
      const dx = ev.clientX - r.startX;
      if (!r.active) {
        if (Math.abs(dx) < RESIZE_THRESHOLD_PX) return;
        r.active = true;
        r.handle.dataset.active = '';
        document.documentElement.classList.add('lp-card-resizing');
      }
      // From the width at the start, not the card's current box: the card may have wrapped
      // onto another line since.
      const spanF = ((r.startW + dx + r.gap) / (r.line + r.gap)) * GRID_SPANS;
      const next = nearestStep(spanF, r.steps);
      if (next === r.span) return;
      r.span = next;
      applyLayout(() => setPreview({ id: r.id, span: next }), null);
    };
    const onUp = (ev: PointerEvent) => { if (ev.pointerId === resize.current?.pointerId) endResize(true); };
    const onCancel = (ev: PointerEvent) => { if (ev.pointerId === resize.current?.pointerId) endResize(false); };
    const onKey = (ev: KeyboardEvent) => {
      if (ev.key === 'Escape' && resize.current?.active) { ev.preventDefault(); ev.stopPropagation(); endResize(false); }
    };
    handle.addEventListener('pointermove', onMove);
    handle.addEventListener('pointerup', onUp);
    handle.addEventListener('pointercancel', onCancel);
    handle.addEventListener('lostpointercapture', onCancel);
    document.addEventListener('keydown', onKey, true);
    const saved = latest.current.layout.widths[id] ?? null;
    resize.current = {
      id, pointerId: e.pointerId, handle, startX: e.clientX, startW: el.offsetWidth, startTop: el.offsetTop, line: w, gap,
      steps: stepsFor(card, latest.current.line), span: saved, saved, active: false,
      cleanup: () => {
        handle.removeEventListener('pointermove', onMove);
        handle.removeEventListener('pointerup', onUp);
        handle.removeEventListener('pointercancel', onCancel);
        handle.removeEventListener('lostpointercapture', onCancel);
        document.removeEventListener('keydown', onKey, true);
      },
    };
    handle.setPointerCapture(e.pointerId);
  };

  // ── Minimize ────────────────────────────────────────────────────────────────

  const toggleMinimized = (id: string) => {
    const card = latest.current.byId.get(id);
    if (!card) return;
    const willMinimize = !latest.current.layout.minimized.includes(id);
    applyLayout(() => update((l) => ({
      ...l,
      minimized: willMinimize ? [...l.minimized.filter((x) => x !== id), id] : l.minimized.filter((x) => x !== id),
    })), id);
    announce(`${card.title} card ${willMinimize ? 'minimized' : 'expanded'}.`);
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
    if (e.button !== 0 || drag.current || resize.current || latest.current.visible.length < 2) return;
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

  // A drag or resize still running when the area unmounts (row collapsed, page change).
  useEffect(() => () => {
    const d = drag.current;
    if (d) {
      drag.current = null;
      d.cleanup();
      cancelAnimationFrame(d.raf);
      document.documentElement.classList.remove('lp-card-dragging');
    }
    const r = resize.current;
    if (r) {
      resize.current = null;
      r.cleanup();
      document.documentElement.classList.remove('lp-card-resizing');
    }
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
        {visible.map((id, i) => {
          const card = byId.get(id)!;
          const steps = stepsFor(card);
          const span = spanOf(id);
          const wide = isWide(card);
          return (
            <CardFrame
              key={id}
              card={card}
              index={i}
              count={visible.length}
              isDefault={isDefault}
              span={span}
              renderedSpan={rendered[id]}
              steps={steps}
              wide={wide}
              minimized={wide && layout.minimized.includes(id)}
              resizing={preview?.id === id}
              wider={stepTo(id, 1, false)}
              narrower={stepTo(id, -1, false)}
              api={api}
              suppressClick={suppressClick}
              registerCard={(el) => { if (el) cardEls.current.set(id, el); else cardEls.current.delete(id); }}
              registerHandle={(el) => { if (el) handleEls.current.set(id, el); else handleEls.current.delete(id); }}
              onMove={(to) => moveCard(id, to)}
              onReset={() => reset(id)}
              onSetWidth={(s) => setWidth(id, s)}
              onHandleKeyDown={(e) => onHandleKeyDown(id, e)}
              onHandlePointerDown={(e) => onHandlePointerDown(id, e)}
              onToggleMinimized={() => toggleMinimized(id)}
            />
          );
        })}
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

/**
 * One card: the grip (drag it, or click it for the move / width menu), the width handle on its
 * right edge, the minimize toggle (wide cards only) and the card's own content.
 */
const CardFrame = ({
  card, index, count, isDefault, span, renderedSpan, steps, wide, minimized, resizing, wider, narrower,
  api, suppressClick, registerCard, registerHandle, onMove, onReset, onSetWidth,
  onHandleKeyDown, onHandlePointerDown, onToggleMinimized,
}: {
  card: ExpandedCard;
  index: number;
  count: number;
  isDefault: boolean;
  /** Saved (or previewed) width in spans; undefined = automatic. */
  span: number | undefined;
  /** Width it is rendered at, in spans (measured). */
  renderedSpan: number | undefined;
  /** Width steps it can take on this line. */
  steps: number[];
  wide: boolean;
  minimized: boolean;
  resizing: boolean;
  /** Where Wider / Narrower would go (null: nowhere). */
  wider: number | null;
  narrower: number | null;
  api: React.MutableRefObject<{ onGripPointerDown: (id: string, h: HTMLButtonElement, e: PointerEvent) => void }>;
  suppressClick: React.MutableRefObject<boolean>;
  registerCard: (el: HTMLDivElement | null) => void;
  registerHandle: (el: HTMLButtonElement | null) => void;
  onMove: (index: number) => void;
  onReset: () => void;
  onSetWidth: (span: number | null) => void;
  onHandleKeyDown: (e: ReactKeyboardEvent<HTMLElement>) => void;
  onHandlePointerDown: (e: ReactPointerEvent<HTMLElement>) => void;
  onToggleMinimized: () => void;
}) => {
  const gripRef = useRef<HTMLButtonElement>(null);
  const bodyId = `lp-card-body-${useId().replace(/[^a-zA-Z0-9_-]/g, '')}`;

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
  const resizable = steps.length > 1;
  const items: PopupMenuItem[] = [
    { key: 'earlier', label: 'Move earlier', icon: ArrowLeft, disabled: first, onSelect: () => onMove(index - 1) },
    { key: 'later', label: 'Move later', icon: ArrowRight, disabled: last, onSelect: () => onMove(index + 1) },
    { key: 'first', label: 'Move to first', icon: ChevronsLeft, disabled: first, onSelect: () => onMove(0) },
    { key: 'last', label: 'Move to last', icon: ChevronsRight, disabled: last, onSelect: () => onMove(count - 1) },
  ];
  if (resizable) {
    items.push(
      {
        key: 'wider', label: wider ? `Wider (${widthName(wider)})` : 'Wider', icon: UnfoldHorizontal,
        disabled: wider === null, onSelect: () => wider && onSetWidth(wider),
      },
      {
        key: 'narrower', label: narrower ? `Narrower (${widthName(narrower)})` : 'Narrower', icon: FoldHorizontal,
        disabled: narrower === null, onSelect: () => narrower && onSetWidth(narrower),
      },
    );
  }
  items.push(
    { key: 'auto', label: 'Automatic width', icon: RectangleHorizontal, disabled: span === undefined || resizing, onSelect: () => onSetWidth(null) },
    { key: 'reset', label: 'Reset layout', icon: RotateCcw, disabled: isDefault, onSelect: onReset },
  );

  // The width slider's value: the saved step, or for an automatic card the width it renders at.
  const pct = (s: number) => Math.round((s / GRID_SPANS) * 100);
  const autoNear = renderedSpan !== undefined ? nearestStep(renderedSpan, WIDTH_STEPS) : (card.fullWidth ? GRID_SPANS : 4);
  const valueText = span !== undefined
    ? `${widthLabel(span)} width`
    : `Automatic width, about ${widthName(autoNear)}`;
  const valueNow = span !== undefined ? pct(span) : clamp(pct(renderedSpan ?? autoNear), 0, 100);

  const style = {
    ...(span !== undefined ? { '--card-span': span } : {}),
    ...(card.minWidth ? { '--card-min': `${card.minWidth}px` } : {}),
  } as CSSProperties;

  return (
    <div
      ref={registerCard}
      role="group"
      aria-label={`${card.title} card`}
      data-card={card.id}
      data-span={span}
      data-minimized={minimized ? '' : undefined}
      style={style}
      className={`${styles.column} ${styles.card} ${card.fullWidth ? styles.fullRow : ''}`}
    >
      <PopupMenu
        items={items}
        triggerRef={gripRef}
        triggerLabel={`Move or resize ${card.title} card (position ${index + 1} of ${count})`}
        triggerTitle="Drag to move this card, or click for options"
        triggerDisabled={count < 2 && !resizable && span === undefined && isDefault}
        triggerClassName={styles.grip}
        wrapperClassName={styles.gripWrap}
      >
        <GripHorizontal size={16} aria-hidden="true" />
      </PopupMenu>

      {wide && (
        <button
          type="button"
          className={styles.minToggle}
          aria-expanded={!minimized}
          aria-controls={bodyId}
          aria-label={`${card.title} card contents`}
          title={minimized ? 'Expand this card' : 'Minimize this card'}
          onClick={onToggleMinimized}
        >
          {minimized
            ? <ChevronDown size={15} aria-hidden="true" />
            : <Minus size={15} aria-hidden="true" />}
        </button>
      )}

      {minimized && (
        <div className={styles.miniHeader}>
          <h5 className={styles.cardTitle}>{card.title}</h5>
        </div>
      )}
      <div id={bodyId} className={styles.cardBody} hidden={minimized}>
        {card.content}
      </div>

      {resizable && (
        <div
          role="slider"
          tabIndex={0}
          aria-label={`${card.title} card width`}
          aria-orientation="horizontal"
          aria-valuemin={pct(steps[0])}
          aria-valuemax={100}
          aria-valuenow={valueNow}
          aria-valuetext={valueText}
          title="Drag to resize; arrow keys change the width; double-click for automatic width"
          className={styles.resizeHandle}
          onPointerDown={onHandlePointerDown}
          onKeyDown={onHandleKeyDown}
          onDoubleClick={() => { if (span !== undefined) onSetWidth(null); }}
        >
          {resizing && span !== undefined && (
            <span className={styles.sizeBadge} aria-hidden="true">{widthLabel(span)}</span>
          )}
        </div>
      )}
    </div>
  );
};

export default ExpandedCards;
