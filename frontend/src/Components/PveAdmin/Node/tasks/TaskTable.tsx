import { FileText, Square } from 'lucide-react';
import { useAccess } from '../../../../access';
import { Btn, DataTable, fmtDuration, fmtTime, type Column } from '../../ui';
import TaskStatePill from './TaskStatePill';
import type { TaskRow } from './tasksApi';

/**
 * The task list (start, end, duration, node, user, description, status). The description is the row header and
 * opens the task's log; admins get Stop on running rows.
 */
const TaskTable = ({
  rows, caption, onOpen, onStop, stopping, empty, showNode = false,
}: {
  rows: TaskRow[];
  caption: string;
  onOpen: (t: TaskRow) => void;
  onStop: (t: TaskRow) => void;
  stopping: (upid: string) => boolean;
  empty: string;
  /** The Node column (the cluster list; a node's own list doesn't need it). */
  showNode?: boolean;
}) => {
  const { isAdmin } = useAccess();
  const now = Math.floor(Date.now() / 1000);
  const columns: Column<TaskRow>[] = [
    { key: 'starttime', label: 'Start', render: (t) => fmtTime(t.starttime) },
    { key: 'endtime', label: 'End', render: (t) => (t.state === 'running' ? '—' : fmtTime(t.endtime)) },
    {
      key: 'duration', label: 'Duration', numeric: true,
      render: (t) => (t.state === 'running' && t.starttime ? <span title="So far">{fmtDuration(now - t.starttime)}</span> : fmtDuration(t.duration)),
    },
    ...(showNode ? [{ key: 'node', label: 'Node' }] : []),
    { key: 'user', label: 'User', render: (t) => <span className="lp-ptask-user">{t.user}</span> },
    {
      key: 'description', label: 'Task',
      render: (t) => (
        <button type="button" className="lp-ptask-open" onClick={() => onOpen(t)} title={`Show the log (${t.type})`}>
          {t.description}
          <span className="lp-ptask-type">{t.type}</span>
        </button>
      ),
    },
    { key: 'state', label: 'Status', render: (t) => <TaskStatePill state={t.state} status={t.status} /> },
  ];
  return (
    <DataTable
      caption={caption}
      columns={columns}
      rows={rows}
      rowKey={(t) => t.upid}
      rowHeader="description"
      empty={empty}
      actions={(t) => (
        <>
          <Btn size="sm" tone="ghost" icon={FileText} onClick={() => onOpen(t)} aria-label={`Log of ${t.description}`} title="Show the log"><span className="sr-only">Log</span></Btn>
          {isAdmin && t.state === 'running' && (
            <Btn size="sm" tone="ghost" icon={Square} busy={stopping(t.upid)} onClick={() => onStop(t)}
                 aria-label={`Stop ${t.description}`} title="Stop this task"><span className="sr-only">Stop</span></Btn>
          )}
        </>
      )}
    />
  );
};

export default TaskTable;
