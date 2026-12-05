import { useId, useLayoutEffect, useRef, useState } from 'react';
import { Eraser, Play, Square } from 'lucide-react';
import { uploadAgentFile, type Interpreter, type ShellResult } from '../agentsApi';
import { useAgentJob, jobStateError } from '../useAgentJob';
import { useAgentDefaults, useDefaulted, withValue } from '../agentSettingsApi';
import {
  CardButton, CardHead, ErrorNote, HelpList, HelpP, OfflineNote, Spinner, type AgentCardProps,
} from './common';

/** The agent's interpreters; zsh is macOS only (agent 2.7.0). */
type Interp = Interpreter | 'zsh';

const INTERPRETERS: Record<'windows' | 'linux' | 'macos', { id: Interp; label: string }[]> = {
  windows: [{ id: 'powershell', label: 'PowerShell' }, { id: 'cmd', label: 'Batch (cmd)' }, { id: 'python', label: 'Python' }],
  linux: [{ id: 'bash', label: 'bash' }, { id: 'sh', label: 'sh' }, { id: 'python', label: 'Python' }],
  macos: [{ id: 'zsh', label: 'zsh' }, { id: 'bash', label: 'bash' }, { id: 'sh', label: 'sh' }, { id: 'python', label: 'Python' }],
};

const PLACEHOLDER: Record<Interp, string> = {
  zsh: '#!/bin/zsh\necho "Hello, $1"',
  powershell: 'param($Name = "world")\nWrite-Output "Hello, $Name"',
  cmd: '@echo off\necho Hello %1',
  bash: '#!/usr/bin/env bash\necho "Hello, $1"',
  sh: 'echo "Hello, $1"',
  python: 'import sys\nprint("Hello", sys.argv[1:])',
};

/*
 * Script transfer + run (info.txt): upload a PowerShell / Batch / bash / Python script to the agent and run it with
 * optional flags, streamed. The file goes through the backend (uploadAgentFile), then `script.run` downloads and
 * executes it elevated, and deletes it. Output follows the job.
 */
