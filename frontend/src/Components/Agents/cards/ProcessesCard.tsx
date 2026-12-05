import { useId, useMemo, useState } from 'react';
import { FiXOctagon } from 'react-icons/fi';
import { ArrowDown, ArrowUp, X } from 'lucide-react';
import ConfirmActionDialog from '../../TableComponents/ActionButtons/ConfirmActionDialog';
import { agentActionKey, runActionResult, type ProcessInfo } from '../agentsApi';
import { formatBytes } from '../agentUtils';
import { useAgentRunner } from '../useAgentJob';
import {
  CardHead, ErrorNote, HelpList, HelpP, Loading, OfflineNote, ReloadButton, Spinner, readError, useAgentRead,
  type AgentCardProps,
} from './common';

type SortKey = 'name' | 'pid' | 'user' | 'cpu_percent' | 'memory_rss';
const COLUMNS: { key: SortKey; label: string; numeric?: boolean }[] = [
  { key: 'name', label: 'Name' },
  { key: 'pid', label: 'PID', numeric: true },
  { key: 'user', label: 'User' },
  { key: 'cpu_percent', label: 'CPU', numeric: true },
  { key: 'memory_rss', label: 'Memory', numeric: true },
];

const collator = new Intl.Collator(undefined, { numeric: true, sensitivity: 'base' });

/*
 * Processes: the agent's `processes.list`, sortable (header buttons, aria-sort on the sorted
 * column) and filterable; with the End processes permission one can be ended (confirm first). A kill stays busy until the
 * action has ended and the list has been read again.
 */
