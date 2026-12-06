import { Loader2 } from 'lucide-react';
import { Pill } from '../../ui';
import type { TaskState } from './tasksApi';

/** A task's state as a pill (word + colour, never colour alone); the error text sits under it when there is one. */
const TaskStatePill = ({ state, status, withText = true }: { state: TaskState; status?: string | null; withText?: boolean }) => {
  if (state === 'running') {
    return <Pill tone="blue"><Loader2 size={11} className="animate-spin" aria-hidden="true" />Running</Pill>;
  }
  if (state === 'ok') return <Pill tone="green">OK</Pill>;
  const label = state === 'warning' ? 'Warnings' : state === 'unknown' ? 'Unknown' : 'Error';
  const tone = state === 'warning' ? 'amber' : state === 'unknown' ? 'gray' : 'red';
  const text = status && status !== 'OK' && status.toLowerCase() !== 'unknown' ? status : '';
  return (
    <span className="lp-ptask-state">
      <Pill tone={tone} title={text || undefined}>{label}</Pill>
      {withText && text && <span className="lp-ptask-state-text">{text}</span>}
    </span>
  );
};

export default TaskStatePill;
