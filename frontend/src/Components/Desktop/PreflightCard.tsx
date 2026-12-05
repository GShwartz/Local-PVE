import type { ReactNode } from 'react';
import { AlertTriangle, HelpCircle, Info, MonitorOff, MonitorX, Power, RefreshCw, ShieldAlert, UserCheck, Users, WifiOff } from 'lucide-react';
import type { LucideIcon } from 'lucide-react';
import { formatFingerprint, sessionLine, type Preflight, type RdpSessionInfo } from './desktopApi';

/*
 * The pre-flight result as a card (docs/REMOTE_DESKTOP_DESIGN.md §16.6.5), for every verdict that
 * stops a connection. Only `ok` shows the credentials form (with PreflightNotes above it). On the direct
 * path (a VM without an agent) anyone signed in, or an unreadable list, refuses: the user's decision
 * (2026-12-05) replaces the contract's `confirm_needed` "Connect anyway" with DirectSignedInCard.
 */

type Tone = 'info' | 'warning' | 'danger';

export const Card = ({
  icon: Icon, tone = 'info', title, children, actions, labelId,
}: {
  icon: LucideIcon; tone?: Tone; title: string; children?: ReactNode; actions?: ReactNode; labelId: string;
}) => (
  <section className="lp-desktop-card" data-tone={tone} aria-labelledby={labelId}>
    <div className="lp-desktop-card-head">
      <span className="lp-desktop-card-icon" aria-hidden="true"><Icon size={18} /></span>
      <h2 id={labelId}>{title}</h2>
    </div>
    {children && <div className="lp-desktop-card-body">{children}</div>}
    {actions && <div className="lp-desktop-card-actions">{actions}</div>}
  </section>
);

export const Btn = ({
  children, onClick, tone = 'neutral', busy, disabled, type = 'button', autoFocus,
}: {
  children: ReactNode; onClick?: () => void; tone?: 'primary' | 'neutral' | 'warning'; busy?: boolean;
  disabled?: boolean; type?: 'button' | 'submit'; autoFocus?: boolean;
}) => (
  <button
    type={type}
    className="lp-desktop-btn"
    data-tone={tone}
    onClick={onClick}
    disabled={disabled || busy}
    aria-busy={busy || undefined}
    autoFocus={autoFocus}
  >
    {busy && <RefreshCw size={14} className="animate-spin" aria-hidden="true" />}
    {children}
  </button>
);

/** Refused because someone is Active on the machine (D3): one line per blocking session. */
export const RefusedCard = ({ name, sessions, onRetry }: { name: string; sessions: RdpSessionInfo[]; onRetry: () => void }) => (
  <Card icon={Users} tone="danger" labelId="desktop-card-title" title={`Someone is using ${name}`}
    actions={<Btn tone="primary" onClick={onRetry}><RefreshCw size={14} aria-hidden="true" /> Retry</Btn>}>
    {sessions.length > 0 && (
      <ul className="lp-desktop-list">
        {sessions.map((s) => <li key={`${s.id}-${s.user}`}>{sessionLine(s)}</li>)}
      </ul>
    )}
    <p>Remote Desktop would take over or disconnect it. Try again when they're done.</p>
  </Card>
);

const CONSOLE_REASON: Record<string, string> = {
  vm_not_running: "The VM isn't running, so Remote Desktop can't reach it.",
  no_rdp: 'No agent and no reachable Remote Desktop.',
  home_edition: "Windows Home can't host Remote Desktop.",
};

interface PreflightCardProps {
  preflight: Preflight;
  name: string;
  isVm: boolean;
  onRetry: () => void;
  onOpenConsole: () => void;
  onEnableRdp: () => void;
  enableBusy: boolean;
  enableError: string | null;
  onTakeover: () => void;
  retrying: boolean;
}

