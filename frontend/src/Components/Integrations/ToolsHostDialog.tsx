import { useEffect, useId, useMemo, useRef, useState, type FormEvent, type ReactNode } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Ban, CheckCircle2, CircleAlert, Eye, EyeOff, Loader2, Play, Rocket, Trash2, X } from 'lucide-react';
import '../../CSS/agent-settings.css';
import '../../CSS/tools-host.css';
import CopyButton from '../Agents/CopyButton';
import { agentsKey, fetchAgents } from '../Agents/agentsApi';
import { useUserInvalidAria } from '../Settings/AgentsSettings';
import ConfirmActionDialog from '../TableComponents/ActionButtons/ConfirmActionDialog';
import {
  MODE_LABEL, TOOL_LABEL, cancelRun, fetchRun, runError, startRun,
  type Access, type Deployment, type LoginTool, type RunDetail, type RunMode, type StartRun, type ToolId,
  type ToolsHostPage, type ToolsHostSettings,
} from './toolsHostApi';

/*
 * The tools host dialog: a native modal <dialog> (top layer, inert page, Esc, focus back on the opener).
 * Phase 1 is a form: how to reach the host (SSH or a Linux agent), which tools, one login per tool (the user's
 * choice: Portainer, Silo, Ansible each their own), and bootstrap.sh's settings. Phase 2 follows the run's log.
 * Remove mode asks only for the access, "purge" and a typed confirmation. Closing during a run leaves it running
 * (Recent runs on the page opens its log again). Secrets are sent once and never kept in the page.
 */

interface Props {
  page: ToolsHostPage;
  mode: 'deploy' | 'remove';
  deployment?: Deployment | null;
  runId?: string | null;
  onClose: () => void;
  onRunChanged: () => void;
}

const ip4 = '((25[0-5]|2[0-4]\\d|1\\d\\d|[1-9]?\\d)\\.){3}(25[0-5]|2[0-4]\\d|1\\d\\d|[1-9]?\\d)';
const PATTERN = {
  ip: `^${ip4}$`,
  user: '^[A-Za-z0-9._\\-]{3,64}$',
  sshUser: '^[A-Za-z0-9._][A-Za-z0-9._\\-]{0,63}$',
  host: '^[A-Za-z0-9]([A-Za-z0-9.\\-]{0,252})$',
  domain: '^[a-z0-9]([a-z0-9\\-]*[a-z0-9])?(\\.[a-z0-9]([a-z0-9\\-]*[a-z0-9])?)+$',
  lan: `^${ip4}/24$`,
  forwarders: `^\\s*${ip4}(\\s*[,\\s]\\s*${ip4})*\\s*$`,
  // `pattern` compiles with the v flag: / ( ) - must be escaped inside a class, else the browser ignores the pattern.
  stateDir: '^/[A-Za-z0-9._\\/\\-]{1,200}$',
  tag: '^[A-Za-z0-9][A-Za-z0-9._\\-]{0,63}$',
  caName: '^[A-Za-z0-9 ._\\(\\)\\-]{1,64}$',
  duration: '^([0-9]+(\\.[0-9]+)?(ns|us|ms|s|m|h))+$',
};

const ALL_TOOLS: ToolId[] = ['dns', 'acme', 'silo', 'ansible', 'harbor'];
const NEEDS: Record<ToolId, ToolId[]> = { dns: [], acme: [], silo: ['dns', 'acme'], ansible: ['acme'], harbor: ['dns', 'acme'] };
const LOGIN_TOOLS: LoginTool[] = ['portainer', 'silo', 'ansible', 'harbor'];
// Harbor's rule for local users (backend tools_host_pure.harbor_password_problem checks the same).
const HARBOR_PASSWORD = '(?=.*[A-Z])(?=.*[a-z])(?=.*[0-9])[\\s\\S]{8,128}';

// ── small field helpers ───────────────────────────────────────────────────────

const Field = ({ label, hint, error, children, wide }: {
  label: string; hint?: ReactNode; error?: string; wide?: boolean;
  children: (ids: { id: string; hintId?: string; errId: string }) => ReactNode;
}) => {
  const id = useId();
  return (
    <div className={`lp-as-field${wide ? ' lp-as-wide' : ''}`}>
      <label htmlFor={id} className="lp-as-label">{label}</label>
      {children({ id, hintId: hint ? `${id}-h` : undefined, errId: `${id}-e` })}
      {hint && <span id={`${id}-h`} className="lp-as-hint">{hint}</span>}
      {error && <span id={`${id}-e`} className="lp-as-err">{error}</span>}
    </div>
  );
};

