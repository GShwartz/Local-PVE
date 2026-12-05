import { useCallback, useEffect, useRef, useState } from 'react';
import RFB from '@novnc/novnc/lib/rfb';
import { FiMaximize, FiMonitor, FiPause, FiPower, FiRefreshCw, FiRotateCcw, FiSquare } from 'react-icons/fi';
import type { IconType } from 'react-icons';
import { ChevronDown, Pause, Play, Power, PowerOff, RotateCcw, RotateCw, Square } from 'lucide-react';
import api, { wsBase } from '../../api';
import { TaskStatus } from '../../types';
import PopupMenu, { PopupMenuItem } from '../TableComponents/ActionButtons/PopupMenu';
import ConfirmActionDialog from '../TableComponents/ActionButtons/ConfirmActionDialog';
import { useAccess } from '../../access';

/*
 * Full-window VM console, opened in its own tab by the row's Console button
 * (`/?console=<vmid>&node=<node>&name=<name>`, see main.tsx).
 *
 * Screen: POST /console/{node}/{vmid}/vncproxy → { port, ticket }, then noVNC connects to the
 * backend relay /ws/console/{node}/{vmid}, which forwards to Proxmox's vncwebsocket with the
 * user's PVEAuthCookie. The vncticket is the VNC password.
 *
 * Like Proxmox's own console it works for a stopped VM too: the VM state is polled, a stopped
 * VM shows a Start button, and the Power menu (Start, Shutdown, Reboot, Pause/Resume, Reset,
 * Stop) runs the usual /vm/{node}/qemu/{vmid}/{action} and waits for its task. The screen
 * connects whenever the VM is running and reconnects after a reboot.
 *
 * kind="lxc" (`&kind=lxc`, the Containers table): the same page for an LXC container. Endpoints
 * /lxc/{node}/{vmid}/{status|vncproxy|<action>} and the relay /ws/lxc-console/{node}/{vmid}; permissions
 * ct.power / ct.console; the Power menu has Start, Shutdown, Reboot and Stop; no Ctrl+Alt+Del.
 */

type VmState = { status: string; qmpstatus?: string };
type Conn =
  | { kind: 'idle' }
  | { kind: 'connecting' }
  | { kind: 'connected' }
  | { kind: 'retrying' }
  | { kind: 'error'; message: string };
type Action = 'start' | 'shutdown' | 'reboot' | 'suspend' | 'resume' | 'reset' | 'stop';

const ACTION_LABEL: Record<Action, string> = {
  start: 'Starting…', shutdown: 'Shutting down…', reboot: 'Rebooting…', suspend: 'Pausing…',
  resume: 'Resuming…', reset: 'Resetting…', stop: 'Stopping…',
};
// Actions that ask first, in the same dialog as the VM table's Stop, Shutdown and Suspend.
type Confirm = { title: string; message: string; label: string; icon: IconType; tone: 'danger' | 'warning' };
const CONFIRM_CT: Partial<Record<Action, Confirm>> = {
  stop: {
    title: 'Force stop this container?', label: 'Stop container', icon: FiSquare, tone: 'danger',
    message: 'Its processes are killed at once. Unsaved data in the container is lost. To let it close cleanly, use Shutdown.',
  },
  shutdown: {
    title: 'Shut down this container?', label: 'Shut down', icon: FiPower, tone: 'warning',
    message: 'Asks its init system to shut down. Its services stay unavailable until it is started again.',
  },
};
const CONFIRM: Partial<Record<Action, Confirm>> = {
  stop: {
    title: 'Force stop this VM?', label: 'Stop VM', icon: FiSquare, tone: 'danger',
    message: 'It stops at once, like pulling the power plug. Unsaved data in the guest is lost. To let the guest close cleanly, use Shutdown.',
  },
  reset: {
    title: 'Hard reset this VM?', label: 'Reset VM', icon: FiRotateCcw, tone: 'danger',
    message: 'It restarts at once, like pressing the reset button. Unsaved data in the guest is lost.',
  },
  shutdown: {
    title: 'Shut down this VM?', label: 'Shut down', icon: FiPower, tone: 'warning',
    message: 'Asks the guest OS to shut down. Its services stay unavailable until the VM is started again.',
  },
  suspend: {
    title: 'Pause this VM?', label: 'Pause', icon: FiPause, tone: 'warning',
    message: 'It freezes in memory and stops responding, including on the network, until you resume it.',
  },
};
const MAX_RETRIES = 8;

