import { useMemo, useState } from 'react';
import { Download, Play, Square, Trash2 } from 'lucide-react';
import { type ShellResult } from '../agentsApi';
import { useAgentJob, jobStateError } from '../useAgentJob';
import {
  CardButton, CardHead, ErrorNote, HelpList, HelpP, Loading, OfflineNote, ReloadButton, readError, useAgentRead, type AgentCardProps,
} from './common';

interface InstalledApp { name: string; version: string; publisher: string; id: string; uninstall: string }
interface AppsResult { apps: InstalledApp[]; count: number }

/*
 * Applications (info.txt): list installed apps, install by winget id, uninstall, and run a program. apps.list reads
 * the uninstall registry keys; install/uninstall stream winget output. Admin only.
 */
const AppsCard = ({ agent, canAct, canRead = canAct }: AgentCardProps) => {
  const q = useAgentRead<AppsResult>(agent, 'apps.list', canRead && agent.online, { waitS: 25 });
  const job = useAgentJob<{ id?: string; exit_code?: number; ok?: boolean }>(agent.id);
  const execJob = useAgentJob<ShellResult>(agent.id);
  const [filter, setFilter] = useState('');
  const [wingetId, setWingetId] = useState('');
  const [execPath, setExecPath] = useState('');
  const [execArgs, setExecArgs] = useState('');
  const titleId = `ag-apps-${agent.id}`;
  const can = canAct && agent.online;
  const busy = job.running;

  const apps = useMemo(() => {
    const f = filter.trim().toLowerCase();
    const list = q.data?.apps ?? [];
    return f ? list.filter((a) => a.name.toLowerCase().includes(f) || (a.publisher ?? '').toLowerCase().includes(f)) : list;
  }, [q.data, filter]);

  const install = () => {
    const id = wingetId.trim();
    if (!can || busy || !id) return;
    void job.start('apps.install', { id }, { streamOutput: true });
  };
  const uninstall = (id: string) => {
    if (!can || busy) return;
    void job.start('apps.uninstall', { id }, { streamOutput: true });
  };
  const runExec = async () => {
    const path = execPath.trim();
    if (!can || !path) return;
    const args = (execArgs.match(/"[^"]*"|'[^']*'|\S+/g) ?? []).map((a) => a.replace(/^["']|["']$/g, ''));
    await execJob.start('apps.execute', { path, args });
  };

  const jobErr = jobStateError(job.state);

  return (
    <section aria-labelledby={titleId} className="w-full text-left">
      <CardHead id={titleId} title="Applications"
        help={<>
          <HelpP>Installed programs, installing and removing them, and starting a program on the machine.</HelpP>
          <HelpList items={[
            <>The list (<code>apps.list</code>) comes from Windows' uninstall registry keys, the same as Settings → Apps.</>,
            <><strong>Install</strong> (<code>apps.install</code>) and the 🗑 uninstall button (<code>apps.uninstall</code>) run <strong>winget</strong> as SYSTEM, silently, for the whole machine, with its output shown here. Find ids with <code>winget search</code> or on winget.run. Apps that winget doesn't know report an error.</>,
            <><strong>Run a program</strong> (<code>apps.execute</code>) starts it on the signed-in user's desktop, so they see it (Settings → Agents can make it run hidden as SYSTEM instead). It doesn't wait for the program to finish.</>,
          ]} />
        </>}
        badge={q.data && <span className="text-xs text-gray-500">{q.data.count} installed</span>}>
        {canRead && agent.online && <ReloadButton label="Reload apps" onClick={() => q.refetch()} spinning={q.isFetching} />}
      </CardHead>
      {!agent.online && <div className="mb-3"><OfflineNote what="Applications" /></div>}

      {/* Install by winget id + run a program */}
      <div className="grid gap-2 md:grid-cols-2 mb-3">
        <form onSubmit={(e) => { e.preventDefault(); install(); }} className="flex items-end gap-2">
          <label className="flex-1 text-xs text-gray-600">Install (winget id)
            <input value={wingetId} onChange={(e) => setWingetId(e.target.value)} placeholder="Mozilla.Firefox" disabled={!can || busy}
              className="mt-1 w-full px-3 py-1.5 text-sm border border-gray-300 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-500/30 focus:border-blue-500" />
          </label>
          <CardButton type="submit" disabled={!can || busy || !wingetId.trim()}
            title="Install this winget package silently for the whole machine"><Download size={13} aria-hidden="true" /> Install</CardButton>
        </form>
        <form onSubmit={(e) => { e.preventDefault(); void runExec(); }} className="flex items-end gap-2">
          <label className="flex-1 text-xs text-gray-600">Run a program
            <input value={execPath} onChange={(e) => setExecPath(e.target.value)} placeholder="C:\\Windows\\notepad.exe" disabled={!can || execJob.running}
              className="mt-1 w-full px-3 py-1.5 font-mono text-sm border border-gray-300 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-500/30 focus:border-blue-500" />
          </label>
          <input value={execArgs} onChange={(e) => setExecArgs(e.target.value)} placeholder="args" disabled={!can || execJob.running}
            className="w-20 mt-auto px-2 py-1.5 text-sm border border-gray-300 rounded-lg" aria-label="Program arguments"
            title="Arguments for the program; quote one that contains spaces" />
          <CardButton type="submit" tone="gray" disabled={!can || execJob.running || !execPath.trim()}
            title="Start this program on the machine (on the signed-in user's desktop by default)"><Play size={13} aria-hidden="true" /> Run</CardButton>
        </form>
      </div>

      {(job.state.phase !== 'idle') && (
        <div className="mb-3 space-y-1.5">
          <div className="flex items-center gap-2 text-xs" role="status">
            {busy && <CardButton tone="red" onClick={() => void job.cancel()} disabled={job.state.cancelling} title="Stop winget now"><Square size={12} aria-hidden="true" /> Cancel</CardButton>}
            <span className="font-semibold text-gray-700">{busy ? 'Working…' : job.state.result?.ok ? 'Done' : `Finished (exit ${job.state.result?.exit_code ?? '?'})`}</span>
          </div>
          {jobErr && <ErrorNote>{jobErr}</ErrorNote>}
          <pre className="lp-ag-term max-h-56" aria-label="winget output">
            {job.state.output.map((o) => <span key={o.seq}>{o.data}</span>)}
          </pre>
        </div>
      )}
      {execJob.state.phase !== 'idle' && (
        <p className="mb-2 text-xs" role="status">
          {execJob.running ? 'Starting…' : jobStateError(execJob.state) ? <span className="text-red-700">{jobStateError(execJob.state)}</span> : <span className="text-emerald-700">Started on the machine.</span>}
        </p>
      )}

      {q.isLoading && <Loading>Loading installed apps…</Loading>}
      {q.error && <ErrorNote>{readError(q.error)}</ErrorNote>}
      {q.data && (
        <>
          <input value={filter} onChange={(e) => setFilter(e.target.value)} placeholder={`Filter ${q.data.count} apps…`}
            aria-label="Filter apps" className="w-full mb-2 px-3 py-1.5 text-sm border border-gray-300 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-500/30 focus:border-blue-500" />
          <div className="border border-gray-200 rounded-lg">
            <ul className="max-h-72 overflow-y-auto divide-y divide-gray-100 text-sm" aria-label="Installed applications">
              {apps.length === 0 && <li className="px-3 py-2 text-gray-500">No apps match.</li>}
              {apps.slice(0, 300).map((a) => (
                <li key={a.id} className="flex items-center gap-2 px-3 py-1.5 hover:bg-gray-50">
                  <span className="min-w-0 flex-1">
                    <span className="truncate block" title={a.name}>{a.name}</span>
                    <span className="text-xs text-gray-400">{[a.version, a.publisher].filter(Boolean).join(' · ')}</span>
                  </span>
                  <button type="button" onClick={() => uninstall(a.id)} disabled={!can || busy}
                    title={`Uninstall ${a.name} with winget (silently, no confirmation)`} aria-label={`Uninstall ${a.name}`}
                    className="p-1.5 rounded-md text-red-600 hover:bg-red-50 disabled:opacity-40 shrink-0">
                    <Trash2 size={14} aria-hidden="true" />
                  </button>
                </li>
              ))}
            </ul>
          </div>
          <p className="text-xs text-gray-500 mt-1">Uninstall uses winget by the app's id; some apps aren't in winget and will report an error.</p>
        </>
      )}
    </section>
  );
};

export default AppsCard;
