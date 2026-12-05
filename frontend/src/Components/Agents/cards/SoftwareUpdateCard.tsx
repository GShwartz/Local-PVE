import { useEffect, useMemo, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { FiDownload } from 'react-icons/fi';
import { Download, RotateCw, Square } from 'lucide-react';
import ConfirmActionDialog from '../../TableComponents/ActionButtons/ConfirmActionDialog';
import { agentActionKey, type ShellResult } from '../agentsApi';
import { formatBytes, formatDateTime } from '../agentUtils';
import { jobStateError, useAgentJob } from '../useAgentJob';
import {
  CardButton, CardHead, ErrorNote, HelpList, HelpP, Loading, OfflineNote, ReloadButton, Spinner, readError, useAgentRead,
  type AgentCardProps,
} from './common';

/** One entry of `softwareupdate.list` (agent 2.7.0, docs/AGENTS_DESIGN.md §15.2). */
interface MacUpdate {
  label: string;
  title: string | null;
  version: string | null;
  size: number | null;
  recommended: boolean;
  restart: boolean;
}
interface MacUpdateList { updates: MacUpdate[]; count: number; restart_required: boolean; checked_at: string | null }
type MacInstallResult = ShellResult & { labels?: string[]; restart_requested?: boolean };

type Pending = { labels: string[]; all: boolean; what: string };

/*
 * macOS Software Update: `softwareupdate.list` (asks Apple, can take minutes) and `softwareupdate.install`
 * {labels?, all?, restart?} with its streamed output. Installing always asks first (and says whether the Mac will
 * restart). The busy state and the output follow the job. macOS only (capability-gated in AgentExpandedRow).
 */
const SoftwareUpdateCard = ({ agent, canAct, canRead = canAct, addAlert }: AgentCardProps) => {
  const queryClient = useQueryClient();
  const can = canAct && agent.online;
  const list = useAgentRead<MacUpdateList>(agent, 'softwareupdate.list', canRead && agent.online, { waitS: 25 });
  const job = useAgentJob<MacInstallResult>(agent.id);
  const { state, running } = job;
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [restart, setRestart] = useState(false);
  const [confirm, setConfirm] = useState<Pending | null>(null);
  const titleId = `ag-su-${agent.id}`;
  const canRun = can && agent.capabilities.includes('softwareupdate.install');

  const updates = useMemo(() => list.data?.updates ?? [], [list.data]);
  useEffect(() => {
    setSelected((prev) => {
      const keys = new Set(updates.map((u) => u.label));
      const next = new Set([...prev].filter((k) => keys.has(k)));
      return next.size === prev.size ? prev : next;
    });
  }, [updates]);

  const needsRestart = (labels: string[], all: boolean) =>
    (labels.length ? updates.filter((u) => labels.includes(u.label)) : updates.filter((u) => all || u.recommended))
      .some((u) => u.restart);

  const install = async ({ labels, all }: Pending) => {
    const final = await job.start('softwareupdate.install', { labels, all, restart }, { streamOutput: true });
    if (final.phase === 'ok') {
      const code = final.result?.exit_code;
      addAlert(`Software Update on ${agent.name}: ${code === 0 ? 'finished' : `ended with exit code ${code ?? '?'}`}${restart ? '; restarting if needed' : ''}`,
        code === 0 ? 'success' : 'warning');
    }
    await queryClient.refetchQueries({ queryKey: agentActionKey(agent.id, 'softwareupdate.list'), exact: true });
  };

  const r = state.result;
  const err = jobStateError(state);
  const allSelected = updates.length > 0 && selected.size === updates.length;
  const restartNeeded = list.data?.restart_required;

  return (
    <section aria-labelledby={titleId} className="w-full text-left">
      <CardHead id={titleId} title="Software Update"
        help={<>
          <HelpP>The updates Apple's Software Update offers this Mac, and installing them.</HelpP>
          <HelpList items={[
            <>The list comes from <code>softwareupdate --list</code> (<code>softwareupdate.list</code>), which asks Apple's servers and can take a few minutes. ↻ checks again.</>,
            <><strong>Install selected</strong> installs the ticked updates; <strong>Install recommended</strong> installs every recommended one. Both run <code>softwareupdate --install</code> as root (<code>softwareupdate.install</code>, up to 2 hours) and stream its output here. You confirm first.</>,
            <><strong>Restart when needed</strong> lets softwareupdate restart the Mac at the end if an update requires it: unsaved work in open apps is lost. Off, the Mac is not restarted; use the Power card later.</>,
            <>On <strong>Apple silicon</strong>, installing a macOS update itself needs the password of a volume owner, which this card doesn't take: those updates fail with softwareupdate's own message. App and security updates install normally.</>,
            'Cancel stops softwareupdate; what is already installed stays installed.',
          ]} />
        </>}
        badge={list.data && <span className="text-xs text-gray-500">{updates.length} available</span>}>
        {canRead && agent.online && (
          <ReloadButton label="Check for updates again (can take a few minutes)" onClick={() => list.refetch()}
            spinning={list.isFetching} disabled={list.isFetching || running} />
        )}
      </CardHead>

      {!agent.online && <OfflineNote what="Checking and installing updates" />}
      {restartNeeded && (
        <p className="mb-3 flex items-center gap-2 text-sm text-amber-800 bg-amber-50 border border-amber-200 rounded-lg px-3 py-2" role="note">
          <RotateCw size={15} aria-hidden="true" className="shrink-0" />
          Some of these updates need a restart to finish.
        </p>
      )}
      {canRead && agent.online && list.isFetching && !list.data && <Loading>Checking for updates… this can take a few minutes.</Loading>}
      {canRead && agent.online && list.error && <ErrorNote>Couldn't read Software Update: {readError(list.error)}</ErrorNote>}

      {list.data && (
        <>
          <p className="text-xs text-gray-500 mb-2">Checked {formatDateTime(list.data.checked_at)}</p>
          {updates.length === 0 ? (
            <p className="p-4 text-sm text-gray-600 border border-dashed border-gray-300 rounded-lg text-center">Up to date: no updates available.</p>
          ) : (
            <fieldset disabled={running || !canRun}>
              <legend className="sr-only">Available updates</legend>
              <label className="flex items-center gap-2 text-xs font-semibold text-gray-600 mb-1.5">
                <input type="checkbox" checked={allSelected}
                  ref={(el) => { if (el) el.indeterminate = selected.size > 0 && !allSelected; }}
                  onChange={() => setSelected(allSelected ? new Set() : new Set(updates.map((u) => u.label)))} />
                Select all
              </label>
              <ul className="lp-ag-list max-h-64 overflow-y-auto">
                {updates.map((u) => (
                  <li key={u.label}>
                    <label className="flex items-start gap-2 text-sm">
                      <input type="checkbox" className="mt-0.5" checked={selected.has(u.label)}
                        onChange={() => setSelected((prev) => {
                          const next = new Set(prev);
                          if (next.has(u.label)) next.delete(u.label); else next.add(u.label);
                          return next;
                        })} />
                      <span className="min-w-0">
                        <span className="block text-gray-800">{u.title || u.label}</span>
                        <span className="block text-xs text-gray-500">
                          {[u.version && `version ${u.version}`, u.size != null ? formatBytes(u.size) : null,
                            u.recommended ? 'recommended' : null, u.restart ? 'needs restart' : null].filter(Boolean).join(' · ')}
                        </span>
                      </span>
                    </label>
                  </li>
                ))}
              </ul>
            </fieldset>
          )}
        </>
      )}

      {canRun && list.data && updates.length > 0 && (
        <div className="flex flex-wrap items-center gap-2 mt-3">
          {running ? (
            <CardButton tone="red" onClick={() => void job.cancel()} disabled={state.cancelling || !state.jobId} busy={state.cancelling}
              title="Stop softwareupdate now; what is installed stays">
              <Square size={13} aria-hidden="true" /> Cancel
            </CardButton>
          ) : (
            <>
              <CardButton onClick={() => setConfirm({ labels: [...selected], all: false, what: `${selected.size} selected update${selected.size === 1 ? '' : 's'}` })}
                disabled={selected.size === 0} title="Install the ticked updates (asks first)">
                <Download size={13} aria-hidden="true" /> Install selected ({selected.size})
              </CardButton>
              <CardButton tone="gray" onClick={() => setConfirm({ labels: [], all: false, what: 'every recommended update' })}
                title="Install every recommended update (asks first)">
                Install recommended
              </CardButton>
              <label className="flex items-center gap-2 text-xs text-gray-600"
                title="Let softwareupdate restart the Mac at the end if an update needs it">
                <input type="checkbox" checked={restart} onChange={(e) => setRestart(e.target.checked)} />
                Restart when needed
              </label>
            </>
          )}
        </div>
      )}

      {state.phase !== 'idle' && (
        <div className="mt-3 space-y-2">
          <div role="status" className="text-sm">
            {running && <span className="flex items-center gap-2 text-gray-700"><Spinner /> {state.cancelling ? 'Cancelling…' : 'Installing…'}</span>}
            {state.phase === 'ok' && r && (
              <span className={r.exit_code === 0 ? 'text-emerald-700' : 'text-amber-800'}>
                {r.timed_out ? 'Timed out.' : r.exit_code === 0 ? 'Finished.' : `softwareupdate ended with exit code ${r.exit_code ?? '?'}: see the output.`}
                {r.restart_requested ? ' The Mac restarts if an update needs it.' : ''}
              </span>
            )}
            {state.phase === 'cancelled' && <span className="text-amber-800">Cancelled. Updates already installed stay installed.</span>}
          </div>
          {err && <ErrorNote>{err}</ErrorNote>}
          {state.output.length > 0 && (
            <pre className="lp-ag-term max-h-56" tabIndex={0} aria-label="softwareupdate output">
              {state.output.map((o) => <span key={o.seq} className={o.stream === 'stderr' ? 'lp-ag-term-err' : undefined}>{o.data}</span>)}
            </pre>
          )}
        </div>
      )}

      {confirm && (
        <ConfirmActionDialog
          title={`Install ${confirm.what}?`}
          message={<>
            softwareupdate runs on {agent.name || agent.hostname} as root and can take a long time.{' '}
            {restart
              ? (needsRestart(confirm.labels, confirm.all)
                ? 'At least one of these updates needs a restart: the Mac restarts at the end and unsaved work is lost.'
                : 'The Mac restarts at the end if an update needs it.')
              : 'The Mac is not restarted; updates that need a restart finish after the next one.'}
            {' '}On Apple silicon, a macOS update itself fails here (it needs a volume owner's password).
          </>}
          confirmLabel={restart ? 'Install and restart' : 'Install'}
          icon={FiDownload}
          tone="warning"
          onConfirm={() => { const c = confirm; setConfirm(null); void install(c); }}
          onCancel={() => setConfirm(null)}
        />
      )}
    </section>
  );
};

export default SoftwareUpdateCard;
