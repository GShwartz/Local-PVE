import { useSyncExternalStore } from 'react';
import type { SshTarget } from './sshProtocol';

/*
 * The open SSH terminal windows, shared by whoever opens them (the VM row's ⋮ menu) and the
 * host that draws them. Self-mounting: the first open adds a container to <body> and lazily
 * loads the host (and xterm.js with it) into its own React root, so App.tsx needs no change
 * and nothing is loaded until a terminal is opened.
 *
 * `windows` keeps creation order (render order, so DOM nodes never move and focus/xterm survive);
 * `stack` is the z-order, last on top.
 */

export interface TerminalWindowEntry extends SshTarget {
  id: string;
  minimized: boolean;
  /** Bumped when the window should take focus (opened again from the menu, restored). */
  focusSeq: number;
  /** Where focus was when the window opened, to return to when it closes. */
  returnFocus: Element | null;
}

interface State {
  windows: TerminalWindowEntry[];
  stack: string[];
}

let state: State = { windows: [], stack: [] };
const listeners = new Set<() => void>();

const set = (next: State) => {
  state = next;
  listeners.forEach(l => l());
};

const toTop = (stack: string[], id: string) => [...stack.filter(s => s !== id), id];

const update = (id: string, patch: (w: TerminalWindowEntry) => TerminalWindowEntry) =>
  state.windows.map(w => (w.id === id ? patch(w) : w));

export const windowId = (node: string, vmid: number) => `${node}:${vmid}`;

let mounted = false;
const ensureMounted = () => {
  if (mounted || typeof document === 'undefined') return;
  mounted = true;
  const el = document.createElement('div');
  el.id = 'lpve-terminal-root';
  document.body.append(el);
  import('./TerminalHost')
    .then(({ mountTerminalHost }) => mountTerminalHost(el))
    .catch(() => { mounted = false; el.remove(); });
  // Signing out ends every session (the sockets carry the old ticket).
  window.addEventListener('auth:logout', () => closeAllTerminals());
};

/** Open an SSH window for a VM, or bring its existing window to the front. */
export const openSshTerminal = (target: SshTarget) => {
  ensureMounted();
  const id = windowId(target.node, target.vmid);
  const existing = state.windows.find(w => w.id === id);
  if (existing) {
    set({
      windows: update(id, w => ({ ...w, name: target.name, ips: target.ips, minimized: false, focusSeq: w.focusSeq + 1 })),
      stack: toTop(state.stack, id),
    });
    return;
  }
  set({
    windows: [...state.windows, { ...target, id, minimized: false, focusSeq: 1, returnFocus: document.activeElement }],
    stack: [...state.stack, id],
  });
};

export const focusTerminal = (id: string) => {
  if (state.stack[state.stack.length - 1] === id) return;
  set({ ...state, stack: toTop(state.stack, id) });
};

/** Bring a window to the front and move focus into it. */
export const requestTerminalFocus = (id: string) => {
  set({
    windows: update(id, w => ({ ...w, minimized: false, focusSeq: w.focusSeq + 1 })),
    stack: toTop(state.stack, id),
  });
};

export const setTerminalMinimized =(id: string, minimized: boolean) => {
  set({
    windows: update(id, w => ({ ...w, minimized, focusSeq: minimized ? w.focusSeq : w.focusSeq + 1 })),
    stack: minimized ? state.stack : toTop(state.stack, id),
  });
};

export const closeTerminal = (id: string) => {
  set({ windows: state.windows.filter(w => w.id !== id), stack: state.stack.filter(s => s !== id) });
};

export const closeAllTerminals = () => {
  if (state.windows.length) set({ windows: [], stack: [] });
};

const subscribe = (l: () => void) => {
  listeners.add(l);
  return () => { listeners.delete(l); };
};

export const useTerminalWindows = () => useSyncExternalStore(subscribe, () => state);
