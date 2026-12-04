import { useSyncExternalStore } from 'react';

/**
 * Color scheme preference.
 *
 * Source of truth: <meta name="color-scheme"> in index.html.
 *   - "light dark" = follow the system (no stored value; the default)
 *   - "light" / "dark" = the user's override, stored in localStorage
 * index.css maps the meta back onto `color-scheme`, which drives every
 * light-dark() color. An inline script in index.html applies the stored value
 * before first paint, so there is no flash of the wrong theme.
 */

export type SchemeOverride = 'light' | 'dark';
export type SchemePreference = SchemeOverride | 'system';

const STORAGE_KEY = 'lpve-color-scheme';
const CHANGE_EVENT = 'lpve:color-scheme';
const darkQuery = window.matchMedia('(prefers-color-scheme: dark)');

const readStored = (): SchemeOverride | null => {
  try {
    const v = localStorage.getItem(STORAGE_KEY);
    return v === 'light' || v === 'dark' ? v : null;
  } catch {
    return null;
  }
};

const applyMeta = (value: SchemeOverride | null) => {
  let meta = document.querySelector<HTMLMetaElement>('meta[name="color-scheme"]');
  if (!meta) {
    meta = document.createElement('meta');
    meta.name = 'color-scheme';
    document.head.prepend(meta);
  }
  meta.content = value ?? 'light dark';
};

const systemScheme = (): SchemeOverride => (darkQuery.matches ? 'dark' : 'light');

/** Set (or clear, with 'system') the override. Applies even if storage is blocked. */
export const setSchemePreference = (pref: SchemePreference) => {
  const value = pref === 'system' ? null : pref;
  try {
    if (value) localStorage.setItem(STORAGE_KEY, value);
    else localStorage.removeItem(STORAGE_KEY);
  } catch { /* storage blocked: still apply for this page */ }
  applyMeta(value);
  current = value;
  window.dispatchEvent(new Event(CHANGE_EVENT));
};

/**
 * Two-state toggle: switch to the opposite of what is on screen. If that
 * matches the system, drop the override instead of pinning it.
 */
export const toggleScheme = () => {
  const target: SchemeOverride = resolvedScheme() === 'dark' ? 'light' : 'dark';
  setSchemePreference(target === systemScheme() ? 'system' : target);
};

let current: SchemeOverride | null = readStored();

export const resolvedScheme = (): SchemeOverride => current ?? systemScheme();

// Another tab changed the preference.
window.addEventListener('storage', (e) => {
  if (e.key !== STORAGE_KEY && e.key !== null) return;
  current = readStored();
  applyMeta(current);
  window.dispatchEvent(new Event(CHANGE_EVENT));
});

const subscribe = (onChange: () => void) => {
  window.addEventListener(CHANGE_EVENT, onChange);
  darkQuery.addEventListener('change', onChange);
  return () => {
    window.removeEventListener(CHANGE_EVENT, onChange);
    darkQuery.removeEventListener('change', onChange);
  };
};

const snapshot = () => `${current ?? 'system'}|${resolvedScheme()}`;

/** Current preference ('system' | 'light' | 'dark') and what is actually rendered. */
export const useColorScheme = () => {
  const [preference, resolved] = useSyncExternalStore(subscribe, snapshot).split('|') as
    [SchemePreference, SchemeOverride];
  return { preference, resolved, system: systemScheme() };
};
