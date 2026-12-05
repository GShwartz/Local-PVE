import { useCallback, useEffect, useMemo, useRef, useSyncExternalStore } from 'react';
import api from '../../../../api';

/*
 * The user's arrangement of the expanded-row cards (order, widths, minimized cards), shared by
 * every expanded row of one table. Each table has its own arrangement, named by `orderKey` (the
 * preference name): the VM table uses 'expanded-card-order' (the default), the agents table
 * 'agent-card-order'.
 *
 * Saved twice:
 *  - localStorage (`lpve-<orderKey>`), read synchronously (no flash of the default layout) and
 *    kept in step across tabs by the `storage` event;
 *  - the backend (`/user/preferences`, per app username), so the arrangement follows the user
 *    across re-logins, reloads and browsers. On first use per user the server copy wins;
 *    a local copy the server never got (offline, old backend) is pushed up instead.
 *
 * Saved value (same preference key as before widths existed, so old saves still load):
 *  - a plain id array = the order only. Still written while no card has a width or is
 *    minimized, so an untouched arrangement looks exactly as it did;
 *  - otherwise `{ order: [...ids], widths: { id: span }, minimized: [...ids] }`. A span is in
 *    twelfths of the line, one of WIDTH_STEPS; a card without one has its automatic width.
 * Ids the app no longer has are dropped; cards added in a later version (not in the saved list)
 * appear at their default position with their automatic width, so new cards show up without
 * resetting anyone's layout. A reset is saved as [] (all defaults), not deleted, so it also
 * reaches the user's other browsers.
 */
export const DEFAULT_ORDER_KEY = 'expanded-card-order';

/** Card widths, in twelfths of a line: a quarter, a third, half, two thirds, three quarters, full. */
export const GRID_SPANS = 12;
export const WIDTH_STEPS = [3, 4, 6, 8, 9, 12] as const;
/** From this span on a card is "wide" and can be minimized (two thirds of the line or more). */
export const WIDE_SPAN = 8;

export interface CardLayout {
  order: string[];
  /** id -> span (WIDTH_STEPS). Missing: automatic width. */
  widths: Record<string, number>;
  minimized: string[];
}

const currentUser = () => localStorage.getItem('username');

/** Nearest allowed step for a saved number (older or hand-edited values). */
export const snapSpan = (n: number) =>
  WIDTH_STEPS.reduce((best, s) => (Math.abs(s - n) < Math.abs(best - n) ? s : best), WIDTH_STEPS[0] as number);

const isEmptyValue = (v: unknown) =>
  v == null || (Array.isArray(v) && v.length === 0)
  || (typeof v === 'object' && !Array.isArray(v) && Object.keys(v as object).length === 0);

interface LayoutStore {
  subscribe: (fn: () => void) => () => void;
  getSnapshot: () => string | null;
  write: (value: unknown) => void;
  syncFromServer: () => void;
}

const makeStore = (pref: string): LayoutStore => {
  const KEY = `lpve-${pref}`;
  const OWNER_KEY = `${KEY}-user`; // whose arrangement the local copy is
  const DIRTY_KEY = `${KEY}-dirty`; // '1': the server hasn't got the local copy

  const listeners = new Set<() => void>();
  const notify = () => listeners.forEach((fn) => fn());

  const subscribe = (fn: () => void) => {
    listeners.add(fn);
    const onStorage = (e: StorageEvent) => { if (e.key === KEY) fn(); };
    window.addEventListener('storage', onStorage);
    return () => {
      listeners.delete(fn);
      window.removeEventListener('storage', onStorage);
    };
  };

  const getSnapshot = () => localStorage.getItem(KEY);

  const readLocal = (): unknown => {
    try { return JSON.parse(localStorage.getItem(KEY) ?? '[]'); } catch { return []; }
  };

  const writeLocal = (value: unknown, owner: string | null) => {
    if (!isEmptyValue(value)) localStorage.setItem(KEY, JSON.stringify(value));
    else localStorage.removeItem(KEY);
    if (owner && localStorage.getItem(OWNER_KEY) !== owner) {
      localStorage.setItem(OWNER_KEY, owner);
      localStorage.removeItem(DIRTY_KEY); // a pending upload belonged to the previous user
    }
    notify();
  };

  const push = (user: string, value: unknown) => {
    localStorage.setItem(DIRTY_KEY, '1');
    api.put(`/user/preferences/${pref}`, { value: isEmptyValue(value) ? [] : value }, { params: { username: user } })
      .then(() => { if (currentUser() === user) localStorage.removeItem(DIRTY_KEY); })
      .catch(() => { /* kept locally and marked dirty: pushed again at the next sync */ });
  };

  const write = (value: unknown) => {
    const user = currentUser();
    writeLocal(value, user);
    if (user) push(user, value);
  };

  /** User whose server copy is loaded (or loading); null after a failed load, to retry. */
  let syncedFor: string | null = null;

  const syncFromServer = () => {
    const user = currentUser();
    if (!user || syncedFor === user) return;
    syncedFor = user;
    api.get<Record<string, unknown>>('/user/preferences', { params: { username: user } })
      .then(({ data }) => {
        if (currentUser() !== user) return;
        const owner = localStorage.getItem(OWNER_KEY);
        const mine = owner === null || owner === user; // null: saved before the server copy existed
        const local = localStorage.getItem(KEY);
        const server = data?.[pref];
        if (mine && localStorage.getItem(DIRTY_KEY) === '1') { push(user, readLocal()); return; }
        if (server === undefined) {
          // Nothing on the server yet: upload this browser's arrangement if it is the user's
          // own, otherwise drop the previous user's.
          if (mine && local) { localStorage.setItem(OWNER_KEY, user); push(user, readLocal()); }
          else if (!mine) writeLocal(null, user);
          return;
        }
        const serverRaw = isEmptyValue(server) ? 'null' : JSON.stringify(server);
        if (serverRaw !== (local ?? 'null') || owner !== user) writeLocal(server, user);
      })
      .catch(() => { if (syncedFor === user) syncedFor = null; });
  };

  return { subscribe, getSnapshot, write, syncFromServer };
};

