import { useEffect, useId, useRef, useState } from 'react';
import { Terminal } from '@xterm/xterm';
import { FitAddon } from '@xterm/addon-fit';
import '@xterm/xterm/css/xterm.css';
import api, { wsBase } from '../../../../api';
import { errorText } from '../../pveAdminApi';
import { Btn } from '../../ui';

/**
 * A node terminal in a modal (Proxmox termproxy through the backend relay, WS /ws/pve-shell/{node}).
 * `cmd`: 'upgrade' (apt dist-upgrade, Proxmox's Upgrade button), 'ceph_install' (with opts {version, repository})
 * or 'login' (a root shell). Proxmox runs `upgrade` and `ceph_install` only for root@pam.
 * Mount it while open; closing it closes the terminal (the command keeps running only if Proxmox lets it).
 */
export type TermCmd = 'upgrade' | 'ceph_install' | 'login';

const NodeTerminalDialog = ({
  node, cmd, opts, title, onClose, onExit,
}: {
  node: string;
  cmd: TermCmd;
  opts?: { version?: string; repository?: string };
  title: string;
  onClose: () => void;
  /** Called once the terminal session ends (e.g. to reload the update list). */
  onExit?: () => void;
}) => {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const boxRef = useRef<HTMLDivElement>(null);
  const id = useId();
  const [state, setState] = useState<'connecting' | 'open' | 'closed' | 'error'>('connecting');
  const [error, setError] = useState('');
  const closeRef = useRef(onClose);
  closeRef.current = onClose;
  const exitRef = useRef(onExit);
  exitRef.current = onExit;

  useEffect(() => {
    const d = dialogRef.current!;
    const onCancel = (e: Event) => { e.preventDefault(); closeRef.current(); };
    d.addEventListener('cancel', onCancel);
    if (!d.open) d.showModal();

    const term = new Terminal({
      cursorBlink: true,
      convertEol: false,
      fontFamily: '"Cascadia Mono", "Cascadia Code", Consolas, "DejaVu Sans Mono", Menlo, monospace',
      fontSize: 13,
      scrollback: 5000,
      theme: { background: '#171615', foreground: '#e7e3dc', cursor: '#e7e3dc', cursorAccent: '#171615',
               selectionBackground: 'rgba(122, 162, 247, 0.4)' },
    });
    const fit = new FitAddon();
    term.loadAddon(fit);
    term.open(boxRef.current!);
    let ws: WebSocket | null = null;
    let disposed = false;
    const send = (m: object) => { if (ws?.readyState === WebSocket.OPEN) ws.send(JSON.stringify(m)); };
    const doFit = () => {
      if (!boxRef.current?.clientWidth) return;
      fit.fit();
      send({ t: 'r', c: term.cols, r: term.rows });
    };
    const ro = new ResizeObserver(() => doFit());
    ro.observe(boxRef.current!);
    term.onData((d) => send({ t: 'd', d }));

    (async () => {
      try {
        const { data } = await api.post<{ port: number; vncticket: string; user: string }>(
          `/pve/nodes/${encodeURIComponent(node)}/shell`, { cmd, opts });
        if (disposed) return;
        const q = new URLSearchParams({
          port: String(data.port), vncticket: data.vncticket, user: data.user,
          ticket: localStorage.getItem('ticket') ?? '', csrf_token: localStorage.getItem('csrf_token') ?? '',
        });
        ws = new WebSocket(`${wsBase()}/ws/pve-shell/${encodeURIComponent(node)}?${q}`);
        ws.binaryType = 'arraybuffer';
        ws.onopen = () => { setState('open'); doFit(); term.focus(); };
        ws.onmessage = (e) => term.write(typeof e.data === 'string' ? e.data : new Uint8Array(e.data));
        ws.onclose = (e) => {
          if (disposed) return;
          if (e.code === 1011 || e.code === 1008 || e.code === 4403) {
            setError(e.reason || (e.code === 4403 ? 'Only an administrator can open the node terminal.' : 'The terminal connection failed.'));
            setState('error');
          } else {
            setState('closed');
          }
          term.write('\r\n\x1b[90m[terminal closed]\x1b[0m\r\n');
          exitRef.current?.();
        };
      } catch (err) {
        if (disposed) return;
        setError(errorText(err));
        setState('error');
      }
    })();

    return () => {
      disposed = true;
      d.removeEventListener('cancel', onCancel);
      ro.disconnect();
      ws?.close();
      term.dispose();
    };
  }, [node, cmd, opts?.version, opts?.repository]);

  return (
    <dialog ref={dialogRef} aria-labelledby={`${id}-t`} className="lp-pa-dialog lp-pa-dialog-wide lp-pa-term-dialog"
            onClick={(e) => e.stopPropagation()}>
      <div className="flex items-center justify-between gap-3 px-5 py-3 border-b border-gray-200">
        <h1 id={`${id}-t`} className="text-sm font-semibold text-gray-900">{title}</h1>
        <span className="text-xs text-gray-500" role="status">
          {state === 'connecting' ? 'Connecting…' : state === 'open' ? `Connected to ${node}` : state === 'closed' ? 'Closed' : 'Failed'}
        </span>
      </div>
      {state === 'error' && <p role="alert" className="px-5 pt-3 text-sm text-red-600">{error}</p>}
      <div className="p-3 bg-[#171615]">
        <div ref={boxRef} className="lp-pa-term" />
      </div>
      <div className="lp-pa-dialog-foot">
        <Btn tone="primary" onClick={onClose}>Close</Btn>
      </div>
    </dialog>
  );
};

export default NodeTerminalDialog;
