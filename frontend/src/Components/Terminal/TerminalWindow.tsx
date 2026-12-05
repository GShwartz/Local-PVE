import {
  useCallback, useEffect, useId, useLayoutEffect, useRef, useState,
  type KeyboardEvent as ReactKeyboardEvent, type PointerEvent as ReactPointerEvent,
} from 'react';
import { Maximize2, Minimize2, Minus, Move, SquareTerminal, X } from 'lucide-react';
import { FiX } from 'react-icons/fi';
import ConfirmActionDialog from '../TableComponents/ActionButtons/ConfirmActionDialog';
import ConnectForm from './ConnectForm';
import SshSession, { type SessionInfo } from './SshSession';
import { focusTerminal, type TerminalWindowEntry } from './terminalStore';
import type { ConnectParams } from './sshProtocol';

/*
 * One floating SSH window. A non-modal <dialog> opened with show(): the page stays usable,
 * several windows can be open, and it stays out of the top layer so the windows can be
 * z-ordered among themselves (focus or a press brings one to the front).
 *
 * - Move: drag the title bar (pointer capture, clamped to the viewport) or focus the grip
 *   button and use the arrow keys. Shift+arrows resize. Maximise is the one-click alternative.
 * - Resize: the edges and corners (pointer). The terminal re-fits and sends `resize`.
 * - Esc never closes it: the terminal needs Esc. Closing a live session asks first.
 */

interface Geometry { x: number; y: number; w: number; h: number }

const MARGIN = 8;
const STEP = 16;

const viewport = () => ({ vw: document.documentElement.clientWidth, vh: window.innerHeight });
const minSize = () => {
  const { vw, vh } = viewport();
  return { minW: Math.min(380, vw), minH: Math.min(260, vh) };
};

const clampGeo = (g: Geometry): Geometry => {
  const { vw, vh } = viewport();
  const { minW, minH } = minSize();
  const w = Math.round(Math.min(Math.max(g.w, minW), vw));
  const h = Math.round(Math.min(Math.max(g.h, minH), vh));
  return {
    w, h,
    x: Math.round(Math.min(Math.max(g.x, 0), vw - w)),
    y: Math.round(Math.min(Math.max(g.y, 0), vh - h)),
  };
};

const initialGeo = (index: number): Geometry => {
  const { vw, vh } = viewport();
  const w = Math.min(780, vw - 2 * MARGIN);
  const h = Math.min(500, vh - 2 * MARGIN);
  const cascade = (index % 6) * 28;
  return clampGeo({ x: Math.max(MARGIN, (vw - w) / 2 - 60) + cascade, y: Math.max(MARGIN, (vh - h) / 3) + cascade, w, h });
};

type Dir = 'n' | 's' | 'e' | 'w' | 'ne' | 'nw' | 'se' | 'sw';
const DIRS: Dir[] = ['n', 's', 'e', 'w', 'ne', 'nw', 'se', 'sw'];

const resizeGeo = (start: Geometry, dir: Dir, dx: number, dy: number): Geometry => {
  const { vw, vh } = viewport();
  const { minW, minH } = minSize();
  let { x, y, w, h } = start;
  if (dir.includes('e')) w = Math.min(Math.max(start.w + dx, minW), vw - start.x);
  if (dir.includes('s')) h = Math.min(Math.max(start.h + dy, minH), vh - start.y);
  if (dir.includes('w')) {
    const right = start.x + start.w;
    x = Math.min(Math.max(start.x + dx, 0), right - minW);
    w = right - x;
  }
  if (dir.includes('n')) {
    const bottom = start.y + start.h;
    y = Math.min(Math.max(start.y + dy, 0), bottom - minH);
    h = bottom - y;
  }
  return { x, y, w, h };
};

interface TerminalWindowProps {
  entry: TerminalWindowEntry;
  index: number;
  z: number;
  isTop: boolean;
  onMinimise: () => void;
  onClose: () => void;
}

