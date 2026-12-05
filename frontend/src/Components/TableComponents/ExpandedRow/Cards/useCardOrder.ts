import { useCallback, useEffect, useMemo, useSyncExternalStore } from 'react';
import api from '../../../../api';

/*
 * The user's order of the expanded-row cards, shared by every expanded row of one table.
 * Each table has its own order, named by `orderKey` (the preference name): the VM table uses
 * 'expanded-card-order' (the default), the agents table 'agent-card-order'.
 *
 * Saved twice:
 *  - localStorage (`lpve-<orderKey>`), read synchronously (no flash of the default order) and
 *    kept in step across tabs by the `storage` event;
 *  - the backend (`/user/preferences`, per app username), so the order follows the user
 *    across re-logins, reloads and browsers. On first use per user the server copy wins;
 *    a local order the server never got (offline, old backend) is pushed up instead.
 *
 * Only ids are stored. Ids the app no longer has are dropped; cards added in a later version
 * (not in the saved list) appear at their default position, so new cards show up without
 * resetting anyone's layout. A reset is saved as [] (all defaults), not deleted, so it also
 * reaches the user's other browsers.
 */
export const DEFAULT_ORDER_KEY = 'expanded-card-order';

const currentUser = () => localStorage.getItem('username');

interface OrderStore {
  subscribe: (fn: () => void) => () => void;
  getSnapshot: () => string | null;
  write: (ids: string[] | null) => void;
  syncFromServer: () => void;
}

const makeStore = (pref: string): OrderStore => {
  const KEY = `lpve-${pref}`;
  const OWNER_KEY = `${KEY}-user`; // whose order the local copy is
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

  const readLocal = (): string[] => {
    try {
      const v: unknown = JSON.parse(localStorage.getItem(KEY) ?? '[]');
      return Array.isArray(v) ? v.filter((x): x is string => typeof x === 'string') : [];
    } catch { return []; }
  };

  const writeLocal = (ids: string[] | null, owner: string | null) => {
    if (ids && ids.length) localStorage.setItem(KEY, JSON.stringify(ids));
    else localStorage.removeItem(KEY);
    if (owner && localStorage.getItem(OWNER_KEY) !== owner) {
      localStorage.setItem(OWNER_KEY, owner);
      localStorage.removeItem(DIRTY_KEY); // a pending upload belonged to the previous user
    }
    notify();
  };

  const push = (user: string, ids: string[]) => {
    localStorage.setItem(DIRTY_KEY, '1');
    api.put(`/user/preferences/${pref}`, { value: ids }, { params: { username: user } })
      .then(() => { if (currentUser() === user) localStorage.removeItem(DIRTY_KEY); })
      .catch(() => { /* kept locally and marked dirty: pushed again at the next sync */ });
  };

  const write = (ids: string[] | null) => {
    const user = currentUser();
    writeLocal(ids, user);
    if (user) push(user, ids ?? []);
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
          // Nothing on the server yet: upload this browser's order if it is the user's own,
          // otherwise drop the previous user's.
          if (mine && local) { localStorage.setItem(OWNER_KEY, user); push(user, readLocal()); }
          else if (!mine) writeLocal(null, user);
          return;
        }
        const ids = Array.isArray(server) ? server.filter((x): x is string => typeof x === 'string') : [];
        if (JSON.stringify(ids.length ? ids : null) !== (local ?? 'null') || owner !== user) writeLocal(ids, user);
      })
      .catch(() => { if (syncedFor === user) syncedFor = null; });
  };

  return { subscribe, getSnapshot, write, syncFromServer };
};

const stores = new Map<string, OrderStore>();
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

export const useCardOrder = (defaults: string[], orderKey: string = DEFAULT_ORDER_KEY) => {
  const store = storeFor(orderKey);
  const raw = useSyncExternalStore(store.subscribe, store.getSnapshot);
  useEffect(store.syncFromServer, [store]);
  const defaultsKey = defaults.join('|');
  const order = useMemo(() => {
    let saved: unknown = null;
    try { saved = raw ? JSON.parse(raw) : null; } catch { saved = null; }
    return mergeOrder(saved, defaults);
  }, [raw, defaultsKey]); // eslint-disable-line react-hooks/exhaustive-deps

  const setOrder = useCallback((ids: string[]) => store.write(ids), [store]);
  const resetOrder = useCallback(() => store.write(null), [store]);
  const isDefault = order.join('|') === defaultsKey;
  return { order, setOrder, resetOrder, isDefault };
};
