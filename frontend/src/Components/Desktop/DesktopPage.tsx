import { useCallback, useEffect, useRef, useState } from 'react';
import { FiMonitor } from 'react-icons/fi';
import { AlertTriangle, Check, Loader2, Lock, RefreshCw, ShieldX } from 'lucide-react';
import { startTicketRenewal } from '../../api';
import { markActive } from '../../idleLogout';
import ConfirmActionDialog from '../TableComponents/ActionButtons/ConfirmActionDialog';
import CertTrustDialog from './CertTrustDialog';
import CredentialsForm from './CredentialsForm';
import DesktopToolbar, { type DotState } from './DesktopToolbar';
import PreflightCard, { Btn, Card, PreflightNotes, RefusedCard, isDirectRefusal } from './PreflightCard';
import {
  VERDICT_CODES, closeSession, createSession, desktopError, enableRdp, getPreflight, getSession, heartbeat,
  isCloseReason, isPlainRemote, reasonText, type CloseReason, type CreatedSession, type DesktopTarget, type Preflight,
  type RdpSessionInfo,
} from './desktopApi';
import { RDP_ERROR_KIND, clampDesktopSize, isRdpConnectError, type RdpEngine } from './rdpEngine';
import '../../CSS/desktop.css';
import { useAccess } from '../../access';

/*
 * Remote Desktop in its own tab (docs/REMOTE_DESKTOP_DESIGN.md §16.6), opened by openDesktop:
 *   /?desktop=agent&agent=<id>&name=…   or   /?desktop=vm&node=…&vmid=…&name=…
 *
 * loading (GET /desktop/preflight) → blocked (a card) or credentials → connecting (POST
 * /desktop/sessions, then the RDP engine) → connected → ended (reason + Reconnect).
 *
 * The RDP client sits behind the engine seam (rdpEngine.ts); ironEngine.ts (IronRDP + WASM) is
 * imported only when Connect is clicked. Credentials live in this component's state for one attempt:
 * the password is cleared as soon as the connect resolves or fails, and nothing is stored.
 */

type Step = 'create' | 'tunnel' | 'signin';
type Phase =
  | { kind: 'loading' }
  | { kind: 'fatal'; text: string; retry: boolean }
  | { kind: 'blocked' }
  | { kind: 'refused'; sessions: RdpSessionInfo[] }
  | { kind: 'credentials' }
  | { kind: 'connecting'; step: Step }
  | { kind: 'connected' }
  | { kind: 'ended'; text: string };

const STEP_TEXT: Record<Step, string> = {
  create: 'Creating session…', tunnel: 'Opening the tunnel…', signin: 'Signing in…',
};
const STEPS: Step[] = ['create', 'tunnel', 'signin'];

const HEARTBEAT_MS = 60_000;
const IDLE_MS = 30 * 60_000;
const MARK_ACTIVE_MS = 30_000;
const LIVE_POLL_MS = 700;

const WRONG_LOGIN = 'Wrong user name or password, or this account may not sign in over Remote Desktop.';
const ACCESS_DENIED = "This account isn't allowed to use Remote Desktop (add it to Remote Desktop Users).";
const PROXY_CONNECT = "Can't reach the backend's desktop relay.";
const TAKEN_OVER_TEXT = 'Another user connected to the server';

// Only `ok` opens the form. `confirm_needed` (direct path, someone may be signed in) is refused: the
// user decided that the no-agent path never connects while anyone is signed in (overrides §16.6.5).
const isBlockedVerdict = (p: Preflight) => p.route === 'console' || p.verdict !== 'ok' || isDirectRefusal(p);

/** Map a gateway's RDCleanPath error (when the session record can't be read) to a close reason. */
const reasonFromDetails = (d: { httpStatusCode?: number; errorCode?: number } | undefined): CloseReason => {
  if (d?.httpStatusCode === 403) return 'expired';
  if (d?.httpStatusCode === 423) return 'session_active';
  if (d?.httpStatusCode === 495) return 'cert_mismatch';
  if (d?.errorCode === 103) return 'unreachable';
  if (d?.errorCode === 105) return 'tls_failed';
  if (d?.errorCode === 2) return 'negotiation_failed';
  return 'failed';
};

