import { useId, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Boxes, Download, ExternalLink, FileText, Plus, RefreshCw, Server, Trash2, X } from 'lucide-react';
import '../../CSS/agent-settings.css';
import '../../CSS/tools-host.css';
import CopyButton from '../Agents/CopyButton';
import ReadOnlyNote from '../common/ReadOnlyNote';
import ConfirmActionDialog from '../TableComponents/ActionButtons/ConfirmActionDialog';
import ToolsHostDialog from './ToolsHostDialog';
import {
  MODE_LABEL, TOOL_LABEL, downloadRootCa, fetchToolsHost, forgetDeployment, runError, toolsHostKey,
  type Deployment, type RunSummary,
} from './toolsHostApi';

/*
 * Integrations → Portainer tools host. Lists the hosts the app set up with bootstrap.sh (backend/helpers/
 * tools-host) and their pages; admins set up, update, dry-run and remove hosts through ToolsHostDialog and follow
 * the runs. Other roles see the list read-only.
 */

type DialogState =
  | { mode: 'deploy' | 'remove'; deployment: Deployment | null; runId?: null }
  | { mode: 'deploy'; deployment: null; runId: string };

const STATUS: Record<Deployment['status'], { label: string; cls: string }> = {
  deployed: { label: 'Deployed', cls: 'lp-th-badge-ok' },
  failed: { label: 'Not finished', cls: 'lp-th-badge-bad' },
  removed: { label: 'Removed', cls: 'lp-th-badge-off' },
};
const RUN_STATUS: Record<RunSummary['status'], string> = {
  running: 'running', ok: 'finished', failed: 'failed', cancelled: 'cancelled',
};

const when = (iso: string | null | undefined) => (iso ? new Date(iso).toLocaleString() : '—');
const targetText = (t: RunSummary['target'] | Deployment['access']) =>
  !t ? '—' : t.kind === 'ssh' ? `SSH ${t.username}@${t.host}${t.port !== 22 ? `:${t.port}` : ''}` : `agent ${t.agent_name || t.agent_id.slice(0, 8)}`;