const ScriptCard = ({ agent, isAdmin }: AgentCardProps) => {
  const uid = useId();
  const mac = agent.os === 'macos';
  const interps = INTERPRETERS[agent.os === 'windows' ? 'windows' : mac ? 'macos' : 'linux'];
  // Pre-filled from Settings → Agents (per-agent override, else global). A Mac starts in zsh (Settings has no macOS
  // field; it would give the Linux default, bash).
  const { defaults } = useAgentDefaults(agent.id, isAdmin);
  const [interp, setInterp] = useDefaulted<Interp>(
    mac ? undefined : defaults?.script[agent.os === 'windows' ? 'windows_interpreter' : 'linux_interpreter'], interps[0].id);
  const [body, setBody] = useState('');
  const [args, setArgs] = useState('');
  const [timeout, setTimeoutS] = useDefaulted<number>(defaults?.script.timeout_s, 300);
  const [uploading, setUploading] = useState(false);
  const [uploadErr, setUploadErr] = useState<string | null>(null);
  const job = useAgentJob<ShellResult>(agent.id);
  const { state, running } = job;
  const outRef = useRef<HTMLPreElement>(null);
  const titleId = `ag-script-${agent.id}`;
  const can = isAdmin && agent.online;
  const busy = running || uploading;
  const win = agent.os === 'windows';
  const runsAs = win ? 'SYSTEM' : 'root';

  useLayoutEffect(() => {
    const el = outRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [state.output.length]);

  const parseArgs = (s: string): string[] =>
    (s.match(/"[^"]*"|'[^']*'|\S+/g) ?? []).map((a) => a.replace(/^["']|["']$/g, ''));

  const submit = async () => {
    const text = body.trim();
    if (!can || busy || !text) return;
    setUploadErr(null);
    setUploading(true);
    try {
      const up = await uploadAgentFile(agent.id, new Blob([body], { type: 'text/plain' }), `script.${interp}`);
      setUploading(false);
      void job.start('script.run',
        { interpreter: interp, url: up.url, sha256: up.sha256, args: parseArgs(args), timeout_s: timeout },
        { streamOutput: true });
    } catch (err) {
      setUploading(false);
      setUploadErr((err as Error)?.message || 'Could not upload the script.');
    }
  };

  const r = state.result;
  const err = jobStateError(state) || uploadErr;
  let statusText = '';
  if (uploading) statusText = 'Uploading…';
  else if (running) statusText = state.cancelling ? 'Cancelling…' : 'Running…';
  else if (state.phase === 'ok' && r) statusText = r.timed_out ? 'Timed out' : `Exited with code ${r.exit_code ?? '?'}`;
  else if (state.phase === 'cancelled') statusText = 'Cancelled';

  return (
    <section aria-labelledby={titleId} className="w-full text-left">
      <CardHead id={titleId} title="Run a script"
        help={<>
          <HelpP>Sends the script to this machine and runs it with the agent's <code>script.run</code> action, streaming its output here.</HelpP>
          <HelpList items={[
            'The text is uploaded to the Local-PVE server; the agent downloads it (checked by its SHA-256), runs it from a temporary folder and deletes it afterwards.',
            win
              ? <>Runs as <strong>SYSTEM</strong> in the background session: no window on the user's screen, no keyboard input, and the user isn't told.</>
              : <>Runs as <strong>root</strong> (the account the agent service runs as), with no keyboard input.</>,
            mac
              ? "Arguments are split on spaces; quote one that contains spaces. Python scripts run with the agent's own Python."
              : 'Arguments are split on spaces; quote one that contains spaces. Python scripts need Python installed on the machine (found on its PATH).',
            'Time limit stops the script if it is still running; Cancel stops it now.',
          ]} />
          <HelpP>Default interpreter and time limit: Settings → Agents.</HelpP>
        </>} />
      {!agent.online && <div className="mb-3"><OfflineNote what="Scripts" /></div>}

      <form onSubmit={(e) => { e.preventDefault(); void submit(); }} className="space-y-2">
        <fieldset disabled={!can || busy} className="space-y-2">
          <div className="flex flex-wrap items-end gap-3">
            <label className="flex items-center gap-2 text-xs text-gray-600"
              title="The program that runs the script (it is saved with the matching extension: .ps1, .bat, .sh, .zsh or .py)">
              Interpreter
              <select value={interp} onChange={(e) => setInterp(e.target.value as Interp)}
                className="px-2 py-1 text-xs border border-gray-300 rounded-md">
                {interps.map((i) => <option key={i.id} value={i.id}>{i.label}</option>)}
              </select>
            </label>
            <label className="flex items-center gap-2 text-xs text-gray-600"
              title="The script is stopped if it is still running after this long">
              Time limit
              <select value={timeout} onChange={(e) => setTimeoutS(Number(e.target.value))}
                className="px-2 py-1 text-xs border border-gray-300 rounded-md">
                {withValue([30, 60, 300, 900, 1800, 3600], timeout).map((t) => <option key={t} value={t}>{t < 60 ? `${t} s` : `${t / 60} min`}</option>)}
              </select>
            </label>
          </div>
          <label htmlFor={`${uid}-body`} className="sr-only">Script</label>
          <textarea id={`${uid}-body`} value={body} onChange={(e) => setBody(e.target.value)} rows={6}
            spellCheck={false} autoCapitalize="off" autoComplete="off" placeholder={PLACEHOLDER[interp]}
            className="w-full px-3 py-2 font-mono text-sm border border-gray-300 rounded-lg resize-y focus:outline-none focus:ring-2 focus:ring-blue-500/30 focus:border-blue-500" />
          <label className="block text-xs text-gray-600"
            title="Passed to the script after its path; split on spaces, quote an argument that contains spaces">
            Arguments (flags)
            <input value={args} onChange={(e) => setArgs(e.target.value)} placeholder='e.g. --verbose "C:\\path with space"'
              className="mt-1 w-full px-3 py-1.5 font-mono text-sm border border-gray-300 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-500/30 focus:border-blue-500" />
          </label>
        </fieldset>

        <div className="flex flex-wrap items-center gap-2">
          {running ? (
            <CardButton tone="red" onClick={() => void job.cancel()} disabled={state.cancelling || !state.jobId} busy={state.cancelling}
              title="Ask the agent to stop the running script now">
              <Square size={13} aria-hidden="true" /> Cancel
            </CardButton>
          ) : (
            <CardButton type="submit" disabled={!can || busy || !body.trim()} busy={uploading}
              title={`Upload the script and run it on ${agent.name || agent.hostname} as ${runsAs}`}>
              <Play size={13} aria-hidden="true" /> Run script
            </CardButton>
          )}
          <CardButton tone="gray" onClick={() => { job.reset(); setUploadErr(null); }} disabled={busy || state.phase === 'idle'}
            title="Clear the output shown here (nothing changes on the machine)">
            <Eraser size={13} aria-hidden="true" /> Clear
          </CardButton>
          <span className="text-xs text-gray-500">Runs as {runsAs}.</span>
        </div>
      </form>

      {(state.phase !== 'idle' || uploading || uploadErr) && (
        <div className="mt-3 space-y-2">
          <div className="flex items-center gap-2 text-xs" role="status">
            {busy && <Spinner />}
            {statusText && <span className={`font-semibold ${state.phase === 'ok' && r && r.exit_code === 0 ? 'text-emerald-700' : busy ? 'text-gray-700' : 'text-amber-700'}`}>{statusText}</span>}
          </div>
          {err && <ErrorNote>{err}</ErrorNote>}
          {state.phase !== 'idle' && (
            <pre ref={outRef} className="lp-ag-term max-h-80" tabIndex={0} aria-label="Script output">
              {state.output.map((o) => (
                <span key={o.seq} className={o.stream === 'stderr' ? 'lp-ag-term-err' : o.stream === 'progress' ? 'lp-ag-term-note' : undefined}>{o.data}</span>
              ))}
              {state.output.length === 0 && !running && <span className="lp-ag-term-note">(no output)</span>}
            </pre>
          )}
        </div>
      )}
    </section>
  );
};

export default ScriptCard;