const DesktopPage = ({ target }: { target: DesktopTarget }) => {
  const rootRef = useRef<HTMLDivElement>(null);
  const hostRef = useRef<HTMLDivElement>(null);
  const engineRef = useRef<RdpEngine | null>(null);
  const sessionIdRef = useRef<string | null>(null);
  const attemptRef = useRef(0);
  const finishedRef = useRef(0); // the attempt whose outcome is already shown
  const heartbeatRef = useRef<number | undefined>(undefined);
  const lastInputRef = useRef(Date.now());

  // Remote desktop to a VM or through an agent: each is its own permission (admins have both). The backend checks too.
  const { can } = useAccess();
  const allowed = can(target.kind === 'vm' ? 'vm.desktop' : 'agent.desktop');
  const [hasTicket] = useState(() => !!localStorage.getItem('ticket'));
  const [phase, setPhase] = useState<Phase>({ kind: 'loading' });
  const [preflight, setPreflight] = useState<Preflight | null>(null);
  const [retrying, setRetrying] = useState(false);
  const [enableBusy, setEnableBusy] = useState(false);
  const [enableError, setEnableError] = useState<string | null>(null);
  const [username, setUsername] = useState('');
  const [domain, setDomain] = useState('');
  const [password, setPassword] = useState('');
  const [takeover, setTakeover] = useState<{ by: string } | null>(null);
  const [confirmTakeover, setConfirmTakeover] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  const [cert, setCert] = useState<{ targetKey: string; pinned: string | null; presented: string | null } | null>(null);
  const [wsUrl, setWsUrl] = useState<string | null>(null);
  const [scale, setScale] = useState<'fit' | 'real'>('fit');
  const [clipboardOn, setClipboardOn] = useState(() => window.isSecureContext);
  const [fullscreen, setFullscreen] = useState(false);
  const [announce, setAnnounce] = useState('');

  const name = target.name || preflight?.target.name
    || (target.kind === 'vm' ? `VM ${target.vmid}` : 'agent');
  const isVm = target.kind === 'vm';

  useEffect(() => { document.title = `Desktop · ${name}`; }, [name]);

  // ── Pre-flight ──
  const loadPreflight = useCallback(async (opts: { quiet?: boolean } = {}) => {
    if (!opts.quiet) setRetrying(true);
    try {
      const p = await getPreflight(target);
      setPreflight(p);
      setPhase(isBlockedVerdict(p) ? { kind: 'blocked' } : { kind: 'credentials' });
      return p;
    } catch (err) {
      const e = desktopError(err);
      const refused = e.code === 'forbidden' || e.code === 'not_admin';
      setPhase({ kind: 'fatal', text: e.message, retry: !refused });
      return null;
    } finally {
      setRetrying(false);
    }
  }, [target]);

  useEffect(() => {
    if (!allowed || !hasTicket) return;
    void loadPreflight({ quiet: true });
  }, [allowed, hasTicket, loadPreflight]);

  // Keep the ticket fresh while this tab is open (the heartbeat sends the current one).
  useEffect(() => {
    if (!allowed || !hasTicket) return;
    return startTicketRenewal();
  }, [allowed, hasTicket]);

  // ── Session teardown ──
  const stopHeartbeat = () => {
    window.clearInterval(heartbeatRef.current);
    heartbeatRef.current = undefined;
  };

  const disposeEngine = () => {
    const e = engineRef.current;
    engineRef.current = null;
    try { e?.dispose(); } catch { /* already gone */ }
  };

  /** Show the outcome of `attempt` once; later signals for the same attempt are ignored. */
  const finish = useCallback((attempt: number, next: Phase) => {
    if (finishedRef.current >= attempt) return;
    finishedRef.current = attempt;
    stopHeartbeat();
    disposeEngine();
    setPassword('');
    setPhase(next);
    if (next.kind === 'ended') setAnnounce(next.text);
  }, []);

  /** End the current attempt from this side: shut the engine down and show `reason`. */
  const endLocally = useCallback((reason: CloseReason, del?: 'viewer_closed' | 'idle') => {
    const attempt = attemptRef.current;
    const id = sessionIdRef.current;
    if (del && id) {
      // DELETE first, engine after: shutdown() makes Windows drop the connection at once, and the backend
      // would record that as target_closed before the DELETE's reason arrives (seen in the VM test).
      const engine = engineRef.current;
      engineRef.current = null; // finish() must not dispose it before the DELETE is done
      finish(attempt, { kind: 'ended', text: reasonText(reason) });
      void closeSession(id, del).catch(() => { /* the WS close ends it anyway */ }).finally(() => {
        try { engine?.shutdown(); } catch { /* gone */ }
        try { engine?.dispose(); } catch { /* gone */ }
      });
      return;
    }
    try { engineRef.current?.shutdown(); } catch { /* not connected */ }
    finish(attempt, { kind: 'ended', text: reasonText(reason) });
  }, [finish]);

  /** Read the session record and turn its reason into the next phase. */
  const phaseFromRecord = useCallback(async (
    id: string | null, fallback: () => Phase,
  ): Promise<Phase> => {
    if (!id) return fallback();
    try {
      const rec = await getSession(id);
      if (rec.state !== 'closed' || !isCloseReason(rec.reason)) return fallback();
      if (rec.reason === 'session_active') return { kind: 'refused', sessions: rec.sessions ?? [] };
      if (rec.reason === 'cert_mismatch' && rec.cert?.presented_sha256) {
        setCert({
          targetKey: rec.target?.key ?? preflight?.target.key ?? '',
          pinned: rec.cert.pinned_sha256 ?? preflight?.cert?.sha256 ?? null,
          presented: rec.cert.presented_sha256,
        });
        return { kind: 'credentials' };
      }
      return { kind: 'ended', text: reasonText(rec.reason, rec.message) };
    } catch {
      return fallback();
    }
  }, [preflight]);

  // ── Connect ──
  const connect = async () => {
    if (!preflight) return;
    const attempt = attemptRef.current + 1;
    attemptRef.current = attempt;
    const pw = password;
    setFormError(null);
    setCert(null);
    setPhase({ kind: 'connecting', step: 'create' });
    setAnnounce(STEP_TEXT.create);

    let created: CreatedSession;
    try {
      created = await createSession(target, {
        takeover: !!takeover,
        ackUnknownSessions: false, // never: see isBlockedVerdict
      });
    } catch (err) {
      if (finishedRef.current >= attempt) return;
      finishedRef.current = attempt;
      setPassword('');
      const e = desktopError(err);
      if (e.code && VERDICT_CODES.has(e.code)) {
        // Something changed since the pre-flight: show its card again.
        const p = await loadPreflight({ quiet: true });
        if (p && !isBlockedVerdict(p)) setFormError(e.message);
      } else {
        setPhase({ kind: 'credentials' });
        setFormError(e.message);
      }
      return;
    }
    if (finishedRef.current >= attempt) return; // cancelled meanwhile
    sessionIdRef.current = created.session_id;
    setWsUrl(created.ws_url);
    setTakeover(null);

    // Heartbeat with the current ticket from `connecting` until the end.
    stopHeartbeat();
    heartbeatRef.current = window.setInterval(async () => {
      if (attemptRef.current !== attempt) return;
      try {
        const hb = await heartbeat(created.session_id);
        if (hb.state === 'closed') {
          try { engineRef.current?.shutdown(); } catch { /* gone */ }
          finish(attempt, { kind: 'ended', text: reasonText(isCloseReason(hb.reason) ? hb.reason : 'target_closed') });
        }
      } catch (err) {
        const st = desktopError(err).status;
        if (st === 401 || st === 403) endLocally('revoked');
      }
    }, HEARTBEAT_MS);

    setPhase({ kind: 'connecting', step: 'tunnel' });
    setAnnounce(STEP_TEXT.tunnel);

    let engine: RdpEngine;
    try {
      const { createEngine } = await import('./ironEngine');
      if (!hostRef.current) throw new Error('no screen');
      engine = await createEngine(hostRef.current);
    } catch (err) {
      finish(attempt, { kind: 'ended', text: reasonText('failed', `couldn't load the remote desktop viewer (${(err as Error)?.message ?? err})`) });
      return;
    }
    if (finishedRef.current >= attempt) { engine.dispose(); return; }
    engineRef.current = engine;

    // The gateway marks the session live once the target answered: then CredSSP signs in.
    const poll = window.setInterval(async () => {
      try {
        const rec = await getSession(created.session_id);
        if (rec.state === 'live' && finishedRef.current < attempt) {
          setPhase((ph) => (ph.kind === 'connecting' ? { kind: 'connecting', step: 'signin' } : ph));
          setAnnounce(STEP_TEXT.signin);
          window.clearInterval(poll);
        } else if (rec.state === 'closed') window.clearInterval(poll);
      } catch { window.clearInterval(poll); }
    }, LIVE_POLL_MS);

    const host = hostRef.current!;
    const size = clampDesktopSize(host.clientWidth, host.clientHeight);
    const t = created.target ?? preflight.target;
    const port = created.route === 'agent' ? (created.preflight?.rdp?.port ?? preflight.rdp?.port ?? 3389) : 3389;
    const destination = `${(created.route === 'agent' && t.hostname) || t.name || name}:${port}`;

    try {
      const session = await engine.connect({
        wsUrl: created.ws_url, token: created.token, username: username.trim(), password: pw,
        domain: domain.trim(), destination, width: size.width, height: size.height,
      });
      window.clearInterval(poll);
      setPassword('');
      if (finishedRef.current >= attempt) { engine.shutdown(); return; }
      setPhase({ kind: 'connected' });
      setAnnounce(`Connected to ${name}.`);
      lastInputRef.current = Date.now();
      engine.setScale(scale);
      engine.setClipboard(window.isSecureContext && clipboardOn);
      engine.focus();

      const { reason } = await session.ended;
      if (finishedRef.current >= attempt) return;
      if (reason.includes(TAKEN_OVER_TEXT)) {
        finish(attempt, { kind: 'ended', text: reasonText('taken_over') });
        return;
      }
      const next = await phaseFromRecord(created.session_id, () => ({ kind: 'ended', text: reasonText('target_closed') }));
      finish(attempt, next);
    } catch (err) {
      window.clearInterval(poll);
      setPassword('');
      if (finishedRef.current >= attempt) return;
      const e = isRdpConnectError(err) ? err : { kind: RDP_ERROR_KIND.General, message: String((err as Error)?.message ?? err) };
      switch (e.kind) {
        case RDP_ERROR_KIND.LogonFailure:
        case RDP_ERROR_KIND.WrongPassword:
          finish(attempt, { kind: 'credentials' });
          setFormError(WRONG_LOGIN);
          return;
        case RDP_ERROR_KIND.AccessDenied:
          finish(attempt, { kind: 'credentials' });
          setFormError(ACCESS_DENIED);
          return;
        case RDP_ERROR_KIND.ProxyConnect:
          finish(attempt, { kind: 'ended', text: PROXY_CONNECT });
          return;
        case RDP_ERROR_KIND.NegotiationFailure:
          finish(attempt, { kind: 'ended', text: reasonText('negotiation_failed') });
          return;
        case RDP_ERROR_KIND.RDCleanPath: {
          const fallback = (): Phase => {
            const r = reasonFromDetails(e.rdcleanpath);
            if (r === 'session_active') return { kind: 'refused', sessions: [] };
            return { kind: 'ended', text: reasonText(r) };
          };
          finish(attempt, await phaseFromRecord(created.session_id, fallback));
          return;
        }
        default:
          finish(attempt, await phaseFromRecord(created.session_id, () => ({ kind: 'ended', text: reasonText('failed', e.message) })));
      }
    }
  };

  // ── Input on the screen: markActive (main tab's idle logout) and our own 30-min idle close ──
  const connected = phase.kind === 'connected';
  useEffect(() => {
    const host = hostRef.current;
    if (!connected || !host) return;
    let lastMark = 0;
    const onInput = () => {
      const now = Date.now();
      lastInputRef.current = now;
      if (now - lastMark >= MARK_ACTIVE_MS) { lastMark = now; markActive(); }
    };
    const events = ['pointerdown', 'pointermove', 'keydown', 'wheel', 'touchstart'] as const;
    const opts: AddEventListenerOptions = { capture: true, passive: true };
    events.forEach((ev) => host.addEventListener(ev, onInput, opts));
    const idle = window.setInterval(() => {
      if (Date.now() - lastInputRef.current >= IDLE_MS) endLocally('idle', 'idle');
    }, 30_000);
    return () => {
      events.forEach((ev) => host.removeEventListener(ev, onInput, opts));
      window.clearInterval(idle);
    };
  }, [connected, endLocally]);

  // Leaving the tab: shut the engine down (the browser WS closing makes the backend close the session).
  useEffect(() => {
    const onPageHide = () => { try { engineRef.current?.shutdown(); } catch { /* gone */ } };
    window.addEventListener('pagehide', onPageHide);
    return () => {
      window.removeEventListener('pagehide', onPageHide);
      stopHeartbeat();
      try { engineRef.current?.shutdown(); } catch { /* gone */ }
      disposeEngine();
    };
  }, []);

  // ── Full screen ──
  useEffect(() => {
    const onChange = () => setFullscreen(document.fullscreenElement === rootRef.current);
    document.addEventListener('fullscreenchange', onChange);
    return () => document.removeEventListener('fullscreenchange', onChange);
  }, []);
  const toggleFullscreen = () => {
    if (document.fullscreenElement) void document.exitFullscreen?.();
    else void rootRef.current?.requestFullscreen?.().catch(() => { /* refused */ });
    engineRef.current?.focus();
  };

  const onScale = (s: 'fit' | 'real') => {
    setScale(s);
    engineRef.current?.setScale(s);
    engineRef.current?.focus();
  };
  const onClipboard = (on: boolean) => {
    setClipboardOn(on);
    engineRef.current?.setClipboard(window.isSecureContext && on);
  };

  const reconnect = () => {
    setFormError(null);
    setCert(null);
    if (preflight && !isBlockedVerdict(preflight)) setPhase({ kind: 'credentials' });
    else void loadPreflight();
  };

  const openConsole = () => {
    if (target.kind !== 'vm') return;
    const params = new URLSearchParams({ console: String(target.vmid), node: target.node });
    if (target.name) params.set('name', target.name);
    window.location.replace(`/?${params}`);
  };

  const doEnableRdp = async () => {
    const agentId = preflight?.agent?.id ?? (target.kind === 'agent' ? target.agentId : null);
    if (!agentId) return;
    setEnableBusy(true);
    setEnableError(null);
    try {
      await enableRdp(agentId);
      await loadPreflight({ quiet: true });
    } catch (err) {
      setEnableError(desktopError(err).message);
    } finally {
      setEnableBusy(false);
    }
  };

  // ── Render ──
  const dot: DotState = phase.kind === 'connected' ? 'connected'
    : phase.kind === 'connecting' || phase.kind === 'loading' ? 'connecting'
      : phase.kind === 'fatal' ? 'error'
        : phase.kind === 'ended' ? 'ended' : 'idle';
  const screenLive = phase.kind === 'connecting' || phase.kind === 'connected';

  let overlay: React.ReactNode = null;
  if (!allowed) {
    overlay = (
      <Card icon={Lock} labelId="desktop-card-title" title="You don't have permission for Remote Desktop">
        <p>Ask an administrator to allow you Remote Desktop{isVm ? ' to VMs' : ' through agents'}, or to connect to {name} for you.</p>
      </Card>
    );
  } else if (!hasTicket) {
    overlay = (
      <Card icon={Lock} labelId="desktop-card-title" title="Not signed in">
        <p>Not logged in. Log in to Local-PVE in another tab, then reload this one.</p>
      </Card>
    );
  } else if (phase.kind === 'loading') {
    overlay = (
      <p className="lp-desktop-loading" role="status">
        <Loader2 size={18} className="animate-spin" aria-hidden="true" /> Checking {name}…
      </p>
    );
  } else if (phase.kind === 'fatal') {
    overlay = (
      <Card icon={ShieldX} tone="danger" labelId="desktop-card-title" title="Can't open Remote Desktop"
        actions={phase.retry && <Btn onClick={() => void loadPreflight()} busy={retrying}>Retry</Btn>}>
        <p>{phase.text}</p>
      </Card>
    );
  } else if (phase.kind === 'blocked' && preflight) {
    overlay = (
      <PreflightCard
        preflight={preflight}
        name={name}
        isVm={isVm}
        onRetry={() => void loadPreflight()}
        retrying={retrying}
        onOpenConsole={openConsole}
        onEnableRdp={() => void doEnableRdp()}
        enableBusy={enableBusy}
        enableError={enableError}
        onTakeover={() => setConfirmTakeover(true)}
      />
    );
    if (preflight.verdict === 'in_use' && preflight.route !== 'console' && takeover) {
      overlay = null; // replaced by the form below
    }
  } else if (phase.kind === 'refused') {
    overlay = <RefusedCard name={name} sessions={phase.sessions} onRetry={() => void loadPreflight()} />;
  } else if (phase.kind === 'connecting') {
    const current = STEPS.indexOf(phase.step);
    overlay = (
      <section className="lp-desktop-card lp-desktop-progress" aria-labelledby="desktop-progress-title">
        <h2 id="desktop-progress-title" className="sr-only">Connecting to {name}</h2>
        <ol>
          {STEPS.map((s, i) => (
            <li key={s} data-state={i < current ? 'done' : i === current ? 'current' : 'pending'}
              aria-current={i === current ? 'step' : undefined}>
              {i < current ? <Check size={14} aria-hidden="true" />
                : i === current ? <Loader2 size={14} className="animate-spin" aria-hidden="true" />
                  : <span className="lp-desktop-step-dot" aria-hidden="true" />}
              {STEP_TEXT[s]}
            </li>
          ))}
        </ol>
      </section>
    );
  } else if (phase.kind === 'ended') {
    overlay = (
      <Card icon={FiMonitorIcon} labelId="desktop-card-title" title={`Not connected to ${name}`}
        actions={<Btn tone="primary" onClick={reconnect} autoFocus><RefreshCw size={14} aria-hidden="true" /> Reconnect</Btn>}>
        <p className="lp-desktop-ended-text">{phase.text}</p>
      </Card>
    );
  }

  const showForm = allowed && hasTicket && preflight && (
    phase.kind === 'credentials'
    || (phase.kind === 'blocked' && preflight.verdict === 'in_use' && preflight.route !== 'console' && !!takeover)
  );
  if (showForm) {
    overlay = (
      <CredentialsForm
        name={name}
        username={username}
        domain={domain}
        password={password}
        onUsername={setUsername}
        onDomain={setDomain}
        onPassword={setPassword}
        takeoverFrom={takeover?.by ?? null}
        error={formError}
        busy={false}
        onSubmit={() => void connect()}
        notes={<PreflightNotes preflight={preflight} />}
      />
    );
  }

  return (
    <div ref={rootRef} className="lp-desktop">
      {isPlainRemote(wsUrl) && (
        <p className="lp-desktop-plain" role="note">
          <AlertTriangle size={15} aria-hidden="true" />
          This connection isn't encrypted: the screen and your keystrokes cross the network in clear text.
        </p>
      )}
      <DesktopToolbar
        name={name}
        dot={dot}
        connected={connected}
        canDisconnect={phase.kind === 'connected' || phase.kind === 'connecting'}
        scale={scale}
        onScale={onScale}
        onCtrlAltDel={() => { engineRef.current?.ctrlAltDel(); engineRef.current?.focus(); }}
        onMetaKey={() => { engineRef.current?.metaKey(); engineRef.current?.focus(); }}
        fullscreen={fullscreen}
        onFullscreen={toggleFullscreen}
        onDisconnect={() => endLocally('viewer_closed', 'viewer_closed')}
        clipboardAvailable={window.isSecureContext}
        clipboardOn={clipboardOn}
        onClipboard={onClipboard}
      />
      <p role="status" className="sr-only">{announce}</p>

      <main className="lp-desktop-main" data-live={screenLive || undefined}>
        <div ref={hostRef} id="desktop-screen" className="lp-desktop-screen" data-visible={connected || undefined} />
        {overlay && <div className="lp-desktop-overlay">{overlay}</div>}
      </main>

      {confirmTakeover && preflight?.in_use && (
        <ConfirmActionDialog
          title="Take over this session?"
          message={`${preflight.in_use.by}'s viewer will be disconnected. This is recorded in the audit log.`}
          confirmLabel="Take over"
          icon={FiMonitor}
          tone="warning"
          onConfirm={() => {
            setConfirmTakeover(false);
            setTakeover({ by: preflight.in_use!.by });
          }}
          onCancel={() => setConfirmTakeover(false)}
        />
      )}

      {cert && (
        <CertTrustDialog
          name={name}
          targetKey={cert.targetKey}
          pinned={cert.pinned}
          presented={cert.presented}
          onTrusted={() => {
            setCert(null);
            setFormError(null);
            void loadPreflight({ quiet: true });
          }}
          onCancel={() => {
            setCert(null);
            setPhase({ kind: 'ended', text: reasonText('cert_mismatch') });
          }}
        />
      )}
    </div>
  );
};

const FiMonitorIcon = FiMonitor as unknown as import('lucide-react').LucideIcon;

export default DesktopPage;
