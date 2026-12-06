import { useEffect, useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { RefreshCw, Save } from 'lucide-react';
import {
  agentConfigKey, agentHistoryKey, getAgentConfig, getAgentHistory, putAgentConfig,
  type HistoryRecorderConfig, type HistoryRow,
} from '../agentsApi';
import { useAgentRunner } from '../useAgentJob';
import { agentSettingsAgentKey, useAgentDefaults } from '../agentSettingsApi';
import { CardButton, CardHead, HelpList, HelpP, Loading, OfflineNote, type AgentCardProps } from './common';

const INTERVALS = [30, 60, 300, 900, 3600];
const DEFAULT_INTERVAL = 300;

const intervalLabel = (s: number) => (s < 60 ? `${s} s` : s < 3600 ? `${s / 60} min` : `${s / 3600} h`);

const when = (iso: string | null): string => {
  if (!iso) return '';
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? '' : d.toLocaleString();
};

/*
 * Terminal history (docs/AGENTS_DESIGN.md §16). Admin only. Shows the shell commands the agent read from the
 * machine's history files (PSReadLine, ~/.bash_history, ~/.zsh_history) and shipped to the backend, and lets an
 * admin turn recording on/off and set how often the agent checks. The enable/interval is stored on the server and
 * pushed to the agent (it survives restarts); an agent without its own uses the global default from Settings → Agents.
 */
const TerminalHistoryCard = ({ agent, canAct, addAlert }: AgentCardProps) => {
  const titleId = `ag-hist-${agent.id}`;
  const cfgQuery = useQuery({
    queryKey: agentConfigKey(agent.id), queryFn: () => getAgentConfig(agent.id),
    enabled: canAct, staleTime: 30_000,
  });
  const { recorder: eff } = useAgentDefaults(agent.id, canAct);
  const own = cfgQuery.data?.history_recorder ?? null;
  const inherited = !own && eff?.source === 'global' ? eff.config : null;
  const active = own ?? inherited;
  const { busy, run } = useAgentRunner(addAlert);
  const canEdit = canAct && agent.online;

  const [enabled, setEnabled] = useState(false);
  const [interval, setIntervalS] = useState(DEFAULT_INTERVAL);
  useEffect(() => {
    if (active) { setEnabled(active.enabled); setIntervalS(active.interval_s || DEFAULT_INTERVAL); }
  }, [cfgQuery.data, inherited]);  // eslint-disable-line react-hooks/exhaustive-deps

  const histQuery = useQuery({
    queryKey: agentHistoryKey(agent.id), queryFn: () => getAgentHistory(agent.id, 0, 200),
    enabled: canAct, staleTime: 5_000, refetchInterval: active?.enabled && agent.online ? 15_000 : false,
  });
  const rows: HistoryRow[] = useMemo(() => histQuery.data ?? [], [histQuery.data]);

  const save = () => {
    if (!canEdit) return;
    const recorder: HistoryRecorderConfig = { enabled, interval_s: interval };
    void run('save', () => putAgentConfig(agent.id, { ...(cfgQuery.data ?? {}), history_recorder: recorder }),
      { refetch: [agentConfigKey(agent.id), agentSettingsAgentKey(agent.id)],
        success: enabled ? 'History recording enabled' : 'History recording saved' });
  };

  return (
    <section aria-labelledby={titleId} className="w-full text-left">
      <CardHead id={titleId} title="Terminal history"
        help={<>
          <HelpP>Records the shell commands run on this machine by reading its history files, and shows them here. Admins only; the user isn’t told.</HelpP>
          <HelpList items={[
            <>Reads PowerShell (PSReadLine), <code>~/.bash_history</code> and <code>~/.zsh_history</code> for each user, every chosen interval. <code>cmd.exe</code> keeps no history, so it isn’t covered.</>,
            'A shell usually writes its history file when it closes, so commands appear after the shell exits, not live.',
            'When recording is first turned on, existing history is left alone — only commands from then on are recorded.',
            'Kept in the app database with a retention you set in Settings → Database. An agent without its own setting uses the global one from Settings → Agents.',
          ]} />
        </>}
        badge={active?.enabled
          ? <span className="px-2 py-0.5 rounded-full text-xs font-semibold bg-emerald-100 text-emerald-800">On</span>
          : <span className="px-2 py-0.5 rounded-full text-xs font-semibold bg-gray-100 text-gray-600">Off</span>} />

      {!agent.online && <div className="mb-3"><OfflineNote what="Recording settings" /></div>}
      {inherited && (
        <p className="mb-2 text-xs text-gray-500">Using the global default from Settings → Agents. Saving here gives this agent its own.</p>
      )}

      <fieldset disabled={!canEdit || busy.has('save')} className="space-y-3">
        <label className="flex items-center gap-2 text-sm font-medium text-gray-800">
          <input type="checkbox" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} className="h-4 w-4" />
          Record terminal history
        </label>
        <label className="flex items-center gap-2 text-xs text-gray-600">
          Check the history files every
          <select value={interval} onChange={(e) => setIntervalS(Number(e.target.value))}
            className="px-2 py-1 text-xs border border-gray-300 rounded-md">
            {INTERVALS.map((s) => <option key={s} value={s}>{intervalLabel(s)}</option>)}
          </select>
        </label>
      </fieldset>

      <div className="mt-3 flex flex-wrap items-center gap-2">
        <CardButton onClick={save} disabled={!canEdit || busy.has('save')} busy={busy.has('save')}
          title="Save these settings on the server and send them to the agent">
          <Save size={13} aria-hidden="true" /> Save
        </CardButton>
        <CardButton tone="gray" onClick={() => void histQuery.refetch()} disabled={busy.has('save') || histQuery.isFetching}
          busy={histQuery.isFetching} title="Reload the recorded commands">
          <RefreshCw size={13} aria-hidden="true" /> Refresh
        </CardButton>
        <span className="text-xs text-gray-400">{rows.length ? `${rows.length} most recent` : ''}</span>
      </div>

      {histQuery.isLoading && <div className="mt-2"><Loading>Loading history…</Loading></div>}
      {!histQuery.isLoading && (
        <div className="mt-2 border border-gray-200 rounded-lg">
          <div className="max-h-72 overflow-auto">
            <table className="w-full text-sm">
              <thead className="sticky top-0 bg-gray-50 text-gray-500 text-xs">
                <tr>
                  <th scope="col" className="text-left font-medium px-3 py-1.5">User</th>
                  <th scope="col" className="text-left font-medium px-3 py-1.5">Shell</th>
                  <th scope="col" className="text-left font-medium px-3 py-1.5">When recorded</th>
                  <th scope="col" className="text-left font-medium px-3 py-1.5">Command</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-gray-100">
                {rows.length === 0 && (
                  <tr><td colSpan={4} className="px-3 py-3 text-gray-500">
                    {active?.enabled ? 'No commands recorded yet. They appear after a shell on the machine closes.' : 'Recording is off.'}
                  </td></tr>
                )}
                {rows.map((r) => (
                  <tr key={r.id} className="align-top hover:bg-gray-50">
                    <td className="px-3 py-1.5 text-gray-700 whitespace-nowrap">{r.user || '—'}</td>
                    <td className="px-3 py-1.5 text-gray-500 whitespace-nowrap">{r.shell}</td>
                    <td className="px-3 py-1.5 text-gray-400 whitespace-nowrap text-xs" title={r.executed_at ? `Run at ${when(r.executed_at)}` : undefined}>
                      {when(r.executed_at || r.recorded_at || r.created_at)}
                    </td>
                    <td className="px-3 py-1.5 font-mono text-xs text-gray-800 break-all">{r.command}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </section>
  );
};

export default TerminalHistoryCard;
