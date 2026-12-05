import { useCallback, useEffect, useRef, useState } from 'react';
import { useQueryClient, type QueryKey } from '@tanstack/react-query';
import {
  agentErrorText, agentsKey, cancelJob, jobErrorText, runAction,
  type JobError, type JobOutput, type JobStatus,
} from './agentsApi';

/*
 * Long agent actions (shell.run, winupdate.run, screenshot, …): start the action, then poll its
 * job until it ends. The UI's "busy" state follows the job, not the HTTP call that started it:
 * `running` stays true until the job has a final status.
 */

export type JobPhase = 'idle' | 'starting' | JobStatus;

export interface AgentJobState<R = unknown> {
  phase: JobPhase;
  jobId: string | null;
  action: string | null;
  output: JobOutput[];
  result?: R;
  error?: JobError;
  /** Set when the start or a poll failed over HTTP (offline agent, not admin, …). */
  httpError?: string;
  truncated?: boolean;
  startedAt: number | null;
  endedAt: number | null;
  cancelling: boolean;
}

const IDLE: AgentJobState = {
  phase: 'idle', jobId: null, action: null, output: [], startedAt: null, endedAt: null, cancelling: false,
};

export const isRunningPhase = (p: JobPhase) => p === 'starting' || p === 'running';

export const useAgentJob = <R = unknown>(agentId: string) => {
  const [state, setState] = useState<AgentJobState<R>>(IDLE as AgentJobState<R>);
  // The latest state, readable synchronously (setState updaters run later).
  const cur = useRef<AgentJobState<R>>(IDLE as AgentJobState<R>);
  const abort = useRef<AbortController | null>(null);

  const update = useCallback((fn: (s: AgentJobState<R>) => AgentJobState<R>) => {
    cur.current = fn(cur.current);
    setState(cur.current);
    return cur.current;
  }, []);

  useEffect(() => () => abort.current?.abort(), []);

  const start = useCallback(async (
    action: string,
    params: Record<string, unknown> = {},
    opts: { waitS?: number; streamOutput?: boolean } = {},
  ): Promise<AgentJobState<R>> => {
    abort.current?.abort();
    const ctrl = new AbortController();
    abort.current = ctrl;
    update(() => ({ ...(IDLE as AgentJobState<R>), phase: 'starting', action, startedAt: Date.now() }));
    try {
      const job = await runAction<R>(agentId, action, params, {
        waitS: opts.waitS,
        signal: ctrl.signal,
        onStart: (jobId) => {
          if (!ctrl.signal.aborted) update((s) => ({ ...s, jobId, phase: 'running' }));
        },
        onOutput: opts.streamOutput === false ? undefined
          : (lines) => { if (!ctrl.signal.aborted) update((s) => ({ ...s, output: [...s.output, ...lines] })); },
      });
      if (ctrl.signal.aborted) return cur.current;
      return update((s) => ({
        ...s, jobId: job.job_id, phase: job.status, result: job.result, error: job.error,
        truncated: job.truncated, endedAt: Date.now(), cancelling: false,
      }));
    } catch (err) {
      if ((err as Error)?.name === 'AbortError' || ctrl.signal.aborted) return cur.current;
      return update((s) => ({ ...s, phase: 'error', httpError: agentErrorText(err), endedAt: Date.now(), cancelling: false }));
    } finally {
      if (abort.current === ctrl) abort.current = null;
    }
  }, [agentId, update]);

  /** Ask the backend to cancel the job; the polling ends when the job reports `cancelled`. */
  const cancel = useCallback(async () => {
    const jobId = cur.current.jobId;
    if (!jobId || !isRunningPhase(cur.current.phase)) return;
    update((s) => ({ ...s, cancelling: true }));
    try {
      await cancelJob(agentId, jobId);
    } catch (err) {
      update((s) => ({ ...s, cancelling: false, httpError: agentErrorText(err) }));
    }
  }, [agentId, update]);

  const reset = useCallback(() => {
    abort.current?.abort();
    update(() => IDLE as AgentJobState<R>);
  }, [update]);

  return { state, running: isRunningPhase(state.phase), start, cancel, reset };
};

/** The message for a job that failed (or failed over HTTP); null otherwise. A cancel the user
 *  asked for is not an error: show it as a status. */
export const jobStateError = (s: AgentJobState) => {
  if (s.httpError) return s.httpError;
  if (s.phase === 'error' || s.phase === 'timeout') {
    return jobErrorText({ status: s.phase, error: s.error });
  }
  return null;
};

/*
 * Short writes on an agent (kill a process, toggle a startup item, enable RDP, rename, …).
 * Like the firewall runner: a control stays busy until the action's job has ended AND the data
 * it changed has been refetched, so the spinner stops when the new state is on screen.
 */
export const useAgentRunner = (addAlert: (msg: string, type: string) => void) => {
  const queryClient = useQueryClient();
  const [busy, setBusy] = useState<Set<string>>(new Set());
  const mark = (id: string, on: boolean) =>
    setBusy((prev) => {
      const next = new Set(prev);
      if (on) next.add(id); else next.delete(id);
      return next;
    });

  /**
   * `id` names the busy control. `write` throws on failure (HTTP error or AgentActionError).
   * `refetch` lists more query keys to reload afterwards (the agents list always is).
   * Resolves the write's value, or undefined after an error (shown as an alert, or passed to
   * `onError` for inline display).
   */
  const run = useCallback(async <T,>(
    id: string,
    write: () => Promise<T>,
    opts: { refetch?: QueryKey[]; success?: string; onError?: (msg: string) => void } = {},
  ): Promise<T | undefined> => {
    mark(id, true);
    try {
      const value = await write();
      await Promise.all([agentsKey, ...(opts.refetch ?? [])].map((key) =>
        queryClient.refetchQueries({ queryKey: key, exact: true })));
      if (opts.success) addAlert(opts.success, 'success');
      return value;
    } catch (err) {
      const msg = agentErrorText(err);
      if (opts.onError) opts.onError(msg); else addAlert(msg, 'error');
      return undefined;
    } finally {
      mark(id, false);
    }
  }, [addAlert, queryClient]);

  return { busy, run };
};
