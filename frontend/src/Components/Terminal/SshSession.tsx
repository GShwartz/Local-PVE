import { useCallback, useEffect, useRef, useState, type KeyboardEvent as ReactKeyboardEvent, type MutableRefObject } from 'react';
import { Terminal } from '@xterm/xterm';
import { FitAddon } from '@xterm/addon-fit';
import { Check, ClipboardPaste, Copy, Fingerprint, RotateCcw } from 'lucide-react';
import {
  closeText, connectFrame, errorText, parseServerFrame, sshSocketUrl, type ConnectParams,
} from './sshProtocol';

/*
 * The live part of an SSH window: xterm.js over the backend's SSH relay (AGENTS_DESIGN §4.4).
 * Binary frames are terminal bytes; text frames are status/error JSON. The connect frame is the
 * only one that carries secrets; `paramsRef` is cleared as soon as it is sent (or the socket fails).
 *
 * Clipboard: Copy (selection, else the whole buffer; also Ctrl+Shift+C). Paste: Ctrl+V and
 * Ctrl+Shift+V let the browser's own paste event reach xterm (instead of sending ^V), and the
 * Paste button / right-click read the Clipboard API. Every paste goes through term.paste(), which
 * uses bracketed paste when the remote shell asked for it.
 */

export interface SessionInfo {
  /** The socket is open or opening: closing the window should ask first. */
  live: boolean;
  host?: string;
  fingerprint?: string;
}

type Phase = 'opening' | 'connecting' | 'connected' | 'closed' | 'error';

const RESIZE_DEBOUNCE_MS = 120;

const supportsFocusgroup = typeof HTMLElement !== 'undefined' && 'focusGroup' in HTMLElement.prototype;

/** The whole scrollback as text, wrapped lines joined, trailing blank lines dropped. */
const bufferText = (term: Terminal): string => {
  const buf = term.buffer.active;
  const lines: string[] = [];
  for (let i = 0; i < buf.length; i++) {
    const line = buf.getLine(i);
    if (!line) continue;
    const text = line.translateToString(true);
    if (line.isWrapped && lines.length) lines[lines.length - 1] += text;
    else lines.push(text);
  }
  while (lines.length && !lines[lines.length - 1].trim()) lines.pop();
  return lines.join('\n');
};

interface SshSessionProps {
  node: string;
  vmid: number;
  paramsRef: MutableRefObject<ConnectParams | null>;
  hidden: boolean;
  registerFocus: (fn: () => void) => void;
  onInfo: (info: SessionInfo) => void;
  onReconnect: () => void;
}