const Text = ({ name, label, hint, error, defaultValue, required, pattern, placeholder, type = 'text', autoComplete = 'off',
  min, max, minLength, wide, inputMode }: {
  name: string; label: string; hint?: ReactNode; error?: string; defaultValue?: string | number; required?: boolean;
  pattern?: string; placeholder?: string; type?: string; autoComplete?: string; min?: number; max?: number;
  minLength?: number; wide?: boolean; inputMode?: 'numeric' | 'text';
}) => (
  <Field label={label} hint={hint} error={error} wide={wide}>
    {({ id, hintId, errId }) => (
      <input
        id={id} name={name} type={type} className={`lp-as-input${type === 'number' ? ' lp-as-num' : ''}`}
        defaultValue={defaultValue ?? ''} required={required} pattern={pattern} placeholder={placeholder}
        autoComplete={autoComplete} min={min} max={max} minLength={minLength} inputMode={inputMode}
        spellCheck={false} autoCapitalize="none" {...({ autocorrect: 'off' } as Record<string, string>)}
        aria-describedby={hintId} data-error={error ? errId : undefined}
      />
    )}
  </Field>
);

const Password = ({ name, label, hint, error, show, required = true, minLength, maxLength = 256, pattern, rulesId,
  autoComplete = 'new-password' }: {
  name: string; label: string; hint?: ReactNode; error?: string; show: boolean; required?: boolean; minLength?: number;
  maxLength?: number; pattern?: string; rulesId?: string; autoComplete?: string;
}) => (
  <Field label={label} hint={hint} error={error}>
    {({ id, hintId, errId }) => (
      <input
        id={id} name={name} type={show ? 'text' : 'password'} className="lp-as-input" required={required}
        minLength={minLength} maxLength={maxLength} pattern={pattern} autoComplete={autoComplete} spellCheck={false}
        autoCapitalize="none" aria-describedby={[rulesId, hintId].filter(Boolean).join(' ') || undefined}
        data-error={error ? errId : undefined}
      />
    )}
  </Field>
);

// ── the run log ──────────────────────────────────────────────────────────────

const useRun = (runId: string | null, onEnded: () => void) => {
  const [run, setRun] = useState<RunDetail | null>(null);
  const [lines, setLines] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);
  const ended = useRef(onEnded);
  ended.current = onEnded;
  useEffect(() => {
    if (!runId) return;
    let stop = false;
    let since = 0;
    let timer: number | undefined;
    setLines([]);
    setRun(null);
    const tick = async () => {
      try {
        const r = await fetchRun(runId, since);
        if (stop) return;
        if (r.lines.length) {
          since = r.lines[r.lines.length - 1].seq;
          setLines((old) => {
            const next = old.concat(r.lines.map((l) => l.text));
            return next.length > 20000 ? next.slice(-20000) : next;
          });
        }
        setRun(r);
        setError(null);
        if (r.status === 'running') timer = window.setTimeout(tick, 1000);
        else ended.current();
      } catch (e) {
        if (stop) return;
        setError(runError(e).message);
        timer = window.setTimeout(tick, 3000);
      }
    };
    void tick();
    return () => { stop = true; window.clearTimeout(timer); };
  }, [runId]);
  return { run, lines, error };
};