const HostCard = ({ dep, canRun, onDeploy, onRemove, onForget, onLog }: {
  dep: Deployment; canRun: boolean; onDeploy: () => void; onRemove: () => void; onForget: () => void; onLog: (id: string) => void;
}) => {
  const uid = useId();
  const st = STATUS[dep.status];
  const info = dep.info;
  const [caError, setCaError] = useState<string | null>(null);
  return (
    <article className="lp-th-card" aria-labelledby={`${uid}-h`}>
      <header className="lp-th-cardhead">
        <Server size={18} aria-hidden="true" className="text-gray-500 shrink-0" />
        <h3 id={`${uid}-h`}>{dep.host}</h3>
        {info.domain && <span className="lp-as-hint-inline">{info.domain}</span>}
        <span className={`lp-th-badge ${st.cls}`}>{st.label}</span>
        {dep.running_run && (
          <button type="button" className="lp-th-badge lp-th-badge-run" onClick={() => onLog(dep.running_run!)}>run going · log</button>
        )}
      </header>

      {(info.done?.length ?? 0) > 0 && (
        <p className="lp-th-chips" aria-label="Tools on the host">
          <span className="lp-th-chip">Portainer</span>
          {info.done!.map((t) => <span key={t} className="lp-th-chip">{TOOL_LABEL[t]}</span>)}
        </p>
      )}

      {info.links.length > 0 && (
        <ul className="lp-th-links">
          {info.links.map((l) => (
            <li key={l.id}>
              <a href={l.url} target="_blank" rel="noreferrer noopener">{l.label}<ExternalLink size={12} aria-hidden="true" /></a>
              {(l.id === 'portainer' && info.users?.portainer) && <span className="lp-as-hint"> user {info.users.portainer}</span>}
              {(l.id === 'silo' && info.users?.silo) && <span className="lp-as-hint"> user {info.users.silo}</span>}
              {(l.id === 'semaphore' && info.users?.ansible) && <span className="lp-as-hint"> user {info.users.ansible} (Gitea too)</span>}
              {(l.id === 'harbor' && info.users?.harbor) && (
                <span className="lp-as-hint"> user {info.users.harbor}{info.users.harbor.toLowerCase() !== 'admin' ? ' (and admin)' : ''}</span>
              )}
            </li>
          ))}
        </ul>
      )}

      <dl className="lp-th-facts">
        {info.done?.includes('dns') && <><dt>DNS server</dt><dd>{info.host_ip}:53 for {info.domain}</dd></>}
        {info.ca_fingerprint && (
          <><dt>CA root SHA-256</dt>
            <dd><code className="lp-th-code">{info.ca_fingerprint}</code>
              {info.has_ca_root && (
                <button type="button" className="lp-th-link" onClick={() => { setCaError(null); downloadRootCa(dep).catch((e) => setCaError(runError(e).message)); }}>
                  <Download size={12} aria-hidden="true" /> Download the root certificate
                </button>
              )}
              {caError && <span className="lp-as-err" role="alert" style={{ display: 'block' }}>{caError}</span>}
            </dd></>
        )}
        {info.ansible_ssh_pubkey && (
          <><dt>Ansible SSH key</dt>
            <dd className="lp-th-keyrow"><code id={`${uid}-key`} className="lp-th-code">{info.ansible_ssh_pubkey}</code>
              <CopyButton targetId={`${uid}-key`} label="Copy Ansible's SSH public key" /></dd></>
        )}
        <dt>Reached by</dt><dd>{targetText(dep.access)} · state {dep.state_dir}</dd>
        {dep.last_run && (
          <><dt>Last run</dt>
            <dd>{MODE_LABEL[dep.last_run.mode]} {RUN_STATUS[dep.last_run.status]} {when(dep.last_run.ended_at || dep.last_run.started_at)}
              {dep.last_run.by ? ` by ${dep.last_run.by}` : ''}{dep.last_run.error ? ` — ${dep.last_run.error}` : ''}</dd></>
        )}
      </dl>

      {canRun && (
        <div className="lp-as-actions">
          <button type="button" className="lp-as-btn" onClick={onDeploy} disabled={!!dep.running_run}>
            <RefreshCw size={14} aria-hidden="true" /> {dep.status === 'deployed' ? 'Update or add tools' : 'Deploy again'}
          </button>
          {dep.status !== 'removed' && (
            <button type="button" className="lp-as-btn" onClick={onRemove} disabled={!!dep.running_run}>
              <Trash2 size={14} aria-hidden="true" /> Remove from the host
            </button>
          )}
          <button type="button" className="lp-as-btn" onClick={onForget} disabled={!!dep.running_run}
            title="Drop it from this list; the host itself is left as it is">
            <X size={14} aria-hidden="true" /> Forget
          </button>
        </div>
      )}
    </article>
  );
};

