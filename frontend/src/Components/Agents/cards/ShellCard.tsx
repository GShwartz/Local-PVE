import { useEffect, useId, useLayoutEffect, useRef, useState } from 'react';
import { Eraser, Play, Square } from 'lucide-react';
import type { ShellResult } from '../agentsApi';
import { useAgentJob, jobStateError } from '../useAgentJob';
import { useAgentDefaults, useDefaulted, withValue } from '../agentSettingsApi';
import {
  CardButton, CardHead, ErrorNote, HelpList, HelpP, OfflineNote, Spinner, type AgentCardProps,
} from './common';

const SHELLS = {
  windows: [
    { id: 'powershell', label: 'PowerShell', tip: 'Run the command with Windows PowerShell' },
    { id: 'cmd', label: 'cmd', tip: 'Run the command with the Command Prompt (cmd.exe)' },
  ],
  linux: [
    { id: 'bash', label: 'bash', tip: 'Run the command with bash' },
    { id: 'sh', label: 'sh', tip: 'Run the command with the POSIX shell (sh)' },
  ],
  // macOS (agent 2.7.0): zsh is the Mac's default shell; its bash is the old 3.2.
  macos: [
    { id: 'zsh', label: 'zsh', tip: 'Run the command with zsh (the macOS default shell)' },
    { id: 'bash', label: 'bash', tip: 'Run the command with bash (version 3.2 on macOS)' },
    { id: 'sh', label: 'sh', tip: 'Run the command with the POSIX shell (sh)' },
  ],
} as const;

const TIMEOUTS = [30, 60, 300, 900, 1800, 3600];

/*
 * Command shell: runs `shell.run` (elevated: the agent is LocalSystem / root) and streams its
 * output by polling the job (`?since=`). Running / exit code follow the job, not the HTTP call.
 * Ctrl+Enter runs; Cancel asks the backend to stop the job.
 */