const RunView = ({ runId, onEnded, onBack }: { runId: string; onEnded: () => void; onBack: (() => void) | null }) => {
  const { run, lines, error } = useRun(runId, onEnded);
  const logRef = useRef<HTMLPreElement>(null);
  const stick = useRef(true);
  const [confirmCancel, setConfirmCancel] = useState(false);
  const [cancelError, setCancelError] = useState<string | null>(null);
  const uid = useId();

  useEffect(() => {
    const el = logRef.current;
    if (el && stick.current) el.scrollTop = el.scrollHeight;
  }, [lines]);

  const status = run?.status ?? 'running';
  const statusText = !run ? 'Starting…'
    : status === 'running' ? `${MODE_LABEL[run.mode]} running…`
    : status === 'ok' ? (run.mode === 'dry_run' ? 'Dry run finished: the checks passed, nothing was changed.'
      : run.mode === 'remove' ? 'Removed.' : 'Finished: the tools host is ready.')
    : status === 'cancelled' ? 'Cancelled.' : `Failed: ${run.error || 'see the log'}`;
  const Icon = status === 'running' ? Loader2 : status === 'ok' ? CheckCircle2 : status === 'cancelled' ? Ban : CircleAlert;
  const target = run?.target;
  const result = run?.result;

  return (
    <div className="lp-th-run">
      <div className={`lp-th-runstate lp-th-${status}`}>
        <Icon size={16} aria-hidden="true" className={status === 'running' ? 'animate-spin' : ''} />
        <p role="status" className="m-0">{statusText}</p>
      </div>
      {target && (
        <p className="lp-as-hint-inline m-0">
          {target.kind === 'ssh' ? <>Over SSH as <strong>{target.username}@{target.host}:{target.port}</strong></>
            : <>Through agent <strong>{target.agent_name || target.agent_id}</strong></>}
          {run?.requested_by ? <> · started by {run.requested_by}</> : null}
          {run?.started_at ? <> · {new Date(run.started_at).toLocaleTimeString()}</> : null}
        </p>
      )}
      {error && <p className="lp-as-alert" role="alert">{error}</p>}
      <pre
        ref={logRef} className="lp-th-log" tabIndex={0} aria-label="Run log"
        onScroll={(e) => {
          const el = e.currentTarget;
          stick.current = el.scrollTop + el.clientHeight >= el.scrollHeight - 12;
        }}
      >
        {run?.truncated ? '… (older lines dropped)\n' : ''}{lines.join('\n') || ' '}
      </pre>

      {status === 'ok' && result && run?.mode === 'deploy' && (
        <section className="lp-th-result" aria-labelledby={`${uid}-res`}>
          <h2 id={`${uid}-res`} className="lp-th-h2">What is on {result.host_ip}</h2>
          <ul className="lp-th-links">
            {result.links.map((l) => (
              <li key={l.id}><a href={l.url} target="_blank" rel="noreferrer noopener">{l.label}</a> <code>{l.url}</code></li>
            ))}
          </ul>
          {result.ca_fingerprint && (
            <p className="lp-as-hint-inline">CA root SHA-256 <code className="lp-th-code">{result.ca_fingerprint}</code>
              {' '}(download it from the host's card).</p>
          )}
          {run.ssh_pubkey && (
            <div className="lp-th-key">
              <span className="lp-as-hint-inline">Ansible's SSH public key: add it to <code>~/.ssh/authorized_keys</code> on the Linux hosts Ansible should manage.</span>
              <div className="lp-th-keyrow">
                <code id={`${uid}-key`} className="lp-th-code">{run.ssh_pubkey}</code>
                <CopyButton targetId={`${uid}-key`} label="Copy the SSH public key" />
              </div>
            </div>
          )}
        </section>
      )}

      <div className="lp-as-actions">
        {status === 'running' && (
          <button type="button" className="lp-as-btn" onClick={() => { setCancelError(null); setConfirmCancel(true); }}>
            <Ban size={14} aria-hidden="true" /> Cancel the run
          </button>
        )}
        {onBack && status !== 'running' && (
          <button type="button" className="lp-as-btn" onClick={onBack}>Back to the form</button>
        )}
        {status === 'running' && (
          <span className="lp-as-hint-inline">Closing this window leaves the run going; open it again from Recent runs.</span>
        )}
        {cancelError && <span className="lp-as-alert" role="alert">{cancelError}</span>}
      </div>
      {confirmCancel && (
        <ConfirmActionDialog
          title="Cancel this run?"
          message="bootstrap.sh stops at its next step. The host may be half set up: Deploy again resumes it, Remove takes it down."
          confirmLabel="Cancel the run" icon={Ban} tone="warning"
          onCancel={() => setConfirmCancel(false)}
          onConfirm={() => {
            setConfirmCancel(false);
            cancelRun(runId).catch((e) => setCancelError(runError(e).message));
          }}
        />
      )}
    </div>
  );
};

// ── the dialog ───────────────────────────────────────────────────────────────

const ToolsHostDialog = ({ page, mode, deployment, runId: initialRun, onClose, onRunChanged }: Props) => {
  const ref = useRef<HTMLDialogElement>(null);
  const formRef = useRef<HTMLFormElement>(null);
  const announcer = useRef<HTMLDivElement>(null);
  const keyRef = useRef<HTMLTextAreaElement>(null);
  const uid = useId();
  const [runId, setRunId] = useState<string | null>(initialRun ?? null);
  const [busy, setBusy] = useState(false);
  const [alert, setAlert] = useState<string | null>(null);
  const [showPw, setShowPw] = useState(false);
  const handlers = useRef({ onClose });
  handlers.current = { onClose };

  const access = deployment?.access ?? null;
  const done = useMemo(() => new Set<ToolId>((deployment?.status === 'deployed' ? deployment.info.done ?? [] : [])
    .filter((t): t is ToolId => ALL_TOOLS.includes(t as ToolId))), [deployment]);
  const base: ToolsHostSettings = { ...page.defaults, ...(deployment?.settings ?? {}) } as ToolsHostSettings;
  const [kind, setKind] = useState<'ssh' | 'agent'>(access?.kind ?? (page.ssh_available ? 'ssh' : 'agent'));
  const [auth, setAuth] = useState<'password' | 'key'>(access?.kind === 'ssh' ? access.auth : 'password');
  const [sshUser, setSshUser] = useState(access?.kind === 'ssh' ? access.username : 'root');
  const [tools, setTools] = useState<Set<ToolId>>(() => new Set(
    deployment ? ALL_TOOLS.filter((t) => done.has(t) || (base.components ?? []).includes(t)) : base.components ?? ALL_TOOLS,
  ));

  const agentsQ = useQuery({ queryKey: agentsKey, queryFn: fetchAgents, enabled: kind === 'agent' && !runId });
  const linuxAgents = (agentsQ.data ?? []).filter((a) => a.os === 'linux');

  // Listen on the dialog, not the form: the form unmounts while a run's log is shown and comes back after.
  useUserInvalidAria(ref as unknown as React.RefObject<HTMLFormElement>, announcer);

  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    const onCloseEvt = () => handlers.current.onClose();
    dialog.addEventListener('close', onCloseEvt);
    if (!dialog.open) dialog.showModal();
    return () => dialog.removeEventListener('close', onCloseEvt);
  }, []);

  const toggleTool = (t: ToolId, on: boolean) => {
    setTools((old) => {
      const next = new Set(old);
      if (on) {
        next.add(t);
        NEEDS[t].forEach((n) => { if (!done.has(n)) next.add(n); });  // what it needs comes along
      } else {
        next.delete(t);
        ALL_TOOLS.forEach((o) => { if (NEEDS[o].includes(t) && !done.has(t)) next.delete(o); });  // and what needs it goes
      }
      return next;
    });
  };

  const loadKey = async (file: File | undefined) => {
    if (!file || !keyRef.current) return;
    if (file.size > 32 * 1024) { setAlert('That file is too big for a private key (32 KB at most).'); return; }
    keyRef.current.value = await file.text();
    keyRef.current.dispatchEvent(new Event('input', { bubbles: true }));
  };

  const focusField = (field: string | null) => {
    const form = formRef.current;
    if (!form || !field) return;
    const el = form.querySelector<HTMLElement>(`[name="${CSS.escape(field)}"]`)
      ?? (field === 'components' ? form.querySelector<HTMLElement>('[name^="tool."]') : null);
    el?.focus();
  };

  const submit = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const submitter = (e.nativeEvent as SubmitEvent).submitter as HTMLButtonElement | null;
    const runMode: RunMode = mode === 'remove' ? 'remove' : submitter?.value === 'dry_run' ? 'dry_run' : 'deploy';
    const f = new FormData(e.currentTarget);
    const s = (k: string) => String(f.get(k) ?? '').trim();
    let acc: Access;
    if (kind === 'agent') {
      acc = { kind: 'agent', agent_id: s('access.agent_id') };
    } else {
      acc = { kind: 'ssh', host: s('access.host'), port: Number(s('access.port') || 22), username: s('access.username') };
      if (auth === 'password') acc.password = String(f.get('access.password') ?? '');
      else {
        acc.private_key = String(f.get('access.private_key') ?? '');
        if (f.get('access.passphrase')) acc.passphrase = String(f.get('access.passphrase'));
      }
      if (f.get('access.sudo_password')) acc.sudo_password = String(f.get('access.sudo_password'));
    }
    const body: StartRun = { mode: runMode, access: acc };
    if (deployment) body.deployment_id = deployment.id;
    if (runMode === 'remove') {
      body.purge = f.get('purge') === 'on';
      body.settings = { state_dir: deployment?.state_dir ?? s('state_dir') };
    } else {
      const comps = ALL_TOOLS.filter((t) => tools.has(t));
      const num = (k: string) => Number(s(k));
      body.settings = {
        host_ip: s('host_ip'), domain: s('domain').toLowerCase(), lan: s('lan'), forwarders: s('forwarders'),
        pve_ip: s('pve_ip'),
        records: s('records').split('\n').map((l) => l.trim()).filter(Boolean).map((l) => {
          const [ip = '', name = ''] = l.split(/\s+/);
          return { ip, name };
        }),
        components: comps, state_dir: s('state_dir'), portainer_port: num('portainer_port'),
        portainer_bind_ip: s('portainer_bind_ip'), portainer_tag: s('portainer_tag'), ca_name: s('ca_name'),
        ca_port: num('ca_port'), cert_lifetime: s('cert_lifetime'), silo_api_port: num('silo_api_port'),
        silo_console_port: num('silo_console_port'),
        // The box shows only while Harbor is ticked; otherwise keep what the host had.
        harbor_trivy: comps.includes('harbor') ? f.get('harbor_trivy') === 'on' : (base.harbor_trivy ?? true),
        install_docker: f.get('install_docker') === 'on',
        install_deps: f.get('install_deps') === 'on',
      };
      const logins: StartRun['logins'] = {};
      LOGIN_TOOLS.forEach((t) => {
        if (t === 'portainer' || comps.includes(t as ToolId)) {
          logins[t] = { username: s(`logins.${t}.username`), password: String(f.get(`logins.${t}.password`) ?? '') };
        }
      });
      body.logins = logins;
    }
    setBusy(true);
    setAlert(null);
    try {
      const r = await startRun(body);
      setRunId(r.id);
      onRunChanged();
    } catch (err) {
      const { field, message } = runError(err);
      setAlert(message);
      focusField(field);
    } finally {
      setBusy(false);
    }
  };

  const title = runId ? 'Tools host run'
    : mode === 'remove' ? `Remove the tools from ${deployment?.host ?? 'a host'}`
    : deployment ? `Update ${deployment.host}` : 'Set up a tools host';
  const gitea = page.gitea_reserved.join('|');
  const siloMin = page.logins.find((l) => l.id === 'silo')?.min_password ?? 8;

  return (
    <dialog
      ref={ref}
      aria-labelledby={`${uid}-title`}
      className="lp-th-dialog"
    >
      <div className="lp-th-dhead">
        <h1 id={`${uid}-title`}>{title}</h1>
        <button type="button" className="lp-th-x" aria-label="Close" onClick={() => ref.current?.close()}>
          <X size={16} aria-hidden="true" />
        </button>
      </div>
      <div ref={announcer} aria-live="polite" className="sr-only" />

      {runId ? (
        <RunView runId={runId} onEnded={onRunChanged} onBack={initialRun ? null : () => setRunId(null)} />
      ) : (
        <form ref={formRef} onSubmit={submit} className="lp-th-form" aria-labelledby={`${uid}-title`}>
          {mode === 'remove' ? (
            <p className="lp-as-intro">
              Runs <code>bootstrap.sh --remove</code> on the host: its stacks and Portainer go. Without “purge” the
              volumes and <code>{deployment?.state_dir ?? '/opt/lpve-tools'}</code> stay, so Deploy brings it back with
              the same CA. With “purge” the CA keys, Silo's data, the playbooks and Portainer's data are deleted for good.
            </p>
          ) : (
            <p className="lp-as-intro">
              Runs <code>bootstrap.sh</code> as root on a <strong>fresh</strong> Linux host with Docker (or let it
              install Docker): Portainer first, then each tool as a stack Portainer owns. It refuses a host that
              already has Portainer or other <code>lpve-*</code> containers, and a port that is taken. It takes 5–15
              minutes; a Dry run only checks and shows the plan.
            </p>
          )}

          <div className="lp-as-grid">
            <fieldset className="lp-as-group lp-as-wide">
              <legend>How to reach the host</legend>
              <div className="lp-as-radios lp-th-row" role="radiogroup" aria-label="Connection">
                <label><input type="radio" name="kind" checked={kind === 'ssh'} disabled={!page.ssh_available}
                  onChange={() => setKind('ssh')} /> SSH{!page.ssh_available && ' (the backend lacks asyncssh)'}</label>
                <label><input type="radio" name="kind" checked={kind === 'agent'} onChange={() => setKind('agent')} />
                  A Linux agent (runs as root)</label>
              </div>
              {kind === 'ssh' ? (
                <div className="lp-th-cols">
                  <Text name="access.host" label="Host" required pattern={PATTERN.host} placeholder="10.0.0.60"
                    defaultValue={access?.kind === 'ssh' ? access.host : base.host_ip} error="An IPv4 address or a host name" />
                  <Text name="access.port" label="SSH port" type="number" min={1} max={65535} required
                    defaultValue={access?.kind === 'ssh' ? access.port : 22} error="A port from 1 to 65535" />
                  <Field label="SSH user" hint="root, or a user that may use sudo." error="A user name">
                    {({ id, hintId, errId }) => (
                      <input id={id} name="access.username" className="lp-as-input" required pattern={PATTERN.sshUser}
                        value={sshUser} onChange={(e) => setSshUser(e.target.value)} autoComplete="off" spellCheck={false}
                        autoCapitalize="none" aria-describedby={hintId} data-error={errId} />
                    )}
                  </Field>
                  <div className="lp-as-field">
                    <span className="lp-as-label" id={`${uid}-auth`}>Sign in with</span>
                    <div className="lp-as-radios lp-th-row" role="radiogroup" aria-labelledby={`${uid}-auth`}>
                      <label><input type="radio" name="auth" checked={auth === 'password'} onChange={() => setAuth('password')} /> Password</label>
                      <label><input type="radio" name="auth" checked={auth === 'key'} onChange={() => setAuth('key')} /> Private key</label>
                    </div>
                  </div>
                  {auth === 'password' ? (
                    <Password name="access.password" label="SSH password" show={showPw} autoComplete="current-password"
                      error="The SSH password is required" />
                  ) : (
                    <>
                      <Field label="Private key" wide error="Paste the private key, or load it from a file"
                        hint={<>OpenSSH or PEM format. <label className="lp-th-file">Load from a file…
                          <input type="file" className="sr-only" onChange={(e) => void loadKey(e.target.files?.[0])} /></label></>}>
                        {({ id, hintId, errId }) => (
                          <textarea ref={keyRef} id={id} name="access.private_key" className="lp-as-input lp-th-mono" rows={4}
                            required spellCheck={false} aria-describedby={hintId} data-error={errId}
                            placeholder="-----BEGIN OPENSSH PRIVATE KEY-----" />
                        )}
                      </Field>
                      <Password name="access.passphrase" label="Key passphrase" show={showPw} required={false}
                        hint="Only if the key has one." autoComplete="off" />
                    </>
                  )}
                  {sshUser.trim() !== 'root' && (
                    <Password name="access.sudo_password" label="sudo password" show={showPw} required={false}
                      autoComplete="off"
                      hint={auth === 'password' ? 'Leave empty to use the SSH password.' : 'Leave empty if sudo needs none.'} />
                  )}
                </div>
              ) : (
                <Field label="Agent" error="Pick a Linux agent"
                  hint={agentsQ.isLoading ? 'Loading agents…' : linuxAgents.length ? 'Only online Linux agents can run it; the agent runs it as root (the service does).'
                    : 'No Linux agents yet: install one from the Agents page, or use SSH.'}>
                  {({ id, hintId, errId }) => (
                    <select id={id} name="access.agent_id" className="lp-as-input" required aria-describedby={hintId}
                      data-error={errId} defaultValue={access?.kind === 'agent' ? access.agent_id : ''}>
                      <option value="">Choose…</option>
                      {linuxAgents.map((a) => (
                        <option key={a.id} value={a.id} disabled={!a.online || !a.enabled}>
                          {a.name}{a.ips?.[0] ? ` (${a.ips[0]})` : ''}{!a.online ? ' — offline' : !a.enabled ? ' — disabled' : ''}
                        </option>
                      ))}
                    </select>
                  )}
                </Field>
              )}
            </fieldset>

            {mode === 'remove' ? (
              <fieldset className="lp-as-group lp-as-wide">
                <legend>Remove</legend>
                <label className="lp-as-field lp-as-field-check">
                  <input type="checkbox" name="purge" className="lp-as-check" />
                  <span className="lp-as-label">Purge: also delete the volumes and the state folder</span>
                  <span className="lp-as-hint">The CA's keys, Silo's data, the playbooks and Portainer's data. This can't be undone.</span>
                </label>
                <Text name="confirm" label={`Type “remove” to confirm`} required pattern="^remove$" error="Type remove" />
              </fieldset>
            ) : (
              <>
                <fieldset className="lp-as-group lp-as-wide">
                  <legend>Tools</legend>
                  <p className="lp-as-hint m-0">Portainer is always set up: it owns the other tools' stacks.
                    {done.size > 0 && ' Tools already on this host stay; tick more to add them.'}</p>
                  <div className="lp-th-tools">
                    {page.components.map((c) => (
                      <label key={c.id} className="lp-th-tool">
                        <input type="checkbox" name={`tool.${c.id}`} className="lp-as-check" checked={tools.has(c.id)}
                          disabled={done.has(c.id)} onChange={(e) => toggleTool(c.id, e.target.checked)} />
                        <span>{c.label}{done.has(c.id) && <em className="lp-th-on"> on the host</em>}
                          {c.needs.length > 0 && <span className="lp-as-hint"> — needs {c.needs.map((n) => TOOL_LABEL[n]).join(' and ')}</span>}
                          {c.id === 'harbor' && <span className="lp-as-hint">; about 4 GB of RAM, https://harbor.&lt;domain&gt; on port 443</span>}
                        </span>
                      </label>
                    ))}
                  </div>
                  {tools.has('harbor') && (
                    <label className="lp-as-field lp-as-field-check">
                      <input type="checkbox" name="harbor_trivy" className="lp-as-check" defaultChecked={base.harbor_trivy ?? true} />
                      <span className="lp-as-label">Harbor: Trivy vulnerability scanner</span>
                      <span className="lp-as-hint">Scans pushed images for known vulnerabilities. About 300–500 MB more RAM; downloads its database from ghcr.io.</span>
                    </label>
                  )}
                </fieldset>

                <fieldset className="lp-as-group lp-as-wide">
                  <legend>Logins</legend>
                  <p className="lp-as-hint m-0">One per tool, typed for this run: never stored by Local-PVE. On a host
                    set up before, a new login renames that tool's admin and sets the password. DNS and the CA have no login.</p>
                  <div className="lp-th-logins">
                    {LOGIN_TOOLS.filter((t) => t === 'portainer' || tools.has(t as ToolId)).map((t) => (
                      <div key={t} className="lp-th-login">
                        <h2 className="lp-th-h2">{page.logins.find((l) => l.id === t)?.label ?? t}</h2>
                        {t === 'harbor' && (
                          <p id={`${uid}-harbor-rules`} className="lp-as-hint m-0">
                            8–128 characters with an upper-case letter, a lower-case letter and a digit. Harbor's own
                            “admin” gets this password too; the user becomes a second administrator.
                          </p>
                        )}
                        <Text name={`logins.${t}.username`} label="User" required
                          pattern={t === 'ansible' ? `^(?!(?:${gitea})$)[A-Za-z0-9._\\-]{3,64}$` : PATTERN.user}
                          defaultValue={deployment?.info.users?.[t] || ''} autoComplete="off"
                          error={t === 'ansible' ? '3–64 letters, digits, . _ - (Gitea refuses names such as admin)' : '3–64 letters, digits, . _ -'} />
                        <Password name={`logins.${t}.password`} label="Password" show={showPw}
                          minLength={t === 'silo' ? siloMin : t === 'harbor' ? 8 : undefined}
                          maxLength={t === 'harbor' ? 128 : undefined}
                          pattern={t === 'harbor' ? HARBOR_PASSWORD : undefined}
                          rulesId={t === 'harbor' ? `${uid}-harbor-rules` : undefined}
                          error={t === 'silo' ? `At least ${siloMin} characters`
                            : t === 'harbor' ? '8–128 characters with an upper-case letter, a lower-case letter and a digit'
                            : 'A password is required'} />
                      </div>
                    ))}
                  </div>
                  <button type="button" className="lp-as-btn w-fit" aria-pressed={showPw} onClick={() => setShowPw((v) => !v)}>
                    {showPw ? <EyeOff size={14} aria-hidden="true" /> : <Eye size={14} aria-hidden="true" />}
                    {showPw ? 'Hide passwords' : 'Show passwords'}
                  </button>
                </fieldset>

                <fieldset className="lp-as-group lp-as-wide">
                  <legend>Network and DNS</legend>
                  <div className="lp-th-cols">
                    <Text name="host_ip" label="Host address" pattern={PATTERN.ip} defaultValue={base.host_ip}
                      placeholder="its default route's" hint="Everything is published on it. Empty: the address of its default route."
                      error="An IPv4 address" />
                    <Text name="domain" label="DNS domain" required pattern={PATTERN.domain} defaultValue={base.domain}
                      error="A domain like home.lab (lower case)" />
                    <Text name="lan" label="LAN (a /24)" pattern={PATTERN.lan} defaultValue={base.lan} placeholder="<host>/24"
                      hint="Who may query the DNS. Empty: the host's /24." error="Like 10.0.0.0/24" />
                    <Text name="forwarders" label="Upstream DNS" required pattern={PATTERN.forwarders} defaultValue={base.forwarders}
                      hint="Comma-separated." error="IPv4 addresses, comma-separated" />
                    <Text name="pve_ip" label="Proxmox host" pattern={PATTERN.ip} defaultValue={base.pve_ip}
                      hint="Gets the name pve.<domain>." error="An IPv4 address" />
                    <Field label="Extra DNS records" wide hint="One per line: IP NAME (NAME with or without .<domain>)."
                      error="Lines of IP NAME">
                      {({ id, hintId, errId }) => (
                        <textarea id={id} name="records" rows={3} className="lp-as-input lp-th-mono" spellCheck={false}
                          aria-describedby={hintId} data-error={errId}
                          defaultValue={(base.records ?? []).map((r) => `${r.ip} ${r.name}`).join('\n')}
                          placeholder="10.0.0.50 web1" />
                      )}
                    </Field>
                  </div>
                  {deployment && (
                    <p className="lp-as-hint m-0">These were saved on the host by its first run; bootstrap.sh refuses a
                      change (remove with purge first to start over).</p>
                  )}
                </fieldset>

                <details className="lp-as-group lp-as-wide lp-th-adv">
                  <summary>Advanced: ports, Portainer, the CA, the host</summary>
                  <div className="lp-th-cols">
                    <Text name="state_dir" label="State folder on the host" required pattern={PATTERN.stateDir}
                      defaultValue={base.state_dir} error="An absolute path like /opt/lpve-tools" />
                    <Text name="portainer_port" label="Portainer port" type="number" min={1} max={65535} required
                      defaultValue={base.portainer_port} error="1–65535" />
                    <Text name="portainer_bind_ip" label="Publish Portainer on" pattern={`^(0\\.0\\.0\\.0|${ip4})$`}
                      defaultValue={base.portainer_bind_ip} placeholder="the host address" error="An IPv4 address or 0.0.0.0" />
                    <Text name="portainer_tag" label="Portainer image tag" required pattern={PATTERN.tag}
                      defaultValue={base.portainer_tag} error="An image tag" />
                    <Text name="ca_name" label="CA name" required pattern={PATTERN.caName} defaultValue={base.ca_name}
                      hint="Used at the CA's first start only." error="Letters, digits, spaces, . _ ( ) -" />
                    <Text name="ca_port" label="CA port" type="number" min={1} max={65535} required defaultValue={base.ca_port}
                      error="1–65535" />
                    <Text name="cert_lifetime" label="Certificate lifetime" required pattern={PATTERN.duration}
                      defaultValue={base.cert_lifetime} hint="2160h = 90 days." error="A duration like 2160h" />
                    <Text name="silo_api_port" label="Silo S3 port" type="number" min={1} max={65535} required
                      defaultValue={base.silo_api_port} error="1–65535" />
                    <Text name="silo_console_port" label="Silo console port" type="number" min={1} max={65535} required
                      defaultValue={base.silo_console_port} error="1–65535" />
                  </div>
                  <label className="lp-as-field lp-as-field-check">
                    <input type="checkbox" name="install_docker" className="lp-as-check" defaultChecked={base.install_docker} />
                    <span className="lp-as-label">Install Docker if it is missing</span>
                    <span className="lp-as-hint">With get.docker.com.</span>
                  </label>
                  <label className="lp-as-field lp-as-field-check">
                    <input type="checkbox" name="install_deps" className="lp-as-check" defaultChecked={base.install_deps} />
                    <span className="lp-as-label">Install missing tools (curl, jq, python3, dig, ss)</span>
                    <span className="lp-as-hint">With apt or apk.</span>
                  </label>
                  <p className="lp-as-hint m-0">Ansible uses ports 3000–3002, DNS 53, Silo also 80 (its certificate), Harbor 443
                    (fixed: its certificate is checked there) and 127.0.0.1:1514.</p>
                </details>
              </>
            )}
          </div>

          {alert && <p className="lp-as-alert" role="alert">{alert}</p>}
          <div className="lp-as-actions">
            {mode === 'remove' ? (
              <button type="submit" className="lp-as-btn lp-th-danger" disabled={busy}>
                <Trash2 size={14} aria-hidden="true" /> {busy ? 'Starting…' : 'Remove'}
              </button>
            ) : (
              <>
                <button type="submit" value="deploy" className="lp-as-btn lp-as-btn-primary" disabled={busy}>
                  <Rocket size={14} aria-hidden="true" /> {busy ? 'Starting…' : deployment ? 'Deploy again' : 'Deploy'}
                </button>
                <button type="submit" value="dry_run" className="lp-as-btn" disabled={busy}>
                  <Play size={14} aria-hidden="true" /> Dry run
                </button>
              </>
            )}
            <button type="button" className="lp-as-btn" onClick={() => ref.current?.close()}>Close</button>
          </div>
        </form>
      )}
    </dialog>
  );
};

export default ToolsHostDialog;