const ToolsHostView = () => {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: toolsHostKey, queryFn: fetchToolsHost, refetchInterval: 15000 });
  const [dialog, setDialog] = useState<DialogState | null>(null);
  const [forget, setForget] = useState<Deployment | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const refresh = () => { void qc.invalidateQueries({ queryKey: toolsHostKey }); };

  if (q.isLoading) return <p className="text-sm text-gray-500">Loading…</p>;
  if (q.isError || !q.data) {
    return <p className="lp-as-alert" role="alert">Could not load the tools hosts: {runError(q.error).message}</p>;
  }
  const page = q.data;
  const canRun = page.can_run;
  const deps = page.deployments;

  return (
    <div className="lp-th">
      <div className="lp-th-top">
        <div>
          <h2 className="text-xl font-bold text-gray-900 flex items-center gap-2"><Boxes size={20} aria-hidden="true" /> Portainer tools host</h2>
          <p className="text-sm text-gray-500 mt-0.5 max-w-[75ch]">
            One Linux host with Portainer and the tools around it, each a stack Portainer owns: DNS (CoreDNS) for
            your lab domain, a certificate authority (step-ca, ACME), Silo S3 storage over HTTPS, Ansible
            (Semaphore, Gitea, ARA) and, if you like, the Harbor container registry.
            Local-PVE runs <code>bootstrap.sh</code> on the host over SSH or through a Linux agent.
          </p>
        </div>
        {canRun && (
          <button type="button" className="lp-as-btn lp-as-btn-primary shrink-0" disabled={!page.bundle.ok}
            onClick={() => setDialog({ mode: 'deploy', deployment: null })}>
            <Plus size={14} aria-hidden="true" /> Set up a tools host
          </button>
        )}
      </div>

      {!canRun && <ReadOnlyNote>Read-only: setting up and removing tools hosts needs an administrator.</ReadOnlyNote>}
      {!page.bundle.ok && <p className="lp-as-alert" role="alert">{page.bundle.error}</p>}
      {page.db_error && <p className="lp-as-alert" role="alert">{page.db_error}</p>}
      {actionError && <p className="lp-as-alert" role="alert">{actionError}</p>}

      {deps.length === 0 ? (
        <div className="lp-th-empty">
          <p className="m-0 font-medium text-gray-700">No tools host yet.</p>
          <p className="m-0">You need a fresh Linux VM (Ubuntu or Debian; 2 GB RAM or more with Ansible) that you can
            reach over SSH as root or a sudo user, or that runs a Local-PVE Linux agent. With Harbor, give it about 4 GB.</p>
        </div>
      ) : (
        <div className="lp-th-grid">
          {deps.map((d) => (
            <HostCard key={d.id} dep={d} canRun={canRun}
              onDeploy={() => setDialog({ mode: 'deploy', deployment: d })}
              onRemove={() => setDialog({ mode: 'remove', deployment: d })}
              onForget={() => setForget(d)}
              onLog={(id) => setDialog({ mode: 'deploy', deployment: null, runId: id })} />
          ))}
        </div>
      )}

      {canRun && page.runs.length > 0 && (
        <section className="lp-th-runs" aria-labelledby="lp-th-runs-h">
          <h3 id="lp-th-runs-h" className="lp-th-h2">Recent runs</h3>
          <p className="lp-as-hint m-0">Kept for a few hours, until the backend restarts.</p>
          <ul>
            {page.runs.map((r) => (
              <li key={r.id}>
                <span className={`lp-th-dot lp-th-${r.status}`} aria-hidden="true" />
                <span>{MODE_LABEL[r.mode]}{r.purge ? ' + purge' : ''} on {r.host_ip || targetText(r.target)} — {RUN_STATUS[r.status]}
                  <span className="lp-as-hint"> · {when(r.started_at)}{r.requested_by ? ` · ${r.requested_by}` : ''}</span></span>
                <button type="button" className="lp-th-link" onClick={() => setDialog({ mode: 'deploy', deployment: null, runId: r.id })}>
                  <FileText size={12} aria-hidden="true" /> Log
                </button>
              </li>
            ))}
          </ul>
        </section>
      )}

      {dialog && (
        <ToolsHostDialog
          page={page} mode={dialog.mode} deployment={dialog.deployment} runId={dialog.runId ?? null}
          onClose={() => { setDialog(null); refresh(); }} onRunChanged={refresh}
        />
      )}
      {forget && (
        <ConfirmActionDialog
          title={`Forget ${forget.host}?`}
          message="It goes from this list only: nothing on the host changes. Deploying to it again brings it back."
          confirmLabel="Forget" icon={X} tone="warning"
          onCancel={() => setForget(null)}
          onConfirm={() => {
            const d = forget;
            setForget(null);
            setActionError(null);
            forgetDeployment(d.id).then(refresh).catch((e) => setActionError(runError(e).message));
          }}
        />
      )}
    </div>
  );
};

export default ToolsHostView;