const SshSession = ({ node, vmid, paramsRef, hidden, registerFocus, onInfo, onReconnect }: SshSessionProps) => {
  const containerRef = useRef<HTMLDivElement>(null);
  const termRef = useRef<Terminal | null>(null);
  const fitRef = useRef<FitAddon | null>(null);
  const wsRef = useRef<WebSocket | null>(null);
  const toolbarRef = useRef<HTMLDivElement>(null);

  const [phase, setPhase] = useState<Phase>('opening');
  const phaseRef = useRef<Phase>('opening');
  const [message, setMessage] = useState('');
  const [host, setHost] = useState<string | undefined>(paramsRef.current?.host);
  const [fingerprint, setFingerprint] = useState<string | undefined>();
  const [feedback, setFeedback] = useState('');
  const [copied, setCopied] = useState(false);
  const feedbackTimer = useRef<number>();
  const lastFeedback = useRef('');

  const go = (p: Phase) => { phaseRef.current = p; setPhase(p); };

  const say = useCallback((text: string, ok = false) => {
    window.clearTimeout(feedbackTimer.current);
    // VoiceOver skips a message identical to the last one: make a repeat differ.
    const msg = text === lastFeedback.current ? `${text} ` : text;
    lastFeedback.current = msg;
    setFeedback(msg);
    setCopied(ok);
    feedbackTimer.current = window.setTimeout(() => { setFeedback(''); setCopied(false); }, 2500);
  }, []);

  const send = (frame: object) => {
    const ws = wsRef.current;
    if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify(frame));
  };

  const copy = useCallback(async () => {
    const term = termRef.current;
    if (!term) return;
    const selection = term.hasSelection();
    const text = selection ? term.getSelection() : bufferText(term);
    if (!text) { say('Nothing to copy'); return; }
    try {
      await navigator.clipboard.writeText(text);
      say(selection ? 'Copied the selection' : 'Copied the whole terminal', true);
    } catch {
      say('Copy failed: the browser blocked clipboard access');
    }
  }, [say]);

  const pasteFromClipboard = useCallback(async () => {
    const term = termRef.current;
    if (!term || phaseRef.current !== 'connected') return;
    try {
      const text = await navigator.clipboard.readText();
      if (text) term.paste(text);
      else say('The clipboard is empty');
    } catch {
      say('The browser blocked clipboard access. Press Ctrl+V in the terminal to paste.');
    }
    term.focus();
  }, [say]);

  // Terminal + socket, once per mount ("Reconnect" goes back to the form, which unmounts this).
  useEffect(() => {
    const container = containerRef.current!;
    const term = new Terminal({
      cursorBlink: true,
      fontFamily: '"Cascadia Mono", "Cascadia Code", Consolas, "DejaVu Sans Mono", Menlo, monospace',
      fontSize: 13,
      scrollback: 5000,
      rightClickSelectsWord: false,
      theme: {
        background: '#171615',
        foreground: '#e7e3dc',
        cursor: '#e7e3dc',
        cursorAccent: '#171615',
        selectionBackground: 'rgba(122, 162, 247, 0.4)',
      },
    });
    const fit = new FitAddon();
    term.loadAddon(fit);
    term.open(container);
    termRef.current = term;
    fitRef.current = fit;
    if (container.clientWidth > 0) fit.fit();
    term.focus(); // the form's Connect button is gone; keep focus in the window

    term.attachCustomKeyEventHandler(e => {
      if (e.type !== 'keydown' || e.altKey || e.metaKey) return true;
      const key = e.key.toLowerCase();
      // Ctrl+V / Ctrl+Shift+V: let the browser fire `paste` on xterm's textarea instead of sending ^V.
      if (e.ctrlKey && (e.code === 'KeyV' || key === 'v')) return false;
      if (e.ctrlKey && e.shiftKey && (e.code === 'KeyC' || key === 'c')) {
        e.preventDefault();
        void copy();
        return false;
      }
      return true;
    });

    const onContextMenu = (e: MouseEvent) => {
      if (phaseRef.current !== 'connected') return; // keep the browser menu when there's nothing to paste into
      e.preventDefault();
      void pasteFromClipboard();
    };
    container.addEventListener('contextmenu', onContextMenu);

    const dataSub = term.onData(data => {
      if (phaseRef.current === 'connected') send({ type: 'data', data });
    });
    const resizeSub = term.onResize(({ cols, rows }) => {
      if (phaseRef.current === 'connected' || phaseRef.current === 'connecting') send({ type: 'resize', cols, rows });
    });

    const ws = new WebSocket(sshSocketUrl(node, vmid));
    ws.binaryType = 'arraybuffer';
    wsRef.current = ws;

    ws.onopen = () => {
      const params = paramsRef.current;
      paramsRef.current = null; // secrets leave memory with this frame
      if (!params) { ws.close(1000, 'no credentials'); return; }
      ws.send(connectFrame(params, term.cols, term.rows));
      go('connecting');
    };
    ws.onmessage = (ev: MessageEvent) => {
      if (typeof ev.data !== 'string') {
        term.write(new Uint8Array(ev.data as ArrayBuffer));
        return;
      }
      const frame = parseServerFrame(ev.data);
      if (!frame) return;
      if (frame.type === 'error') {
        setMessage(errorText(frame.code, frame.message));
        go('error');
        return;
      }
      if (frame.host) setHost(frame.host);
      if (frame.fingerprint) setFingerprint(frame.fingerprint);
      if (frame.state === 'connected') {
        go('connected');
        // The size may have changed while connecting.
        send({ type: 'resize', cols: term.cols, rows: term.rows });
        term.focus();
      } else if (frame.state === 'closed') {
        // After a failed login the relay sends `error` and then `closed`: keep the error on screen.
        if (phaseRef.current === 'error') return;
        setMessage('The SSH session ended.');
        go('closed');
      } else {
        go('connecting');
      }
    };
    ws.onclose = (ev: CloseEvent) => {
      paramsRef.current = null;
      if (wsRef.current !== ws) return; // unmounted
      const p = phaseRef.current;
      if (p === 'error' || p === 'closed') return;
      if (p === 'connected' && (ev.code === 1000 || ev.code === 1001)) {
        setMessage('The SSH session ended.');
        go('closed');
      } else {
        setMessage(closeText(ev.code, ev.reason));
        go('error');
      }
    };

    return () => {
      wsRef.current = null;
      paramsRef.current = null;
      container.removeEventListener('contextmenu', onContextMenu);
      dataSub.dispose();
      resizeSub.dispose();
      if (ws.readyState === WebSocket.CONNECTING || ws.readyState === WebSocket.OPEN) ws.close(1000, 'window closed');
      term.dispose();
      termRef.current = null;
      fitRef.current = null;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [node, vmid]);

  // Re-fit when the window is resized (debounced); xterm's onResize then sends the new size.
  useEffect(() => {
    const container = containerRef.current;
    if (!container) return;
    let timer: number | undefined;
    const ro = new ResizeObserver(() => {
      window.clearTimeout(timer);
      timer = window.setTimeout(() => {
        if (container.clientWidth > 0 && container.clientHeight > 0) fitRef.current?.fit();
      }, RESIZE_DEBOUNCE_MS);
    });
    ro.observe(container);
    return () => { ro.disconnect(); window.clearTimeout(timer); };
  }, []);

  useEffect(() => {
    if (!hidden && containerRef.current?.clientWidth) fitRef.current?.fit();
  }, [hidden]);

  useEffect(() => {
    registerFocus(() => termRef.current?.focus());
  }, [registerFocus]);

  useEffect(() => {
    onInfo({ live: phase === 'opening' || phase === 'connecting' || phase === 'connected', host, fingerprint });
  }, [phase, host, fingerprint, onInfo]);

  useEffect(() => () => window.clearTimeout(feedbackTimer.current), []);

  // Toolbar: one tab stop, arrow keys between buttons (native focusgroup, else this fallback).
  const onToolbarKeyDown = (e: ReactKeyboardEvent) => {
    if (supportsFocusgroup || !['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(e.key)) return;
    const items = Array.from(toolbarRef.current?.querySelectorAll<HTMLButtonElement>('button') ?? []);
    const i = items.indexOf(document.activeElement as HTMLButtonElement);
    if (i < 0) return;
    e.preventDefault();
    const next = e.key === 'Home' ? 0 : e.key === 'End' ? items.length - 1
      : (i + (e.key === 'ArrowLeft' ? -1 : 1) + items.length) % items.length;
    items.forEach((b, n) => { b.tabIndex = n === next ? 0 : -1; });
    items[next].focus();
  };
  const roving = (first: boolean) => (supportsFocusgroup ? {} : { tabIndex: first ? 0 : -1 });

  const connected = phase === 'connected';
  const ended = phase === 'closed' || phase === 'error';

  return (
    <div className="lp-term-session">
      <div className="lp-term-bar">
        <div
          ref={toolbarRef}
          role="toolbar"
          aria-label="Terminal"
          className="lp-term-toolbar"
          onKeyDown={onToolbarKeyDown}
          {...({ focusgroup: 'toolbar' } as Record<string, string>)}
        >
          <button
            type="button"
            className="lp-term-tool"
            title="Copy the selection, or the whole terminal when nothing is selected (Ctrl+Shift+C)"
            onPointerDown={e => e.preventDefault()} // keep focus (and the selection) in the terminal
            onClick={() => void copy()}
            data-copied={copied || undefined}
            {...roving(true)}
          >
            {copied ? <Check size={14} aria-hidden="true" /> : <Copy size={14} aria-hidden="true" />}
            <span>Copy</span>
          </button>
          <button
            type="button"
            className="lp-term-tool"
            title="Paste from the clipboard (Ctrl+V, Ctrl+Shift+V or right-click in the terminal)"
            aria-disabled={!connected || undefined}
            onPointerDown={e => e.preventDefault()}
            onClick={() => { if (connected) void pasteFromClipboard(); }}
            {...roving(false)}
          >
            <ClipboardPaste size={14} aria-hidden="true" />
            <span>Paste</span>
          </button>
        </div>
        <span className="lp-term-feedback" role="status">{feedback}</span>
        <p className="lp-term-state">
          {phase === 'opening' && 'Opening the relay…'}
          {phase === 'connecting' && `Connecting${host ? ` to ${host}` : ''}…`}
          {connected && <>Connected{host ? ` to ${host}` : ''}</>}
          {ended && 'Disconnected'}
          {fingerprint && (
            <span className="lp-term-fp" title={`Host key fingerprint (not verified yet): ${fingerprint}`}>
              <Fingerprint size={12} aria-hidden="true" />
              <span className="lp-term-sr">Host key fingerprint </span>
              <code>{fingerprint}</code>
            </span>
          )}
        </p>
      </div>

      {ended && (
        <div className={`lp-term-banner${phase === 'error' ? ' is-error' : ''}`} role={phase === 'error' ? 'alert' : 'status'}>
          <span>{message}</span>
          <button type="button" className="lp-term-primary" onClick={onReconnect}>
            <RotateCcw size={14} aria-hidden="true" />
            Reconnect
          </button>
        </div>
      )}

      <div ref={containerRef} className="lp-term-screen" />
    </div>
  );
};

export default SshSession;
