import { useEffect, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { SquareTerminal } from 'lucide-react';
import TerminalWindow from './TerminalWindow';
import {
  closeTerminal, requestTerminalFocus, setTerminalMinimized, useTerminalWindows,
  type TerminalWindowEntry,
} from './terminalStore';
import '@xterm/xterm/css/xterm.css';
import '../../CSS/terminal.css';

/*
 * Draws the open SSH windows and the dock of minimised ones. Mounted once, by terminalStore,
 * into its own container at the end of <body> (its own React root): App.tsx needs nothing, and
 * clicks in a window can't bubble into the VM row that opened it.
 */

const TerminalHost = () => {
  const { windows, stack } = useTerminalWindows();
  const dockRefs = useRef(new Map<string, HTMLButtonElement>());
  // After a minimise, focus moves to the window's dock button (it would otherwise be lost).
  const [focusDockId, setFocusDockId] = useState<string | null>(null);

  useEffect(() => {
    if (!focusDockId) return;
    dockRefs.current.get(focusDockId)?.focus();
    setFocusDockId(null);
  }, [focusDockId]);

  const minimise = (w: TerminalWindowEntry) => {
    const hadFocus = document.querySelector(`[data-term-id="${CSS.escape(w.id)}"]`)?.contains(document.activeElement);
    setTerminalMinimized(w.id, true);
    if (hadFocus) setFocusDockId(w.id);
  };

  const close = (w: TerminalWindowEntry) => {
    closeTerminal(w.id);
    // Back to where the user opened it from (the row's ⋮ button), else the next window.
    const back = w.returnFocus;
    if (back instanceof HTMLElement && back.isConnected && back.offsetParent !== null) {
      back.focus();
      return;
    }
    const next = [...stack].reverse().find(id => id !== w.id && windows.find(x => x.id === id && !x.minimized));
    if (next) requestTerminalFocus(next);
  };

  const minimised = windows.filter(w => w.minimized);

  return (
    <>
      {windows.map(w => (
        <TerminalWindow
          key={w.id}
          entry={w}
          index={windows.indexOf(w)}
          z={stack.indexOf(w.id) + 1}
          isTop={stack[stack.length - 1] === w.id}
          onMinimise={() => minimise(w)}
          onClose={() => close(w)}
        />
      ))}
      {minimised.length > 0 && (
        <nav className="lp-term-dock" aria-label="Minimised SSH windows">
          {minimised.map(w => (
            <button
              key={w.id}
              ref={el => { if (el) dockRefs.current.set(w.id, el); else dockRefs.current.delete(w.id); }}
              type="button"
              className="lp-term-dock-btn"
              title={`Restore the SSH window for ${w.name}`}
              onClick={() => setTerminalMinimized(w.id, false)}
            >
              <SquareTerminal size={14} aria-hidden="true" />
              <span className="lp-term-dock-label">SSH: {w.name}</span>
            </button>
          ))}
        </nav>
      )}
    </>
  );
};

export const mountTerminalHost = (el: HTMLElement) => {
  createRoot(el).render(<TerminalHost />);
};

export default TerminalHost;
