import { useEffect, useId, useState } from 'react';
import { ChevronLeft, ChevronRight, History, RotateCcw } from 'lucide-react';
import TabList, { tabDomId } from '../../common/Tabs';
import { setAdminTab, type AdminView } from '../adminNav';
import { usePveAction, usePveQuery, type AddAlert } from '../pveAdminApi';
import { AdminPage, Btn, Field, LoadError, Loading, RefreshButton, Section, inputCls, useConfirm } from '../ui';
import TaskLogDialog from './tasks/TaskLogDialog';
import TaskTable from './tasks/TaskTable';
import { COMMON_TYPES, DEFAULT_FILTERS, filterParams, stopTask, type TaskFilters, type TaskPage, type TaskRow } from './tasks/tasksApi';
import '../../../CSS/pve-tasks.css';

/*
 * PVE Management → Task History (2026-12-06). Two tabs: this node's task list (filters, pages, auto-refresh every
 * 5 s while a task runs) and the cluster's recent tasks (every node, Proxmox's short list). A row opens the task's
 * log (TaskLogDialog); admins can stop a running task.
 */
type Tab = 'node' | 'cluster';
const TAB_KEY = 'lpve-tasks-tab';
const REFRESH_MS = 5000;

const TasksView = ({ view, addAlert }: { view: AdminView; addAlert: AddAlert }) => {
  const node = view.node!;
  const uid = useId();
  const [tab, setTab] = useState<Tab>(() => {
    const t = view.tab ?? localStorage.getItem(TAB_KEY);
    return t === 'cluster' ? 'cluster' : 'node';
  });
  const pick = (t: string) => {
    setTab(t as Tab);
    setAdminTab(t);
    try { localStorage.setItem(TAB_KEY, t); } catch { /* ignore */ }
  };

  // Filters: typed values apply 400 ms after the last key; selects apply at once. A change goes back to page 1.
  const [draft, setDraft] = useState<TaskFilters>(DEFAULT_FILTERS);
  const [filters, setFilters] = useState<TaskFilters>(DEFAULT_FILTERS);
  const [start, setStart] = useState(0);
  useEffect(() => {
    if (JSON.stringify(draft) === JSON.stringify(filters)) return;
    const t = setTimeout(() => { setFilters(draft); setStart(0); }, 400);
    return () => clearTimeout(t);
  }, [draft, filters]);
  const setNow = (patch: Partial<TaskFilters>) => {
    const next = { ...draft, ...patch };
    setDraft(next);
    setFilters(next);
    setStart(0);
  };
  const filtered = JSON.stringify(filters) !== JSON.stringify(DEFAULT_FILTERS);

  const params = filterParams(filters, start);
  const [running, setRunning] = useState(0);
  const list = usePveQuery<TaskPage>(['tasks', node, params], tab === 'node' ? `/pve/nodes/${encodeURIComponent(node)}/tasks` : null,
    { params, refetchInterval: running > 0 ? REFRESH_MS : false, staleTime: 2_000 });
  const [clusterRunning, setClusterRunning] = useState(0);
  const cluster = usePveQuery<{ tasks: TaskRow[]; running: number }>(['tasks', 'cluster'], tab === 'cluster' ? '/pve/cluster/tasks' : null,
    { refetchInterval: clusterRunning > 0 ? REFRESH_MS : false, staleTime: 2_000 });
  useEffect(() => { setRunning(list.data?.running ?? 0); }, [list.data?.running]);
  useEffect(() => { setClusterRunning(cluster.data?.running ?? 0); }, [cluster.data?.running]);

  const [open, setOpen] = useState<TaskRow | null>(null);
  const [confirmDialog, confirm] = useConfirm();
  const { run, busy } = usePveAction(addAlert);
  const onStop = async (t: TaskRow) => {
    const ok = await confirm({
      title: 'Stop this task?',
      message: <>Proxmox ends <strong>{t.description}</strong> on {t.node} now. What it was in the middle of may be left half-finished.</>,
      confirmLabel: 'Stop task',
    });
    if (!ok) return;
    await run(`stop:${t.upid}`, () => stopTask(t.node, t.upid), { success: `Stop requested: ${t.description}`, failure: "Couldn't stop the task", invalidate: [['tasks']] });
  };

  const page = list.data;
  const shownFrom = page ? page.start + 1 : 0;
  const shownTo = page ? page.start + page.tasks.length : 0;
  const reload = () => { void (tab === 'node' ? list.refetch() : cluster.refetch()); };
  const typesId = `${uid}-types`;

  return (
    <AdminPage
      title="Task History"
      crumb={`Node ${node}`}
      icon={History}
      subtitle="What Proxmox did on this node: starts, backups, updates… Open a task to read its log."
      readOnlyNote={false}
      actions={<RefreshButton onClick={reload} busy={tab === 'node' ? list.isFetching : cluster.isFetching} />}
    >
      <TabList
        tabs={[{ id: 'node', label: `Node ${node}` }, { id: 'cluster', label: 'Cluster (recent)' }]}
        selected={tab}
        onSelect={pick}
        label="Task lists"
        idPrefix={uid}
        className="border-b border-gray-200"
      />

      {tab === 'node' ? (
        <div role="tabpanel" aria-labelledby={tabDomId(uid, 'node')} className="space-y-4">
          <form role="search" aria-label="Filter tasks" className="lp-ptask-filters" onSubmit={(e) => { e.preventDefault(); setNow({}); }}>
            <Field label="Type" hint="e.g. qmstart, vzdump">
              <input className={inputCls} list={typesId} value={draft.type} autoComplete="off" spellCheck={false}
                     pattern="[A-Za-z0-9_\-]{1,40}" onChange={(e) => setDraft({ ...draft, type: e.target.value })} />
              <datalist id={typesId}>
                {COMMON_TYPES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
              </datalist>
            </Field>
            <Field label="User" hint="e.g. root@pam">
              <input className={inputCls} value={draft.user} autoComplete="off" spellCheck={false}
                     onChange={(e) => setDraft({ ...draft, user: e.target.value })} />
            </Field>
            <Field label="VM / CT ID">
              <input className={inputCls} type="number" inputMode="numeric" min={100} max={999999999} value={draft.vmid}
                     onChange={(e) => setDraft({ ...draft, vmid: e.target.value })} />
            </Field>
            <Field label="Show">
              <select className={inputCls} value={draft.show} onChange={(e) => setNow({ show: e.target.value as TaskFilters['show'] })}>
                <option value="all">All tasks</option>
                <option value="errors">Errors only</option>
                <option value="running">Running only</option>
              </select>
            </Field>
            <Field label="Per page">
              <select className={inputCls} value={draft.limit} onChange={(e) => setNow({ limit: Number(e.target.value) })}>
                {[25, 50, 100, 200].map((n) => <option key={n} value={n}>{n}</option>)}
              </select>
            </Field>
            <div className="lp-ptask-filter-actions">
              <Btn icon={RotateCcw} onClick={() => setNow(DEFAULT_FILTERS)} disabled={!filtered && JSON.stringify(draft) === JSON.stringify(DEFAULT_FILTERS)}>
                Clear filters
              </Btn>
            </div>
          </form>

          <Section
            flush
            title={<>Tasks on {node}{running > 0 && <span className="lp-ptask-live"> · {running} running, refreshing every 5 s</span>}</>}
            description={page ? (page.tasks.length
              ? `${shownFrom}–${shownTo}${page.total != null ? ` of ${page.total}` : ''}${filtered ? ' (filtered)' : ''}`
              : filtered ? 'No task matches these filters.' : '') : undefined}
            actions={page && (page.start > 0 || page.has_more) ? (
              <nav aria-label="Task pages" className="flex gap-2">
                <Btn size="sm" icon={ChevronLeft} disabled={page.start <= 0} onClick={() => setStart(Math.max(0, page.start - filters.limit))}>Newer</Btn>
                <Btn size="sm" icon={ChevronRight} disabled={!page.has_more} onClick={() => setStart(page.start + filters.limit)}>Older</Btn>
              </nav>
            ) : undefined}
          >
            {list.isLoading ? <div className="lp-pa-section-body"><Loading what="Loading the tasks…" /></div>
              : list.isError ? <div className="lp-pa-section-body"><LoadError error={list.error} what="the task history" privilege="Sys.Audit" path={`/nodes/${node}`} /></div>
              : (
                <TaskTable
                  rows={page?.tasks ?? []}
                  caption={`Tasks on node ${node}`}
                  onOpen={setOpen}
                  onStop={onStop}
                  stopping={(u) => busy(`stop:${u}`)}
                  empty={filtered ? 'No task matches these filters.' : 'No tasks yet.'}
                />
              )}
          </Section>
        </div>
      ) : (
        <div role="tabpanel" aria-labelledby={tabDomId(uid, 'cluster')}>
          <Section
            flush
            title={<>Recent tasks in the cluster{clusterRunning > 0 && <span className="lp-ptask-live"> · {clusterRunning} running</span>}</>}
            description="Proxmox's short list of the newest tasks on every node."
          >
            {cluster.isLoading ? <div className="lp-pa-section-body"><Loading what="Loading the tasks…" /></div>
              : cluster.isError ? <div className="lp-pa-section-body"><LoadError error={cluster.error} what="the cluster's tasks" /></div>
              : (
                <TaskTable
                  rows={cluster.data?.tasks ?? []}
                  caption="Recent tasks in the cluster"
                  showNode
                  onOpen={setOpen}
                  onStop={onStop}
                  stopping={(u) => busy(`stop:${u}`)}
                  empty="No recent tasks."
                />
              )}
          </Section>
        </div>
      )}

      {open && <TaskLogDialog node={open.node || node} upid={open.upid} addAlert={addAlert} onClose={() => { setOpen(null); reload(); }} />}
      {confirmDialog}
    </AdminPage>
  );
};

export default TasksView;
