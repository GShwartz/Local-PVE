import { useEffect, useId, useMemo, useState } from 'react';
import { Download, RotateCw, Square } from 'lucide-react';
import { useQueryClient } from '@tanstack/react-query';
import {
  agentActionKey, type WinUpdate, type WinUpdateRunResult, type WinUpdateStatus,
} from '../agentsApi';
import { formatBytes, formatDateTime } from '../agentUtils';
import { jobStateError, useAgentJob } from '../useAgentJob';
import {
  CardButton, CardHead, ErrorNote, HelpList, HelpP, Loading, OfflineNote, ReloadButton, Spinner, readError, useAgentRead,
  type AgentCardProps,
} from './common';

/** The id `winupdate.run` takes in `kb_ids`: the KB number when there is one. */
const updateKey = (u: WinUpdate) => u.kb || u.id;

/*
 * Windows Update: the pending updates (`winupdate.status`, a search can take minutes) and an
 * install of the selected ones or all (`winupdate.run`, up to 2 h) with its streamed progress.
 * Progress, and the busy state, follow the job. Ends with installed / failed and a reboot notice.
 */
const WinUpdateCard = ({ agent, canAct, canRead = canAct, addAlert }: AgentCardProps) => {
  const uid = useId();
  const queryClient = useQueryClient();
  const can = canAct && agent.online;
  const status = useAgentRead<WinUpdateStatus>(agent, 'winupdate.status', canRead && agent.online, { waitS: 25 });
  const job = useAgentJob<WinUpdateRunResult>(agent.id);
  const { state, running } = job;
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const titleId = `ag-wu-${agent.id}`;
  const canRun = can && agent.capabilities.includes('winupdate.run');

  const pending = useMemo(() => status.data?.pending ?? [], [status.data]);
  // Drop selections that are no longer pending.
  useEffect(() => {
    setSelected((prev) => {
      const keys = new Set(pending.map(updateKey));
      const next = new Set([...prev].filter((k) => keys.has(k)));
      return next.size === prev.size ? prev : next;
    });
  }, [pending]);

  const install = async (keys: string[]) => {
    const final = await job.start('winupdate.run', { kb_ids: keys }, { streamOutput: true });
    if (final.phase === 'ok') {
      const r = final.result;
      addAlert(`Windows Update on ${agent.name}: ${r?.installed.length ?? 0} installed${r?.failed.length ? `, ${r.failed.length} failed` : ''}${r?.reboot_required ? '; reboot required' : ''}`,
        r?.failed.length ? 'warning' : 'success');
    }
    // Re-read the pending list, whatever happened.
    await queryClient.refetchQueries({ queryKey: agentActionKey(agent.id, 'winupdate.status'), exact: true });
  };

  const progress = [...state.output].reverse().find((o) => o.stream === 'progress')?.data.trim();
  const percent = progress ? Number(/(\d{1,3}(?:\.\d+)?)\s*%/.exec(progress)?.[1]) : NaN;
  const r = state.result;
  const err = jobStateError(state);
  const rebootNeeded = status.data?.reboot_pending || (state.phase === 'ok' && r?.reboot_required);
  const allSelected = pending.length > 0 && selected.size === pending.length;

  return (
    <section aria-labelledby={titleId} className="w-full text-left">
      <CardHead id={titleId} title="Windows Update"
        help={<>
          <HelpP>The updates Windows Update offers this machine, and installing them.</HelpP>
          <HelpList items={[
            <>The list comes from <code>winupdate.status</code>: a search through the Windows Update service that can take a few minutes. ↻ searches again.</>,
            <><strong>Install selected</strong> / <strong>Install all</strong> run <code>winupdate.run</code> as SYSTEM (download, then install; up to 2 hours) with live progress.</>,
            'Cancel stops after the update being installed; updates already installed stay installed.',
            'The machine is not restarted for you. When an update needs a restart, a notice appears: use the Power card when it suits the users.',
          ]} />
        </>}
        badge={status.data && <span className="text-xs text-gray-500">{pending.length} pending</span>}>
        {canRead && agent.online && (
          <ReloadButton label="Search for updates again (can take a few minutes)" onClick={() => status.refetch()} spinning={status.isFetching} disabled={status.isFetching || running} />
        )}
      </CardHead>

      {!agent.online && <OfflineNote what="Searching and installing updates" />}
      {rebootNeeded && (
        <p className="mb-3 flex items-center gap-2 text-sm text-amber-800 bg-amber-50 border border-amber-200 rounded-lg px-3 py-2" role="note">
          <RotateCw size={15} aria-hidden="true" className="shrink-0" />
          A reboot is needed to finish installing updates. Use the Power card when it suits the machine's users.
        </p>
      )}
      {canRead && agent.online && status.isFetching && !status.data && <Loading>Searching for updates… this can take a few minutes.</Loading>}
      {canRead && agent.online && status.error && <ErrorNote>Couldn't read Windows Update: {readError(status.error)}</ErrorNote>}

      {status.data && (
        <>
          <p className="text-xs text-gray-500 mb-2">
            Last search {formatDateTime(status.data.last_search)} · last install {formatDateTime(status.data.last_install)}
          </p>
          {pending.length === 0 ? (
            <p className="p-4 text-sm text-gray-600 border border-dashed border-gray-300 rounded-lg text-center">Up to date: no updates pending.</p>
          ) : (
            <fieldset disabled={running || !canRun}>
              <legend className="sr-only">Pending updates</legend>
              <label className="flex items-center gap-2 text-xs font-semibold text-gray-600 mb-1.5">
                <input type="checkbox" checked={allSelected}
                  ref={(el) => { if (el) el.indeterminate = selected.size > 0 && !allSelected; }}
                  onChange={() => setSelected(allSelected ? new Set() : new Set(pending.map(updateKey)))} />
                Select all
              </label>
              <ul className="lp-ag-list max-h-64 overflow-y-auto">
                {pending.map((u) => {
                  const k = updateKey(u);
                  return (
                    <li key={u.id}>
                      <label className="flex items-start gap-2 text-sm">
                        <input type="checkbox" className="mt-0.5" checked={selected.has(k)}
                          onChange={() => setSelected((prev) => {
                            const next = new Set(prev);
                            if (next.has(k)) next.delete(k); else next.add(k);
                            return next;
                          })} />
                        <span className="min-w-0">
                          <span className="block text-gray-800">{u.title}</span>
                          <span className="block text-xs text-gray-500">
                            {[u.kb, u.severity, u.size != null ? formatBytes(u.size) : null, u.is_downloaded ? 'downloaded' : null, u.reboot_required ? 'needs reboot' : null]
                              .filter(Boolean).join(' · ')}
                          </span>
                        </span>
                      </label>
                    </li>
                  );
                })}
              </ul>
            </fieldset>
          )}
        </>
      )}

      {canRun && status.data && pending.length > 0 && (
        <div className="flex flex-wrap items-center gap-2 mt-3">
          {running ? (
            <CardButton tone="red" onClick={() => void job.cancel()} disabled={state.cancelling || !state.jobId} busy={state.cancelling}
              title="Stop after the update being installed; installed updates stay">
              <Square size={13} aria-hidden="true" /> Cancel
            </CardButton>
          ) : (
            <>
              <CardButton onClick={() => void install([...selected])} disabled={selected.size === 0}
                title="Download and install the ticked updates (no automatic restart)">
                <Download size={13} aria-hidden="true" /> Install selected ({selected.size})
              </CardButton>
              <CardButton tone="gray" onClick={() => void install([])}
                title="Download and install every pending update (no automatic restart)">Install all</CardButton>
            </>
          )}
        </div>
      )}

      {state.phase !== 'idle' && (
        <div className="mt-3 space-y-2">
          <div role="status" className="text-sm">
            {running && (
              <span className="flex items-center gap-2 text-gray-700">
                <Spinner /> {state.cancelling ? 'Cancelling…' : progress || 'Installing…'}
              </span>
            )}
            {state.phase === 'ok' && r && (
              <span className={r.failed.length ? 'text-amber-800' : 'text-emerald-700'}>
                {r.installed.length} installed{r.failed.length ? `, ${r.failed.length} failed (${r.failed.join(', ')})` : ''}.
                {r.reboot_required ? ' Reboot required.' : ''}
              </span>
            )}
            {state.phase === 'cancelled' && (
              <span className="text-amber-800">Cancelled. Updates already installed stay installed.</span>
            )}
          </div>
          {running && (
            <progress className="lp-ag-progress" max={100} aria-labelledby={`${uid}-pl`}
              {...(Number.isFinite(percent) ? { value: Math.min(100, percent) } : {})} />
          )}
          <span id={`${uid}-pl`} className="sr-only">Update progress</span>
          {err && <ErrorNote>{err}</ErrorNote>}
          {state.output.length > 0 && (
            <details>
              <summary className="cursor-pointer text-xs font-semibold text-blue-700">Progress log ({state.output.length})</summary>
              <pre className="lp-ag-term mt-2 max-h-48">{state.output.map((o) => o.data.endsWith('\n') ? o.data : `${o.data}\n`).join('')}</pre>
            </details>
          )}
        </div>
      )}
    </section>
  );
};

export default WinUpdateCard;