const stores = new Map<string, LayoutStore>();
const storeFor = (pref: string) => {
  let s = stores.get(pref);
  if (!s) { s = makeStore(pref); stores.set(pref, s); }
  return s;
};

/** Saved order merged with the defaults (see the comment above). */
export const mergeOrder = (saved: unknown, defaults: string[]): string[] => {
  const known = new Set(defaults);
  const list = Array.isArray(saved) ? saved.filter((x): x is string => typeof x === 'string' && known.has(x)) : [];
  const out = [...new Set(list)];
  defaults.forEach((id, i) => {
    if (!out.includes(id)) out.splice(Math.min(i, out.length), 0, id);
  });
  return out;
};

/** A saved value (plain id array or layout object) merged with the defaults. */
export const mergeLayout = (saved: unknown, defaults: string[]): CardLayout => {
  if (Array.isArray(saved) || !saved || typeof saved !== 'object') {
    return { order: mergeOrder(saved, defaults), widths: {}, minimized: [] };
  }
  const known = new Set(defaults);
  const s = saved as { order?: unknown; widths?: unknown; minimized?: unknown };
  const widths: Record<string, number> = {};
  if (s.widths && typeof s.widths === 'object' && !Array.isArray(s.widths)) {
    Object.entries(s.widths as Record<string, unknown>).forEach(([id, v]) => {
      if (known.has(id) && typeof v === 'number' && Number.isFinite(v)) widths[id] = snapSpan(v);
    });
  }
  const minimized = Array.isArray(s.minimized)
    ? [...new Set(s.minimized.filter((x): x is string => typeof x === 'string' && known.has(x)))]
    : [];
  return { order: mergeOrder(s.order, defaults), widths, minimized };
};

/** What gets saved: the plain order while nothing else is set (the format before widths). */
export const serializeLayout = (l: CardLayout): unknown =>
  (Object.keys(l.widths).length || l.minimized.length
    ? { order: l.order, widths: l.widths, minimized: l.minimized }
    : l.order);

const parse = (raw: string | null): unknown => {
  try { return raw ? JSON.parse(raw) : null; } catch { return null; }
};

export const useCardLayout = (defaults: string[], orderKey: string = DEFAULT_ORDER_KEY) => {
  const store = storeFor(orderKey);
  const raw = useSyncExternalStore(store.subscribe, store.getSnapshot);
  useEffect(store.syncFromServer, [store]);
  const defaultsKey = defaults.join('|');
  const defaultsRef = useRef(defaults);
  defaultsRef.current = defaults;

  const layout = useMemo(
    () => mergeLayout(parse(raw), defaults),
    [raw, defaultsKey], // eslint-disable-line react-hooks/exhaustive-deps
  );

  /** Change the arrangement from its latest saved state (not a render's possibly stale copy). */
  const update = useCallback((fn: (l: CardLayout) => CardLayout) => {
    const now = mergeLayout(parse(store.getSnapshot()), defaultsRef.current);
    store.write(serializeLayout(fn(now)));
  }, [store]);
  const resetLayout = useCallback(() => store.write(null), [store]);

  const orderIsDefault = layout.order.join('|') === defaultsKey;
  const isDefault = orderIsDefault && !Object.keys(layout.widths).length && !layout.minimized.length;
  return { layout, update, resetLayout, isDefault, orderIsDefault };
};

/** The order alone (kept for callers from before widths existed); writing it keeps the widths. */
export const useCardOrder = (defaults: string[], orderKey: string = DEFAULT_ORDER_KEY) => {
  const { layout, update, resetLayout, orderIsDefault } = useCardLayout(defaults, orderKey);
  const setOrder = useCallback((ids: string[]) => update((l) => ({ ...l, order: ids })), [update]);
  return { order: layout.order, setOrder, resetOrder: resetLayout, isDefault: orderIsDefault };
};