const PreflightCard = ({
  preflight: p, name, isVm, onRetry, onOpenConsole, onEnableRdp, enableBusy, enableError, onTakeover, retrying,
}: PreflightCardProps) => {
  if (isDirectRefusal(p)) {
    return <DirectSignedInCard preflight={p} name={name} onRetry={onRetry} onOpenConsole={onOpenConsole} retrying={retrying} />;
  }
  const retry = (
    <Btn onClick={onRetry} busy={retrying}>{!retrying && <RefreshCw size={14} aria-hidden="true" />} Retry</Btn>
  );
  const consoleBtn = isVm && (
    <Btn tone="primary" onClick={onOpenConsole}><MonitorX size={14} aria-hidden="true" /> Open the console</Btn>
  );

  if (p.route === 'console') {
    return (
      <Card icon={MonitorOff} labelId="desktop-card-title" title="Remote Desktop isn't available"
        actions={<>{consoleBtn}{retry}</>}>
        <p>{CONSOLE_REASON[p.console_reason ?? 'no_rdp'] ?? CONSOLE_REASON.no_rdp}</p>
        {isVm && <p className="lp-desktop-muted">Use the VM console instead.</p>}
      </Card>
    );
  }

  switch (p.verdict) {
    case 'home_edition':
      return (
        <Card icon={MonitorOff} labelId="desktop-card-title" title="Remote Desktop isn't available"
          actions={consoleBtn || retry}>
          <p>Windows Home can't host Remote Desktop.</p>
          {isVm && <p className="lp-desktop-muted">For a VM, use the console.</p>}
        </Card>
      );
    case 'not_supported':
      return (
        <Card icon={AlertTriangle} tone="warning" labelId="desktop-card-title" title="The agent can't open Remote Desktop"
          actions={retry}>
          <p>Update the agent to 2.6.0 or later to use Remote Desktop.</p>
        </Card>
      );
    case 'agent_offline':
      return (
        <Card icon={WifiOff} tone="warning" labelId="desktop-card-title" title="The agent is offline" actions={retry}>
          <p>The agent is offline.{isVm ? ' The VM console still works.' : ''}</p>
          {isVm && <div className="lp-desktop-card-actions">{consoleBtn}</div>}
        </Card>
      );
    case 'rdp_disabled':
      return (
        <Card icon={Power} tone="warning" labelId="desktop-card-title" title={`Remote Desktop is off on ${name}.`}
          actions={<>
            {p.can_enable_rdp && (
              <Btn tone="primary" onClick={onEnableRdp} busy={enableBusy}>Enable Remote Desktop (local only)</Btn>
            )}
            {retry}
          </>}>
          {p.can_enable_rdp && (
            <p className="lp-desktop-muted">
              Turns on the Remote Desktop service without opening the firewall; only the agent's tunnel can reach it.
            </p>
          )}
          {enableError && <p role="alert" className="lp-desktop-error">{enableError}</p>}
        </Card>
      );
    case 'rdp_not_listening':
      return (
        <Card icon={AlertTriangle} tone="warning" labelId="desktop-card-title" title="Remote Desktop isn't listening" actions={retry}>
          <p>Remote Desktop is on but not listening (is the Remote Desktop Services service running?).</p>
        </Card>
      );
    case 'session_active':
      return <RefusedCard name={name} sessions={p.blocking} onRetry={onRetry} />;
    case 'in_use': {
      const u = p.in_use;
      const since = u?.since ? new Date(u.since).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) : '';
      return (
        <Card icon={UserCheck} tone="warning" labelId="desktop-card-title" title="Another admin is connected"
          actions={<><Btn tone="warning" onClick={onTakeover}>Take over</Btn>{retry}</>}>
          <p>{u?.by ?? 'Another admin'} is viewing this machine{since ? ` (since ${since})` : ''}.</p>
        </Card>
      );
    }
    case 'no_route':
      return (
        <Card icon={MonitorOff} labelId="desktop-card-title" title="Remote Desktop isn't available"
          actions={<>{consoleBtn}{retry}</>}>
          <p>{CONSOLE_REASON[p.console_reason ?? 'no_rdp'] ?? CONSOLE_REASON.no_rdp}</p>
        </Card>
      );
    default:
      // A verdict this page doesn't know: refuse, conservatively.
      return (
        <Card icon={HelpCircle} tone="warning" labelId="desktop-card-title" title="Remote Desktop isn't available"
          actions={<>{consoleBtn}{retry}</>}>
          <p>The backend refused the connection ({String(p.verdict)}).</p>
        </Card>
      );
  }
};

export default PreflightCard;

/** Informational lines above the credentials form (`ok`). */
export const PreflightNotes = ({ preflight: p }: { preflight: Preflight }) => {
  const disconnected = (p.rdp?.sessions ?? []).filter((s) => s.state === 'disconnected');
  return (
    <ul className="lp-desktop-notes">
      {disconnected.map((s) => (
        <li key={`${s.id}-${s.user}`}>
          <Info size={14} aria-hidden="true" />
          <span>{s.user} has a disconnected session; signing in as {s.user} resumes it.</span>
        </li>
      ))}
      <li>
        <ShieldAlert size={14} aria-hidden="true" />
        {p.cert ? (
          <span>
            Certificate{' '}
            <code className="lp-desktop-fp" title={formatFingerprint(p.cert.sha256)}>{p.cert.sha256.slice(0, 16)}</code>
            {p.cert.subject ? <> ({p.cert.subject})</> : null}
            {p.cert.trusted_by ? <>, trusted by {p.cert.trusted_by}</> : <>, remembered on first use</>}
          </span>
        ) : (
          <span>First connection: the certificate will be remembered.</span>
        )}
      </li>
    </ul>
  );
};

/**
 * Direct LAN path (a VM without an agent): refused while anyone is signed in, or when the list of
 * signed-in users can't be read (the user's decision; overrides the contract's "Connect anyway").
 */
export const isDirectRefusal = (p: Preflight) =>
  p.verdict === 'users_signed_in' || (p.route === 'direct' && (
    p.verdict === 'confirm_needed' || p.verdict === 'session_active'
    || !p.direct || p.direct.signed_in === null || p.direct.signed_in.length > 0
  ));

export const DirectSignedInCard = ({
  preflight: p, name, onRetry, onOpenConsole, retrying,
}: { preflight: Preflight; name: string; onRetry: () => void; onOpenConsole: () => void; retrying: boolean }) => {
  const users = p.direct?.signed_in ?? null;
  return (
    <Card icon={Users} tone="danger" labelId="desktop-card-title"
      title={users && users.length ? `Someone is signed in on ${name}` : `Can't check who is signed in on ${name}`}
      actions={<>
        <Btn tone="primary" onClick={onOpenConsole}><MonitorX size={14} aria-hidden="true" /> Open the console</Btn>
        <Btn onClick={onRetry} busy={retrying}>{!retrying && <RefreshCw size={14} aria-hidden="true" />} Retry</Btn>
      </>}>
      {users && users.length > 0 ? (
        <ul className="lp-desktop-list">
          {users.map((u, i) => <li key={`${u.domain ?? ''}/${u.user}-${i}`}>{u.domain ? `${u.domain}\\${u.user}` : u.user} is signed in</li>)}
        </ul>
      ) : (
        <p>The VM's guest agent couldn't list the signed-in users.</p>
      )}
      <p>
        Without an agent on the VM, Remote Desktop can't tell whether they are using it, so it doesn't connect while
        anyone is signed in. Install the Local-PVE agent on the VM for the precise check, or use the console.
      </p>
    </Card>
  );
};