const TerminalWindow = ({ entry, index, z, isTop, onMinimise, onClose }: TerminalWindowProps) => {
  const uid = useId();
  const titleId = `${uid}-title`;
  const dialogRef = useRef<HTMLDialogElement>(null);
  const [geo, setGeo] = useState<Geometry>(() => initialGeo(index));
  const [maximised, setMaximised] = useState(false);
  const [dragging, setDragging] = useState(false);
  const [phase, setPhase] = useState<'form' | 'session'>('form');
  const [username, setUsername] = useState('');
  const [info, setInfo] = useState<SessionInfo>({ live: false });
  const [confirmClose, setConfirmClose] = useState(false);
  const [announcement, setAnnouncement] = useState('');
  const announceTimer = useRef<number>();

  // Secrets for the next connect: handed from the form to the session, which clears it once sent.
  const paramsRef = useRef<ConnectParams | null>(null);
  // Set by the form/session: puts focus on the right control (username field or the terminal).
  const focusContent = useRef<() => void>(() => {});

  const announce = useCallback((text: string) => {
    window.clearTimeout(announceTimer.current);
    setAnnouncement(text);
    announceTimer.current = window.setTimeout(() => setAnnouncement(''), 1500);
  }, []);

  // Open non-modally, then put focus in the content (show() would focus the first button).
  useLayoutEffect(() => {
    const d = dialogRef.current;
    if (d && !d.open) d.show();
  }, []);

  useEffect(() => {
    if (entry.minimized) return;
    // After layout, so a restored (previously display:none) window can take focus.
    const id = requestAnimationFrame(() => focusContent.current());
    return () => cancelAnimationFrame(id);
  }, [entry.focusSeq, entry.minimized]);

  // Keep the window reachable when the viewport shrinks.
  useEffect(() => {
    const onResize = () => setGeo(g => clampGeo(g));
    window.addEventListener('resize', onResize);
    return () => window.removeEventListener('resize', onResize);
  }, []);

  useEffect(() => () => window.clearTimeout(announceTimer.current), []);

  const shown: Geometry = maximised
    ? { x: 0, y: 0, w: viewport().vw, h: viewport().vh }
    : geo;

  // ── Drag by the title bar ──
  const drag = useRef<{ dx: number; dy: number; moved: boolean; sx: number; sy: number } | null>(null);
  const onTitlePointerDown = (e: ReactPointerEvent<HTMLElement>) => {
    const control = (e.target as Element).closest('button:not(.lp-term-grip), input, select, textarea, a');
    if (e.button !== 0 || control || maximised) return;
    drag.current = { dx: e.clientX - geo.x, dy: e.clientY - geo.y, moved: false, sx: e.clientX, sy: e.clientY };
    e.currentTarget.setPointerCapture(e.pointerId);
  };
  const onTitlePointerMove = (e: ReactPointerEvent<HTMLElement>) => {
    const d = drag.current;
    if (!d || !e.currentTarget.hasPointerCapture(e.pointerId)) return;
    if (!d.moved && Math.hypot(e.clientX - d.sx, e.clientY - d.sy) < 4) return; // a click isn't a drag
    d.moved = true;
    setDragging(true);
    setGeo(g => clampGeo({ ...g, x: e.clientX - d.dx, y: e.clientY - d.dy }));
  };
  const endDrag = () => {
    drag.current = null;
    setDragging(false);
  };

  // ── Resize by the edges ──
  const resize = useRef<{ dir: Dir; start: Geometry; px: number; py: number } | null>(null);
  const onHandlePointerDown = (dir: Dir) => (e: ReactPointerEvent<HTMLElement>) => {
    if (e.button !== 0 || maximised) return;
    e.preventDefault();
    resize.current = { dir, start: geo, px: e.clientX, py: e.clientY };
    e.currentTarget.setPointerCapture(e.pointerId);
  };
  const onHandlePointerMove = (e: ReactPointerEvent<HTMLElement>) => {
    const r = resize.current;
    if (!r || !e.currentTarget.hasPointerCapture(e.pointerId)) return;
    setGeo(resizeGeo(r.start, r.dir, e.clientX - r.px, e.clientY - r.py));
  };

  // ── Keyboard: arrows move, Shift+arrows resize (on the grip button) ──
  const onGripKeyDown = (e: ReactKeyboardEvent<HTMLButtonElement>) => {
    const delta: Record<string, [number, number]> = {
      ArrowLeft: [-STEP, 0], ArrowRight: [STEP, 0], ArrowUp: [0, -STEP], ArrowDown: [0, STEP],
    };
    const d = delta[e.key];
    if (!d || maximised) return;
    e.preventDefault();
    if (e.shiftKey) {
      const next = resizeGeo(geo, 'se', d[0], d[1]);
      setGeo(next);
      announce(`Window resized to ${next.w} by ${next.h} pixels`);
    } else {
      const next = clampGeo({ ...geo, x: geo.x + d[0], y: geo.y + d[1] });
      setGeo(next);
      const side = { ArrowLeft: 'left', ArrowRight: 'right', ArrowUp: 'up', ArrowDown: 'down' }[e.key];
      announce(next.x === geo.x && next.y === geo.y ? 'Window is at the edge of the screen' : `Window moved ${side}`);
    }
  };

  const toggleMaximise = () => {
    setMaximised(m => !m);
    announce(maximised ? 'Window restored' : 'Window maximised');
  };

  const requestClose = () => {
    if (info.live) setConfirmClose(true);
    else onClose();
  };

  const startSession = (params: ConnectParams) => {
    paramsRef.current = params;
    setUsername(params.username);
    setInfo({ live: true });
    setPhase('session');
  };

  const backToForm = () => {
    paramsRef.current = null;
    setInfo({ live: false });
    setPhase('form');
    // The Reconnect button is gone with the session: put focus in the form.
    requestAnimationFrame(() => focusContent.current());
  };

  const title = `SSH: ${entry.name}`;

  return (
    <dialog
      ref={dialogRef}
      data-term-id={entry.id}
      className="lp-term-win"
      data-top={isTop || undefined}
      data-minimized={entry.minimized || undefined}
      data-maximised={maximised || undefined}
      aria-labelledby={titleId}
      style={{ left: shown.x, top: shown.y, width: shown.w, height: shown.h, zIndex: z }}
      onCancel={e => e.preventDefault()}
      onPointerDownCapture={() => focusTerminal(entry.id)}
      onFocusCapture={() => focusTerminal(entry.id)}
    >
      <header
        className={`lp-term-titlebar${dragging ? ' is-dragging' : ''}`}
        onPointerDown={onTitlePointerDown}
        onPointerMove={onTitlePointerMove}
        onPointerUp={endDrag}
        onLostPointerCapture={endDrag}
        onDoubleClick={e => { if (!(e.target as Element).closest('button')) toggleMaximise(); }}
      >
        <button
          type="button"
          className="lp-term-grip"
          aria-label={`Move the ${title} window. Arrow keys move it, Shift with arrow keys resizes it.`}
          title="Drag to move. Arrow keys move, Shift+arrow keys resize."
          onKeyDown={onGripKeyDown}
        >
          <Move size={14} aria-hidden="true" />
        </button>
        <SquareTerminal size={15} aria-hidden="true" className="lp-term-title-icon" />
        <h2 id={titleId} className="lp-term-title">
          {title}
          {info.host && <span className="lp-term-title-host"> · {username ? `${username}@` : ''}{info.host}</span>}
        </h2>
        <div className="lp-term-winbtns">
          <button type="button" className="lp-term-winbtn" aria-label={`Minimise ${title}`} title="Minimise" onClick={onMinimise}>
            <Minus size={15} aria-hidden="true" />
          </button>
          <button
            type="button"
            className="lp-term-winbtn"
            aria-label={maximised ? `Restore ${title}` : `Maximise ${title}`}
            title={maximised ? 'Restore' : 'Maximise'}
            onClick={toggleMaximise}
          >
            {maximised ? <Minimize2 size={14} aria-hidden="true" /> : <Maximize2 size={14} aria-hidden="true" />}
          </button>
          <button type="button" className="lp-term-winbtn lp-term-winbtn-close" aria-label={`Close ${title}`} title="Close" onClick={requestClose}>
            <X size={15} aria-hidden="true" />
          </button>
        </div>
      </header>

      <div className="lp-term-body">
        {phase === 'form' ? (
          <ConnectForm
            vmName={entry.name}
            ips={entry.ips}
            initialUsername={username}
            registerFocus={fn => { focusContent.current = fn; }}
            onSubmit={startSession}
          />
        ) : (
          <SshSession
            node={entry.node}
            vmid={entry.vmid}
            paramsRef={paramsRef}
            hidden={entry.minimized}
            registerFocus={fn => { focusContent.current = fn; }}
            onInfo={setInfo}
            onReconnect={backToForm}
          />
        )}
      </div>

      {!maximised && DIRS.map(dir => (
        <div
          key={dir}
          className={`lp-term-handle lp-term-handle-${dir}`}
          aria-hidden="true"
          onPointerDown={onHandlePointerDown(dir)}
          onPointerMove={onHandlePointerMove}
          onLostPointerCapture={() => { resize.current = null; }}
        />
      ))}

      <div className="lp-term-sr" aria-live="polite">{announcement}</div>

      {confirmClose && (
        <ConfirmActionDialog
          title="Close the SSH session?"
          message={<>The session to <strong>{info.host ?? entry.name}</strong> is still open. Closing the window ends it.</>}
          confirmLabel="Close session"
          icon={FiX}
          tone="warning"
          onConfirm={() => { setConfirmClose(false); onClose(); }}
          onCancel={() => setConfirmClose(false)}
        />
      )}
    </dialog>
  );
};

export default TerminalWindow;