interface ConsolePageProps {
  node: string;
  vmid: number;
  name?: string;
  /** 'lxc': an LXC container (the Containers table). */
  kind?: 'qemu' | 'lxc';
}

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

const ConsolePage = ({ node, vmid, name, kind = 'qemu' }: ConsolePageProps) => {
  const isCt = kind === 'lxc';
  const noun = isCt ? 'Container' : 'VM';
  const confirms = isCt ? CONFIRM_CT : CONFIRM;
  const screenRef = useRef<HTMLDivElement>(null);
  const rfbRef = useRef<RFB | null>(null);
  const retriesRef = useRef(0);
  const [vm, setVm] = useState<VmState | null>(null);
  const [vmError, setVmError] = useState<string | null>(null);
  const [conn, setConn] = useState<Conn>({ kind: 'idle' });
  const [connectKey, setConnectKey] = useState(0);
  const [busy, setBusy] = useState<Action | null>(null);
  const [confirming, setConfirming] = useState<Action | null>(null);
  const [notice, setNotice] = useState<{ text: string; error: boolean } | null>(null);

  // Power controls need the Power permission (admins; operators an admin allowed). Without it the user only
  // watches and types. The backend refuses the power actions too (main.PermissionGate).
  const canPower = useAccess().can(isCt ? 'ct.power' : 'vm.power');
  const label = name ? `${name} (${vmid})` : `${isCt ? 'CT' : 'VM'} ${vmid}`;
  const running = vm?.status === 'running';
  const paused = !isCt && running && (vm?.qmpstatus === 'paused' || vm?.qmpstatus === 'suspended');
  const base = isCt ? `/lxc/${encodeURIComponent(node)}/${vmid}` : `/vm/${encodeURIComponent(node)}/qemu/${vmid}`;

  useEffect(() => {
    document.title = `Console · ${label}`;
  }, [label]);

  // ── VM state (every 3 s) ──
  const refreshVm = useCallback(async () => {
    try {
      const { data } = await api.get<VmState>(`${base}/status`);
      setVm(data);
      setVmError(null);
    } catch (err: any) {
      setVmError(err?.response?.data?.detail || err?.message || `Could not read the ${isCt ? 'container' : 'VM'} state.`);
    }
  }, [base]);

  useEffect(() => {
    if (!localStorage.getItem('ticket')) {
      setVmError('Not logged in. Log in to Local-PVE in another tab, then reload this one.');
      return;
    }
    refreshVm();
    const id = window.setInterval(refreshVm, 3000);
    return () => window.clearInterval(id);
  }, [refreshVm]);

  // ── Screen: connected whenever the VM is running ──
  useEffect(() => {
    if (!running) {
      setConn({ kind: 'idle' });
      return;
    }
    let cancelled = false;
    let rfb: RFB | null = null;
    let closed = false; // noVNC logs an error when disconnect() is called twice

    const start = async () => {
      setConn((c) => (c.kind === 'retrying' ? c : { kind: 'connecting' }));
      try {
        const { data } = await api.post<{ port: string; ticket: string }>(
          isCt ? `${base}/vncproxy` : `/console/${encodeURIComponent(node)}/${vmid}/vncproxy`,
        );
        if (cancelled || !screenRef.current) return;
        // Read the ticket now: the API interceptor may have refreshed it during the POST.
        const ticket = localStorage.getItem('ticket') ?? '';
        const url =
          `${wsBase()}/ws/${isCt ? 'lxc-console' : 'console'}/${encodeURIComponent(node)}/${vmid}` +
          `?port=${encodeURIComponent(data.port)}&vncticket=${encodeURIComponent(data.ticket)}` +
          `&ticket=${encodeURIComponent(ticket)}`;
        // VNC password auth only uses `password`; the typings want all three fields.
        const credentials = { username: '', password: data.ticket, target: '' };
        rfb = new RFB(screenRef.current, url, { credentials, wsProtocols: ['binary'] });
        rfb.scaleViewport = true;
        rfb.background = '#000';
        rfbRef.current = rfb;

        rfb.addEventListener('connect', () => {
          if (cancelled) return;
          retriesRef.current = 0;
          setConn({ kind: 'connected' });
          rfb?.focus();
        });
        rfb.addEventListener('credentialsrequired', () => rfb?.sendCredentials(credentials));
        rfb.addEventListener('securityfailure', (e) => {
          cancelled = true; // don't retry a rejected login
          setConn({ kind: 'error', message: `VNC authentication failed${e.detail.reason ? `: ${e.detail.reason}` : ''}.` });
        });
        rfb.addEventListener('disconnect', () => {
          closed = true;
          if (cancelled) return;
          rfbRef.current = null;
          // The VM may be rebooting or shutting down: check, and retry while it still runs.
          refreshVm();
          if (retriesRef.current < MAX_RETRIES) {
            retriesRef.current += 1;
            setConn({ kind: 'retrying' });
            window.setTimeout(() => !cancelled && setConnectKey((k) => k + 1), 2000);
          } else {
            setConn({ kind: 'error', message: 'The console connection keeps dropping.' });
          }
        });
      } catch (err: any) {
        if (cancelled) return;
        const detail = err?.response?.data?.detail || err?.message || 'unknown error';
        setConn({ kind: 'error', message: `Could not start the console: ${detail}` });
      }
    };

    // Start one tick later: React StrictMode mounts, unmounts and remounts in development,
    // and each start opens a VNC session on Proxmox. The first timer is cleared, so only one does.
    const timer = window.setTimeout(start, 0);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
      rfbRef.current = null;
      try {
        if (!closed) rfb?.disconnect();
      } catch {
        // already closed
      }
    };
  }, [running, connectKey, node, vmid, refreshVm, isCt, base]);

  // ── Power actions ──
  const runAction = async (action: Action) => {
    setConfirming(null);
    setBusy(action);
    setNotice(null);
    try {
      // The VM route answers the UPID itself, the container route {upid}.
      const { data } = await api.post<string | { upid: string }>(`${base}/${action}`);
      const upid = typeof data === 'string' ? data : data.upid;
      let result: TaskStatus | null = null;
      for (let i = 0; i < 600; i++) { // up to 10 min (a guest shutdown can be slow)
        const { data } = await api.get<TaskStatus>(`/task/${encodeURIComponent(node)}/${upid}`);
        if (data.status === 'stopped') { result = data; break; }
        await sleep(1000);
      }
      if (!result) setNotice({ text: `The ${action} task is still running.`, error: false });
      else if (result.exitstatus !== 'OK') setNotice({ text: `${action} failed: ${result.exitstatus}`, error: true });
    } catch (err: any) {
      setNotice({ text: `${action} failed: ${err?.response?.data?.detail || err?.message}`, error: true });
    } finally {
      retriesRef.current = 0;
      await refreshVm();
      setBusy(null);
    }
  };

  const request = (action: Action) => {
    if (!canPower) return;
    if (confirms[action]) setConfirming(action);
    else runAction(action);
  };

  // While a task runs only Stop stays available (e.g. to end a shutdown the guest ignores).
  const can = (action: Action) => {
    if (!vm || (busy && !(action === 'stop' && busy !== 'stop'))) return false;
    if (action === 'start') return !running;
    if (action === 'resume') return paused;
    if (action === 'suspend') return running && !paused;
    if (action === 'stop') return running;
    return running && !paused; // shutdown, reboot, reset
  };

  const allItems: PopupMenuItem[] = [
    { key: 'start', label: 'Start', icon: Play, iconClassName: 'text-green-600', onSelect: () => request('start'), disabled: !can('start') },
    { key: 'shutdown', label: 'Shutdown', icon: Power, onSelect: () => request('shutdown'), disabled: !can('shutdown') },
    { key: 'reboot', label: 'Reboot', icon: RotateCw, onSelect: () => request('reboot'), disabled: !can('reboot') },
    paused
      ? { key: 'resume', label: 'Resume', icon: Play, onSelect: () => request('resume'), disabled: !can('resume') }
      : { key: 'suspend', label: 'Pause', icon: Pause, onSelect: () => request('suspend'), disabled: !can('suspend') },
    { key: 'reset', label: 'Reset', icon: RotateCcw, tone: 'danger', onSelect: () => request('reset'), disabled: !can('reset') },
    { key: 'stop', label: 'Stop', icon: Square, tone: 'danger', onSelect: () => request('stop'), disabled: !can('stop') },
  ];
  // Containers: no pause/resume or reset (Proxmox's LXC suspend is experimental).
  const menuItems = isCt ? allItems.filter((i) => ['start', 'shutdown', 'reboot', 'stop'].includes(i.key)) : allItems;

  // ── Header status ──
  const pill: { text: string; cls: string; spin?: boolean } = busy
    ? { text: ACTION_LABEL[busy], cls: 'bg-blue-50 border-blue-200 text-blue-700', spin: true }
    : vmError
      ? { text: 'Error', cls: 'bg-red-50 border-red-200 text-red-700' }
      : !vm
        ? { text: 'Checking…', cls: 'bg-blue-50 border-blue-200 text-blue-700', spin: true }
        : !running
          ? { text: 'Stopped', cls: 'bg-gray-100 border-gray-200 text-gray-600' }
          : paused
            ? { text: 'Paused', cls: 'bg-amber-50 border-amber-200 text-amber-700' }
            : conn.kind === 'connected'
              ? { text: 'Connected', cls: 'bg-green-50 border-green-200 text-green-700' }
              : conn.kind === 'error'
                ? { text: 'Error', cls: 'bg-red-50 border-red-200 text-red-700' }
                : { text: conn.kind === 'retrying' ? 'Reconnecting…' : 'Connecting…', cls: 'bg-blue-50 border-blue-200 text-blue-700', spin: true };

  const btn = 'inline-flex items-center gap-1.5 px-2.5 h-8 text-xs font-semibold rounded-md border border-gray-300 bg-gray-100 hover:bg-gray-200 disabled:opacity-40 disabled:cursor-not-allowed';

  return (
    <div className="h-screen flex flex-col bg-gray-50 text-gray-800">
      <header className="flex items-center gap-3 px-3 sm:px-4 h-12 shrink-0 bg-white border-b border-gray-200">
        <FiMonitor className="shrink-0 text-blue-600" aria-hidden="true" />
        <h1 className="min-w-0 truncate text-sm font-semibold">
          {label} <span className="font-normal text-gray-500">· {node}</span>
        </h1>
        <span role="status" className={`shrink-0 inline-flex items-center gap-1.5 text-xs font-medium px-2 py-0.5 rounded-full border ${pill.cls}`}>
          {pill.spin && <FiRefreshCw className="w-3 h-3 animate-spin" aria-hidden="true" />}
          {pill.text}
        </span>

        <div className="ml-auto flex items-center gap-2">
          {canPower && (
            <PopupMenu
              items={menuItems}
              triggerTitle="Power"
              triggerDisabled={!vm}
              triggerClassName={`${btn} aria-expanded:bg-gray-200`}
            >
              <PowerOff size={14} aria-hidden="true" /> Power <ChevronDown size={12} aria-hidden="true" />
            </PopupMenu>
          )}
          {!isCt && (
            <button
              type="button"
              className={btn}
              disabled={conn.kind !== 'connected'}
              onClick={() => rfbRef.current?.sendCtrlAltDel()}
              title="Send Ctrl+Alt+Del to the VM"
            >
              Ctrl+Alt+Del
            </button>
          )}
          <button
            type="button"
            className={`${btn} px-2`}
            onClick={() => screenRef.current?.parentElement?.requestFullscreen?.()}
            title="Full screen"
            aria-label="Full screen"
          >
            <FiMaximize className="w-4 h-4" aria-hidden="true" />
          </button>
        </div>
      </header>

      {confirming && confirms[confirming] && (() => {
        const c = confirms[confirming]!;
        return (
          <ConfirmActionDialog
            title={c.title}
            message={<><b>{label}</b>: {c.message}</>}
            confirmLabel={c.label}
            icon={c.icon}
            tone={c.tone}
            onConfirm={() => runAction(confirming)}
            onCancel={() => setConfirming(null)}
          />
        );
      })()}

      {notice && (
        <div
          className={`flex flex-wrap items-center gap-3 px-4 py-2 text-sm border-b animate-in fade-in slide-in-from-top-1 ${
            notice.error ? 'bg-red-50 border-red-200 text-red-800' : 'bg-blue-50 border-blue-200 text-blue-800'
          }`}
        >
          <span>{notice.text}</span>
          <button type="button" onClick={() => setNotice(null)} className={`ml-auto ${btn} h-7`}>Dismiss</button>
        </div>
      )}

      <main className="relative flex-1 min-h-0" style={{ background: '#000' }}>
        <div ref={screenRef} className="absolute inset-0" />

        {(vmError || (vm && !running) || (running && conn.kind === 'error')) && (
          <div className="absolute inset-0 flex items-center justify-center p-6">
            <div className="max-w-md w-full text-center px-6 py-5 rounded-xl border bg-white border-gray-200 shadow-lg animate-in fade-in zoom-in-95">
              {vmError ? (
                <p className="text-sm text-red-700">{vmError}</p>
              ) : !running ? (
                <>
                  <p className="text-base font-semibold text-gray-800">{noun} is stopped</p>
                  <p className="mt-1 text-sm text-gray-500">
                    {canPower
                      ? 'Start it to see its screen here.'
                      : 'Its screen shows here once an admin starts it.'}
                  </p>
                  {canPower && <button
                    type="button"
                    onClick={() => runAction('start')}
                    disabled={!can('start')}
                    className="mt-4 inline-flex items-center gap-2 px-4 h-9 rounded-lg text-sm font-semibold bg-green-600 text-white hover:bg-green-700 disabled:opacity-60 disabled:cursor-not-allowed"
                  >
                    {busy === 'start' ? <FiRefreshCw className="w-4 h-4 animate-spin" aria-hidden="true" /> : <Play size={16} aria-hidden="true" />}
                    {busy === 'start' ? 'Starting…' : `Start ${isCt ? 'container' : 'VM'}`}
                  </button>}
                </>
              ) : conn.kind === 'error' ? (
                <>
                  <p className="text-sm text-red-700">{conn.message}</p>
                  <button
                    type="button"
                    onClick={() => { retriesRef.current = 0; setConnectKey((k) => k + 1); }}
                    className="mt-4 inline-flex items-center gap-1.5 px-3 h-8 text-xs font-semibold rounded-md bg-blue-600 text-white hover:bg-blue-700"
                  >
                    <FiRefreshCw className="w-3.5 h-3.5" aria-hidden="true" /> Reconnect
                  </button>
                </>
              ) : null}
            </div>
          </div>
        )}
      </main>
    </div>
  );
};

export default ConsolePage;
