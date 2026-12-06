import { useCallback, useEffect, useId, useLayoutEffect, useRef, useState } from 'react';
import { ArrowDownToLine, Copy, Square } from 'lucide-react';
import { useQueryClient } from '@tanstack/react-query';
import { useAccess } from '../../../../access';
import { errorText, usePveQuery, type AddAlert } from '../../pveAdminApi';
import { Btn, KeyValues, Loading, Note, fmtDuration, fmtTime, useConfirm } from '../../ui';
import TaskStatePill from './TaskStatePill';
import { fetchLog, stopTask, taskPath, type LogLine, type TaskStatusInfo } from './tasksApi';
import '../../../../CSS/pve-tasks.css';

/**
 * A Proxmox task's status and log in a modal (reusable: any page that started a task can show it).
 * Mount it only while open. The log opens at its newest lines (the last 1000; "Show earlier lines" loads more),
 * follows while the task runs (status every 1.5 s, new lines appended) and stays at the bottom only while the
 * reader is there. Admins can stop a running task (asks first). The UPID names the node the task ran on.
 */
const TAIL = 1000;
const FOLLOW_MS = 1500;

const TaskLogDialog = ({ node, upid, onClose, addAlert }: { node: string; upid: string; onClose: () => void; addAlert?: AddAlert }) => {
  const ref = useRef<HTMLDialogElement>(null);
  const logRef = useRef<HTMLPreElement>(null);
  const atBottom = useRef(true);
  const id = useId();
  const qc = useQueryClient();
  const { isAdmin } = useAccess();
  const [confirmDialog, confirm] = useConfirm();
  const closeRef = useRef(onClose);
  closeRef.current = onClose;

  const [lines, setLines] = useState<LogLine[]>([]);
  const [first, setFirst] = useState(0); // 0-based index of the first line held
  const [logError, setLogError] = useState<string | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [stopping, setStopping] = useState(false);
  const [earlierBusy, setEarlierBusy] = useState(false);
  const lastN = useRef(0);

  const status = usePveQuery<TaskStatusInfo>(['task-status', node, upid], taskPath(node, upid), { staleTime: 0 });
  const running = status.data?.running ?? false;

  // Poll the status while it runs (usePveQuery takes a number, so the interval follows `running`).
  useEffect(() => {
    if (!running) return;
    const t = setInterval(() => { void status.refetch(); }, FOLLOW_MS);
    return () => clearInterval(t);
  }, [running, status.refetch]);

  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    const onCancel = (e: Event) => { e.preventDefault(); closeRef.current(); };
    d.addEventListener('cancel', onCancel);
    if (!d.open) d.showModal();
    return () => d.removeEventListener('cancel', onCancel);
  }, []);

  const append = useCallback((more: LogLine[]) => {
    const fresh = more.filter((l) => l.n > lastN.current);
    if (!fresh.length) return;
    lastN.current = fresh[fresh.length - 1].n;
    setLines((cur) => [...cur, ...fresh]);
  }, []);

  // First read: the newest lines.
  useEffect(() => {
    let alive = true;
    fetchLog(node, upid, null, TAIL)
      .then((c) => {
        if (!alive) return;
        setFirst(c.start);
        lastN.current = c.start; // lines are numbered from 1, so the next unseen n is > start
        append(c.lines);
        setLoaded(true);
      })
      .catch((e) => { if (alive) { setLogError(errorText(e)); setLoaded(true); } });
    return () => { alive = false; };
  }, [node, upid, append]);

  // Follow while running, then one last read once it stopped.
  const following = useRef(false);
  useEffect(() => {
    if (!loaded || logError) return;
    let alive = true;
    const pull = async () => {
      if (following.current) return;
      following.current = true;
      try {
        const c = await fetchLog(node, upid, lastN.current, 500);
        if (alive) append(c.lines);
      } catch { /* keep the lines we have; the status line still updates */ } finally {
        following.current = false;
      }
    };
    if (!running) { void pull(); return () => { alive = false; }; }
    const t = setInterval(() => { void pull(); }, FOLLOW_MS);
    return () => { alive = false; clearInterval(t); };
  }, [running, loaded, logError, node, upid, append]);

  // Stay pinned to the bottom only while the reader is there.
  useLayoutEffect(() => {
    const el = logRef.current;
    if (el && atBottom.current) el.scrollTop = el.scrollHeight;
  }, [lines]);
  const onScroll = () => {
    const el = logRef.current;
    if (el) atBottom.current = el.scrollHeight - el.scrollTop - el.clientHeight < 24;
  };

  const loadEarlier = async () => {
    if (first <= 0 || earlierBusy) return;
    setEarlierBusy(true);
    const from = Math.max(0, first - TAIL);
    try {
      const c = await fetchLog(node, upid, from, first - from);
      const el = logRef.current;
      const before = el ? el.scrollHeight - el.scrollTop : 0;
      setLines((cur) => [...c.lines.filter((l) => l.n <= first), ...cur]);
      setFirst(from);
      requestAnimationFrame(() => { if (el) el.scrollTop = el.scrollHeight - before; });
    } catch (e) {
      addAlert?.(`Couldn't load earlier lines: ${errorText(e)}`, 'error');
    } finally {
      setEarlierBusy(false);
    }
  };

  const stop = async () => {
    const ok = await confirm({
      title: 'Stop this task?',
      message: <>Proxmox ends <strong>{status.data?.description ?? 'the task'}</strong> now. Work it already did stays done; what it was in the middle of may be left half-finished.</>,
      confirmLabel: 'Stop task',
    });
    if (!ok) return;
    setStopping(true);
    try {
      await stopTask(status.data?.node ?? node, upid);
      addAlert?.('Stop requested', 'info');
      await status.refetch();
      await qc.invalidateQueries({ queryKey: ['pve-admin', 'tasks'] });
    } catch (e) {
      addAlert?.(`Couldn't stop the task: ${errorText(e)}`, 'error');
    } finally {
      setStopping(false);
    }
  };

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(lines.map((l) => l.t).join('\n'));
      addAlert?.('Log copied', 'success');
    } catch {
      addAlert?.("Couldn't copy (the browser refused the clipboard)", 'error');
    }
  };

  const s = status.data;
  const ended = s && !s.running;
  const now = Math.floor(Date.now() / 1000);
  return (
    <dialog ref={ref} aria-labelledby={`${id}-t`} className="lp-pa-dialog lp-pa-dialog-wide lp-ptask-dialog"
            onClick={(e) => e.stopPropagation()}>
      <h1 id={`${id}-t`} className="lp-pa-dialog-title">{s?.description ? `Task: ${s.description}` : 'Task'}</h1>
      <div className="lp-pa-dialog-body">
        {status.isLoading ? <Loading what="Loading the task…" /> : status.isError ? (
          <Note tone="error">Couldn't read the task status: {errorText(status.error)}</Note>
        ) : s ? (
          <KeyValues items={[
            ['Status', <span role="status" key="s"><TaskStatePill state={s.state} status={s.exitstatus} /></span>],
            ['Node', s.node],
            ['User', s.user],
            ['Started', fmtTime(s.starttime)],
            [ended ? 'Type' : 'Running for', ended ? <code key="t">{s.type}</code> : fmtDuration(s.starttime ? now - s.starttime : null)],
            ['Task ID', <code key="u" className="lp-ptask-upid">{upid}</code>],
          ]} />
        ) : null}

        <div className="lp-ptask-loghead">
          <h2 id={`${id}-log`} className="text-sm font-semibold text-gray-900">Output</h2>
          <span className="text-xs text-gray-500">
            {lines.length ? `${first ? `lines ${first + 1}–` : ''}${lines[lines.length - 1].n}` : ''}
            {running ? ' · following' : ''}
          </span>
          <span className="flex gap-2 ms-auto">
            {first > 0 && <Btn size="sm" onClick={loadEarlier} busy={earlierBusy}>Show earlier lines</Btn>}
            <Btn size="sm" icon={ArrowDownToLine} onClick={() => { const el = logRef.current; if (el) { el.scrollTop = el.scrollHeight; atBottom.current = true; } }}>Newest</Btn>
            <Btn size="sm" icon={Copy} onClick={copy} disabled={!lines.length}>Copy</Btn>
          </span>
        </div>
        {logError ? <Note tone="error">Couldn't read the log: {logError}</Note> : !loaded ? <Loading what="Loading the log…" /> : (
          <pre ref={logRef} className="lp-pa-log lp-ptask-log" tabIndex={0} aria-labelledby={`${id}-log`} onScroll={onScroll}>
            {lines.length ? lines.map((l) => l.t).join('\n') : '(no output)'}
          </pre>
        )}
      </div>
      <div className="lp-pa-dialog-foot">
        {isAdmin && running && (
          <Btn tone="danger" icon={Square} onClick={stop} busy={stopping}>Stop task</Btn>
        )}
        <Btn tone="primary" onClick={onClose}>Close</Btn>
      </div>
      {confirmDialog}
    </dialog>
  );
};

export default TaskLogDialog;
export { TaskLogDialog };