const ProcessesCard = ({ agent, canAct, canRead = canAct, addAlert }: AgentCardProps) => {
  const uid = useId();
  const can = canAct && agent.online;
  const list = useAgentRead<{ processes: ProcessInfo[] }>(agent, 'processes.list', canRead && agent.online, { waitS: 15 });
  const { busy, run } = useAgentRunner(addAlert);
  const [filter, setFilter] = useState('');
  const [sort, setSort] = useState<{ key: SortKey; dir: 'ascending' | 'descending' }>({ key: 'cpu_percent', dir: 'descending' });
  const [confirm, setConfirm] = useState<ProcessInfo | null>(null);
  const [status, setStatus] = useState('');
  const titleId = `ag-proc-${agent.id}`;
  const canKill = can && agent.capabilities.includes('processes.kill');

  const rows = useMemo(() => {
    const q = filter.trim().toLowerCase();
    const all = list.data?.processes ?? [];
    const filtered = q
      ? all.filter((p) => p.name?.toLowerCase().includes(q) || String(p.pid).includes(q)
        || p.user?.toLowerCase().includes(q) || p.cmdline?.toLowerCase().includes(q))
      : all;
    const col = COLUMNS.find((c) => c.key === sort.key)!;
    const f = sort.dir === 'ascending' ? 1 : -1;
    return [...filtered].sort((a, b) => {
      const av = a[sort.key];
      const bv = b[sort.key];
      if (col.numeric) return f * ((Number(av) || 0) - (Number(bv) || 0));
      return f * collator.compare(String(av ?? ''), String(bv ?? ''));
    });
  }, [list.data, filter, sort]);

  const sortBy = (key: SortKey) => {
    const numeric = COLUMNS.find((c) => c.key === key)?.numeric;
    const dir = sort.key === key
      ? (sort.dir === 'ascending' ? 'descending' : 'ascending')
      : (numeric ? 'descending' : 'ascending'); // numbers: biggest first is the useful start
    setSort({ key, dir });
    setStatus(`Sorted by ${COLUMNS.find((c) => c.key === key)?.label}, ${dir}.`);
  };

  const kill = (p: ProcessInfo) =>
    run(`kill-${p.pid}`, () => runActionResult<{ killed: number[] }>(agent.id, 'processes.kill', { pid: p.pid }, { waitS: 15 }), {
      refetch: [agentActionKey(agent.id, 'processes.list')],
      success: `Ended ${p.name} (PID ${p.pid})`,
    });

  const total = list.data?.processes.length ?? 0;

  return (
    <section aria-labelledby={titleId} className="w-full text-left">
      <CardHead id={titleId} title="Processes"
        help={<>
          <HelpP>Every process running on the machine, with its user, CPU and memory (<code>processes.list</code>). The list is a snapshot: ↻ reads it again.</HelpP>
          <HelpList items={[
            'Click a column heading to sort; the filter matches name, PID, user and command line.',
            <><strong>End</strong> (<code>processes.kill</code>, asks first) stops the process at once, like Task Manager's End task: it gets no chance to save its work. Ending a system process can make the machine unstable.</>,
          ]} />
        </>}
        badge={list.data && <span className="text-xs text-gray-500">{filter ? `${rows.length} of ${total}` : total}</span>}>
        {canRead && agent.online && (
          <ReloadButton label="Reload processes" onClick={() => list.refetch()} spinning={list.isFetching} disabled={list.isFetching} />
        )}
      </CardHead>

      {!agent.online && <OfflineNote what="The process list and ending processes" />}
      {canRead && agent.online && list.isLoading && <Loading>Reading processes…</Loading>}
      {canRead && agent.online && list.error && <ErrorNote>Couldn't list processes: {readError(list.error)}</ErrorNote>}

      {list.data && (
        <>
          <div className="relative mb-2 max-w-xs">
            <label htmlFor={`${uid}-f`} className="sr-only">Filter processes</label>
            <input
              id={`${uid}-f`}
              type="search"
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
              placeholder="Filter by name, PID, user or command…"
              className="w-full pl-3 pr-8 py-1.5 text-sm border border-gray-300 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-500/30 focus:border-blue-500"
            />
            {filter && (
              <button type="button" onClick={() => setFilter('')} aria-label="Clear filter" title="Clear filter"
                className="absolute right-1.5 top-1/2 -translate-y-1/2 p-1 rounded text-gray-500 hover:bg-gray-200">
                <X size={13} aria-hidden="true" />
              </button>
            )}
          </div>

          <div className="lp-ag-proc" tabIndex={0} role="region" aria-labelledby={`${uid}-cap`}>
            <table>
              <caption id={`${uid}-cap`} className="sr-only">Processes on {agent.name || agent.hostname}</caption>
              <thead>
                <tr>
                  {COLUMNS.map((c) => (
                    <th key={c.key} scope="col" data-col={c.key}
                      {...(sort.key === c.key ? { 'aria-sort': sort.dir } : {})}>
                      <button type="button" onClick={() => sortBy(c.key)} {...({ 'aria-description': 'Sortable' } as Record<string, string>)}>
                        {c.label}
                        <span className="lp-ag-sorticon" aria-hidden="true">
                          {sort.key === c.key && (sort.dir === 'ascending' ? <ArrowUp size={12} /> : <ArrowDown size={12} />)}
                        </span>
                      </button>
                    </th>
                  ))}
                  {canKill && <th scope="col" data-col="kill"><span className="sr-only">End process</span></th>}
                </tr>
              </thead>
              <tbody>
                {rows.map((p) => {
                  const killing = busy.has(`kill-${p.pid}`);
                  return (
                    <tr key={p.pid}>
                      <td data-col="name" data-label="Name">
                        <span className="block font-medium text-gray-800 truncate" title={p.cmdline || p.name}>{p.name}</span>
                      </td>
                      <td data-col="pid" data-label="PID" className="tabular-nums">{p.pid}</td>
                      <td data-col="user" data-label="User"><span className="block truncate" title={p.user ?? ''}>{p.user ?? '—'}</span></td>
                      <td data-col="cpu_percent" data-label="CPU" className="tabular-nums">{p.cpu_percent == null ? '—' : `${p.cpu_percent.toFixed(1)}%`}</td>
                      <td data-col="memory_rss" data-label="Memory" className="tabular-nums">{formatBytes(p.memory_rss)}</td>
                      {canKill && (
                        <td data-col="kill">
                          <button
                            type="button"
                            onClick={() => { if (!killing) setConfirm(p); }}
                            aria-disabled={killing || undefined}
                            aria-label={`End ${p.name} (PID ${p.pid})`}
                            title={`End ${p.name} now (asks first; unsaved work in it is lost)`}
                            className="inline-flex items-center gap-1 px-2 py-1 rounded-md text-xs font-semibold text-red-700 hover:bg-red-50 aria-disabled:opacity-50 aria-disabled:cursor-wait"
                          >
                            {killing ? <Spinner /> : <FiXOctagon aria-hidden="true" />} End
                          </button>
                        </td>
                      )}
                    </tr>
                  );
                })}
                {rows.length === 0 && (
                  <tr><td colSpan={canKill ? 6 : 5} className="py-6 text-center text-sm text-gray-500 italic">No process matches “{filter}”.</td></tr>
                )}
              </tbody>
            </table>
          </div>
          <p role="status" className="sr-only">{status}</p>
        </>
      )}

      {confirm && (
        <ConfirmActionDialog
          title={`End ${confirm.name}?`}
          message={`PID ${confirm.pid}${confirm.user ? `, run by ${confirm.user}` : ''}. Unsaved work in it is lost. If it's a system process, the machine may become unstable.`}
          confirmLabel="End process"
          icon={FiXOctagon}
          tone="danger"
          onConfirm={() => { const p = confirm; setConfirm(null); void kill(p); }}
          onCancel={() => setConfirm(null)}
        />
      )}
    </section>
  );
};

export default ProcessesCard;