const ShellCard = ({ agent, isAdmin }: AgentCardProps) => {
  const uid = useId();
  const mac = agent.os === 'macos';
  const shells = SHELLS[agent.os === 'windows' ? 'windows' : mac ? 'macos' : 'linux'];
  // Pre-filled from Settings → Agents (per-agent override, else global). Settings has no macOS shell field (a Mac
  // gets the Linux values, bash), so a Mac starts in zsh, its own default.
  const { defaults } = useAgentDefaults(agent.id, isAdmin);
  const [shell, setShell] = useDefaulted<string>(
    mac ? undefined : defaults?.shell[agent.os === 'windows' ? 'windows_shell' : 'linux_shell'], shells[0].id);
  const [command, setCommand] = useState('');
  const [timeout, setTimeoutS] = useDefaulted<number>(defaults?.shell.timeout_s, 300);
  const [ran, setRan] = useState<{ shell: string; command: string } | null>(null);
  const job = useAgentJob<ShellResult>(agent.id);
  const { state, running } = job;
  const outRef = useRef<HTMLPreElement>(null);
  const stick = useRef(true);
  const [now, setNow] = useState(Date.now());
  const titleId = `ag-shell-${agent.id}`;
  const can = isAdmin && agent.online;
  const win = agent.os === 'windows';
  const runsAs = win ? 'SYSTEM' : 'root';

  // Elapsed time while the command runs.
  useEffect(() => {
    if (!running) return;
    const t = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(t);
  }, [running]);

  // Keep the output scrolled to the end unless the user scrolled up to read.
  useLayoutEffect(() => {
    const el = outRef.current;
    if (el && stick.current) el.scrollTop = el.scrollHeight;
  }, [state.output.length]);

  const submit = () => {
    const cmd = command.trim();
    if (!can || running || !cmd) return;
    stick.current = true;
    setRan({ shell, command: cmd });
    void job.start('shell.run', { shell, command: cmd, timeout_s: timeout }, { streamOutput: true });
  };

  const r = state.result;
  const err = jobStateError(state);
  const elapsed = state.startedAt ? ((state.endedAt ?? now) - state.startedAt) / 1000 : 0;
  let statusText = '';
  if (running) statusText = state.cancelling ? 'Cancelling…' : `Running… ${Math.floor(elapsed)} s`;
  else if (state.phase === 'ok' && r) {
    statusText = r.timed_out
      ? `Timed out after ${r.duration_s.toFixed(1)} s`
      : `Exited with code ${r.exit_code ?? '?'} in ${r.duration_s.toFixed(1)} s`;
  } else if (state.phase === 'cancelled') statusText = `Cancelled after ${Math.round(elapsed)} s`;

  return (
    <section aria-labelledby={titleId} className="w-full text-left">
      <CardHead id={titleId} title="Command shell"
        help={<>
          <HelpP>Runs one command on this machine with the agent's <code>shell.run</code> action and streams its output here as it arrives.</HelpP>
          <HelpList items={[
            win
              ? <>Runs as <strong>SYSTEM</strong> (the agent service's account) in the background session: nothing appears on the user's screen and the user isn't told.</>
              : <>Runs as <strong>root</strong> (the account the agent service runs as).</>,
            'There is no keyboard input: a command that waits for input or a prompt hangs until the time limit.',
            'Time limit stops the command if it is still running; Cancel stops it now. Output over 2 MB keeps only the latest part.',
            'The command text is written to the audit log; its output is not.',
          ]} />
          <HelpP>Default shell and time limit: Settings → Agents.</HelpP>
        </>} />

      {!agent.online && <div className="mb-3"><OfflineNote what="Commands" /></div>}

      <form
        onSubmit={(e) => { e.preventDefault(); submit(); }}
        className="space-y-2"
      >
        <fieldset disabled={!can || running} className="space-y-2">
          <div className="flex flex-wrap items-end gap-3">
            <div className="lp-seg lp-seg-sm" role="radiogroup" aria-label="Shell">
              {shells.map((s) => (
                <label key={s.id} title={s.tip}>
                  <input type="radio" name={`${uid}-shell`} value={s.id} checked={shell === s.id} onChange={() => setShell(s.id)} />
                  <span>{s.label}</span>
                </label>
              ))}
            </div>
            <label className="flex items-center gap-2 text-xs text-gray-600"
              title="The command is stopped if it is still running after this long">
              Time limit
              <select value={timeout} onChange={(e) => setTimeoutS(Number(e.target.value))}
                className="px-2 py-1 text-xs border border-gray-300 rounded-md">
                {withValue(TIMEOUTS, timeout).map((t) => <option key={t} value={t}>{t < 60 ? `${t} s` : `${t / 60} min`}</option>)}
              </select>
            </label>
          </div>

          <label htmlFor={`${uid}-cmd`} className="sr-only">Command</label>
          <textarea
            id={`${uid}-cmd`}
            value={command}
            onChange={(e) => setCommand(e.target.value)}
            onKeyDown={(e) => { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); submit(); } }}
            rows={3}
            spellCheck={false}
            autoCapitalize="off"
            autoComplete="off"
            placeholder={agent.os === 'windows' ? 'Get-Service | Where-Object Status -eq Running' : 'df -h && uptime'}
            aria-describedby={`${uid}-hint`}
            className="w-full px-3 py-2 font-mono text-sm border border-gray-300 rounded-lg resize-y focus:outline-none focus:ring-2 focus:ring-blue-500/30 focus:border-blue-500"
          />
        </fieldset>

        <div className="flex flex-wrap items-center gap-2">
          {running ? (
            <CardButton tone="red" onClick={() => void job.cancel()} disabled={state.cancelling || !state.jobId} busy={state.cancelling}
              title="Ask the agent to stop the running command now">
              <Square size={13} aria-hidden="true" /> Cancel
            </CardButton>
          ) : (
            <CardButton type="submit" disabled={!can || !command.trim()}
              title={`Run the command on ${agent.name || agent.hostname} as ${runsAs} (Ctrl+Enter)`}>
              <Play size={13} aria-hidden="true" /> Run
            </CardButton>
          )}
          <CardButton tone="gray" onClick={() => { job.reset(); setRan(null); }} disabled={running || state.phase === 'idle'}
            title="Clear the output shown here (nothing changes on the machine)">
            <Eraser size={13} aria-hidden="true" /> Clear
          </CardButton>
          <span id={`${uid}-hint`} className="text-xs text-gray-500">Ctrl+Enter runs the command · runs as {runsAs}.</span>
        </div>
      </form>

      {state.phase !== 'idle' && (
        <div className="mt-3 space-y-2">
          <div className="flex flex-wrap items-center gap-2 text-xs" role="status">
            {running && <Spinner />}
            {ran && <code className="font-mono text-gray-600 truncate max-w-full" title={ran.command}>{ran.shell}&gt; {ran.command}</code>}
            {statusText && (
              <span className={`font-semibold ${state.phase === 'ok' && r && !r.timed_out && r.exit_code === 0 ? 'text-emerald-700' : running ? 'text-gray-700' : 'text-amber-700'}`}>
                {statusText}
              </span>
            )}
          </div>
          {err && <ErrorNote>{err}</ErrorNote>}
          <pre
            ref={outRef}
            className="lp-ag-term max-h-80"
            tabIndex={0}
            aria-label="Command output"
            onScroll={(e) => {
              const el = e.currentTarget;
              stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 24;
            }}
          >
            {state.truncated && <span className="lp-ag-term-note">[earlier output was dropped: over 2 MB]{'\n'}</span>}
            {state.output.map((o) => (
              <span key={o.seq} className={o.stream === 'stderr' ? 'lp-ag-term-err' : o.stream === 'progress' ? 'lp-ag-term-note' : undefined}>{o.data}</span>
            ))}
            {state.output.length === 0 && !running && <span className="lp-ag-term-note">(no output)</span>}
          </pre>
        </div>
      )}
    </section>
  );
};

export default ShellCard;
