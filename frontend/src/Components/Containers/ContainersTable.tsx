import { Fragment, useMemo, useState } from 'react';
import {
  ArrowDown, ArrowUp, Box, ChevronDown, ChevronUp, Loader2, MoreVertical, Play, Power, RotateCw, Square,
  SquareTerminal, Trash2,
} from 'lucide-react';
import PopupMenu, { type PopupMenuItem } from '../TableComponents/ActionButtons/PopupMenu';
import RowToolbar from '../common/RowToolbar';
import { useAccess } from '../../access';
import {
  formatBytes, formatUptime, openContainerConsole, useContainers, type Container, type PowerAction,
} from './containersApi';
import { BUSY_LABEL, useContainerActions, type CtBusy } from './useContainerActions';
import ContainerExpandedRow from './ContainerExpandedRow';
import '../../CSS/containers.css';

type SortKey = 'status' | 'name' | 'os' | 'cpu' | 'mem' | 'uptime';

const collator = new Intl.Collator(undefined, { numeric: true, sensitivity: 'base' });

const sortValue = (c: Container, key: SortKey): string | number => {
  switch (key) {
    case 'status': return c.status === 'running' ? 0 : c.template ? 2 : 1;
    case 'name': return c.name;
    case 'os': return c.os;
    case 'cpu': return c.cpu;
    case 'mem': return c.mem;
    case 'uptime': return c.uptime;
  }
};

const COLS = 10;
const pct = (v: number) => `${Math.round(v * 100)}%`;

/** Running / stopped / template / busy: a dot (or spinner) plus text, never colour alone. */
const CtStatus = ({ ct, busy }: { ct: Container; busy?: CtBusy }) => {
  if (busy) {
    return (
      <span className="lp-ct-status" data-state="busy">
        <Loader2 size={13} className="animate-spin" aria-hidden="true" />
        <span>{BUSY_LABEL[busy]}</span>
      </span>
    );
  }
  const state = ct.template ? 'template' : ct.status === 'running' ? 'running' : ct.status === 'stopped' ? 'stopped' : 'unknown';
  const text = { running: 'Running', stopped: 'Stopped', template: 'Template', unknown: ct.status || 'Unknown' }[state];
  return (
    <span className="lp-ct-status" data-state={state} title={ct.lock ? `Locked: ${ct.lock}` : undefined}>
      <span className="lp-ct-dot" aria-hidden="true" />
      <span>{text}{ct.lock ? ` · ${ct.lock}` : ''}</span>
    </span>
  );
};

/** "120 MiB of 1 GiB" with a thin bar (decorative; the text carries the value). */
const Usage = ({ used, total, running }: { used: number; total: number; running: boolean }) => {
  if (!total) return <span className="text-gray-400">—</span>;
  const ratio = running ? Math.min(1, used / total) : 0;
  return (
    <span className="lp-ct-usage">
      <span className="lp-ct-usage-text">{running ? `${formatBytes(used)} of ${formatBytes(total)}` : formatBytes(total)}</span>
      <span className="lp-ct-bar" aria-hidden="true" data-level={ratio > 0.9 ? 'high' : ratio > 0.7 ? 'mid' : 'low'}>
        <span style={{ inlineSize: `${ratio * 100}%` }} />
      </span>
    </span>
  );
};

/*
 * LXC containers on the dashboard (the "LXC Containers" side of the view switch). Every role sees the list and the
 * details; each action follows its permission (src/access.ts → ct.power, ct.console, ct.delete; the backend
 * enforces the same in permissions_pure). .lp-cttable adapts to its own width (containers.css): columns fold into
 * the name cell, then rows become stacked cards.
 */
const ContainersTable = ({ node, addAlert }: { node: string; addAlert: (msg: string, type: string) => void }) => {
  const { can } = useAccess();
  const list = useContainers(node);
  const actions = useContainerActions(node, addAlert);
  const [expanded, setExpanded] = useState<Set<number>>(new Set());
  const [sort, setSort] = useState<{ key: SortKey; dir: 'ascending' | 'descending' }>({ key: 'name', dir: 'ascending' });
  const [search, setSearch] = useState('');
  const [sortStatus, setSortStatus] = useState('');
  const mayPower = can('ct.power');
  const mayConsole = can('ct.console');
  const mayDelete = can('ct.delete');

  const rows = useMemo(() => {
    const q = search.trim().toLowerCase();
    const items = (list.data ?? []).filter((c) => !q
      || c.name.toLowerCase().includes(q)
      || String(c.vmid).includes(q)
      || c.os.toLowerCase().includes(q)
      || c.tags.some((t) => t.toLowerCase().includes(q))
      || [...c.ips, ...c.ips6].some((ip) => ip.toLowerCase().includes(q)));
    const f = sort.dir === 'ascending' ? 1 : -1;
    return [...items].sort((a, b) => {
      const av = sortValue(a, sort.key);
      const bv = sortValue(b, sort.key);
      const c = typeof av === 'number' && typeof bv === 'number' ? av - bv : collator.compare(String(av), String(bv));
      return f * c || a.vmid - b.vmid;
    });
  }, [list.data, search, sort]);

  const toggle = (vmid: number) => setExpanded((prev) => {
    const next = new Set(prev);
    if (next.has(vmid)) next.delete(vmid); else next.add(vmid);
    return next;
  });

  const headers: { key: SortKey | null; col: string; label: string }[] = [
    { key: 'status', col: 'status', label: 'Status' },
    { key: 'name', col: 'name', label: 'Name' },
    { key: 'os', col: 'os', label: 'OS' },
    { key: null, col: 'ip', label: 'IP addresses' },
    { key: 'cpu', col: 'cpu', label: 'CPU' },
    { key: 'mem', col: 'mem', label: 'Memory' },
    { key: null, col: 'disk', label: 'Disk' },
    { key: 'uptime', col: 'uptime', label: 'Uptime' },
  ];

  const sortBy = (key: SortKey, label: string) => {
    const dir = sort.key === key && sort.dir === 'ascending' ? 'descending' : 'ascending';
    setSort({ key, dir });
    setSortStatus(`Sorted by ${label}, ${dir}.`);
  };

  if (list.isLoading) {
    return (
      <div className="flex justify-center items-center py-20" role="status" aria-label="Loading containers">
        <div className="animate-spin rounded-full h-10 w-10 border-b-2 border-blue-500" />
      </div>
    );
  }

  const total = list.data?.length ?? 0;
  const running = list.data?.filter((c) => c.status === 'running').length ?? 0;

  const toolButton = (ct: Container, action: PowerAction, label: string, Icon: typeof Play, enabled: boolean, why: string,
    tone?: 'danger' | 'go') => {
    const off = !enabled || actions.busy.has(ct.vmid);
    return (
      <button
        type="button"
        className="lp-ct-tool"
        data-tone={tone}
        aria-label={`${label} ${ct.name}`}
        title={off ? (actions.busy.has(ct.vmid) ? 'Busy…' : why) : label}
        aria-disabled={off || undefined}
        onClick={() => { if (!off) actions.request(ct, action); }}
      >
        <Icon size={15} aria-hidden="true" />
      </button>
    );
  };

  const menuItems = (ct: Container): PopupMenuItem[] => (mayDelete ? [{
    key: 'remove', label: 'Remove…', icon: Trash2, tone: 'danger' as const,
    disabled: ct.status !== 'stopped' || actions.busy.has(ct.vmid),
    hint: ct.status !== 'stopped' ? 'Stop it first' : undefined,
    onSelect: () => actions.askRemove(ct),
  }] : []);

  return (
    <>
      <div className="mb-3 flex flex-wrap items-center gap-3">
        <input
          type="search"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          placeholder="Search by name, ID, OS, IP or tag…"
          aria-label="Search containers by name, ID, OS, IP or tag"
          className="w-full max-w-xs px-3 py-1.5 text-sm bg-white border border-gray-200 rounded-lg text-gray-800 placeholder-gray-400 focus:outline-none focus:ring-2 focus:ring-blue-500/20 focus:border-blue-400"
        />
        {total > 0 && <span className="text-xs text-gray-500">{running} of {total} running</span>}
      </div>

      {list.error && (
        <div className="mb-4 p-4 rounded-xl border border-red-200 bg-red-50 text-red-700 text-sm" role="alert">
          Error fetching containers: {(list.error as any)?.response?.data?.detail || (list.error as Error).message}
        </div>
      )}

      {total === 0 && !list.error ? (
        <div className="flex flex-col items-center justify-center gap-2 py-20 text-gray-500 text-sm text-center">
          <Box size={28} className="text-gray-300" aria-hidden="true" />
          <p>No containers on {node} yet.{can('ct.create') ? ' Create one from the sidebar: VM Management → Create LXC Container.' : ''}</p>
        </div>
      ) : total > 0 && (
        <div className="lp-cttable mb-6 bg-white rounded-xl border border-gray-200 shadow-sm">
          <table className="w-full text-sm text-gray-700 border-collapse">
            <caption className="sr-only">LXC containers on {node}</caption>
            <thead className="bg-gray-50 border-b border-gray-200">
              <tr>
                <th data-col="toggle" scope="col"><span className="sr-only">Details</span></th>
                {headers.map((h) => (
                  <th key={h.col} data-col={h.col} scope="col" {...(h.key && sort.key === h.key ? { 'aria-sort': sort.dir } : {})}>
                    {h.key ? (
                      <button type="button" onClick={() => sortBy(h.key!, h.label)} {...({ 'aria-description': 'Sortable' } as Record<string, string>)}>
                        {h.label}
                        <span className="lp-ag-sorticon" aria-hidden="true">
                          {sort.key === h.key && (sort.dir === 'ascending' ? <ArrowUp size={12} /> : <ArrowDown size={12} />)}
                        </span>
                      </button>
                    ) : h.label}
                  </th>
                ))}
                <th data-col="actions" scope="col"><span className="sr-only">Actions</span></th>
              </tr>
            </thead>
            <tbody>
              {rows.map((ct) => {
                const open = expanded.has(ct.vmid);
                const isRunning = ct.status === 'running';
                const busy = actions.busy.get(ct.vmid);
                const ips = [...ct.ips, ...ct.ips6];
                const items = menuItems(ct);
                const showPower = mayPower && !ct.template;
                return (
                  <Fragment key={ct.vmid}>
                    <tr className={`lp-ctrow border-b border-gray-100 hover:bg-blue-50/40 ${open ? 'bg-blue-50/30' : ''}`}
                      data-state={ct.status} data-vmid={ct.vmid}>
                      <td data-col="toggle">
                        <button type="button" onClick={() => toggle(ct.vmid)} aria-expanded={open}
                          aria-label={`${open ? 'Hide' : 'Show'} details of ${ct.name}`} title={open ? 'Hide details' : 'Show details'}
                          className="p-1.5 rounded-md text-gray-500 hover:bg-gray-200 hover:text-gray-900">
                          {open ? <ChevronUp size={18} aria-hidden="true" /> : <ChevronDown size={18} aria-hidden="true" />}
                        </button>
                      </td>
                      <td data-col="status"><CtStatus ct={ct} busy={busy} /></td>
                      <th data-col="name" scope="row">
                        <span className="lp-ct-name" title={ct.name}>{ct.name}</span>
                        <span className="lp-ct-sub">CT {ct.vmid}{ct.tags.length ? ` · ${ct.tags.join(', ')}` : ''}</span>
                        <span className="lp-ct-meta">{[ct.os, ct.unprivileged ? 'unprivileged' : 'privileged'].join(' · ')}</span>
                      </th>
                      <td data-col="os" data-label="OS">
                        <span className="lp-ag-clip" title={ct.unprivileged ? `${ct.os}, unprivileged` : `${ct.os}, privileged`}>{ct.os}</span>
                      </td>
                      <td data-col="ip" data-label="IP">
                        {ips.length === 0 ? <span className="text-gray-400">—</span> : (
                          <span className="lp-ag-ips font-mono text-xs" title={ips.join('\n')}>
                            {ips.map((ip, i) => <span key={ip} className={`lp-ag-ip ${i > 0 ? 'lp-ag-ip-extra' : ''}`}>{ip}</span>)}
                            {ips.length > 1 && <span className="lp-ag-ip-more text-gray-500">+{ips.length - 1}</span>}
                          </span>
                        )}
                      </td>
                      <td data-col="cpu" data-label="CPU">
                        {isRunning
                          ? <span title={`${pct(ct.cpu)} of ${ct.cpus || '?'} core${ct.cpus === 1 ? '' : 's'}`}>{pct(ct.cpu)} <span className="text-gray-500 text-xs">/ {ct.cpus || '?'}</span></span>
                          : <span className="text-gray-500">{ct.cpus || '—'} {ct.cpus ? (ct.cpus === 1 ? 'core' : 'cores') : ''}</span>}
                      </td>
                      <td data-col="mem" data-label="Memory"><Usage used={ct.mem} total={ct.maxmem} running={isRunning} /></td>
                      <td data-col="disk" data-label="Disk"><Usage used={ct.disk} total={ct.maxdisk} running={isRunning && ct.disk > 0} /></td>
                      <td data-col="uptime" data-label="Uptime">{isRunning ? formatUptime(ct.uptime) : <span className="text-gray-400">—</span>}</td>
                      <td data-col="actions">
                        {(showPower || mayConsole || items.length > 0) && (
                          <RowToolbar label={`Actions for ${ct.name}`} className="lp-ct-tools">
                            {showPower && (isRunning
                              ? toolButton(ct, 'shutdown', 'Shut down', Power, true, '')
                              : toolButton(ct, 'start', 'Start', Play, ct.status === 'stopped' && !ct.lock, ct.lock ? `Locked (${ct.lock})` : 'Not stopped', 'go'))}
                            {showPower && toolButton(ct, 'reboot', 'Reboot', RotateCw, isRunning, 'Not running')}
                            {showPower && toolButton(ct, 'stop', 'Stop', Square, isRunning, 'Not running', 'danger')}
                            {mayConsole && !ct.template && (
                              <button type="button" className="lp-ct-tool" aria-label={`Console of ${ct.name}`} title="Console (new tab)"
                                onClick={() => openContainerConsole(node, ct.vmid, ct.name)}>
                                <SquareTerminal size={15} aria-hidden="true" />
                              </button>
                            )}
                            {items.length > 0 && (
                              <PopupMenu
                                items={items}
                                triggerLabel={`More actions for ${ct.name}`}
                                triggerTitle="More actions"
                                triggerClassName="lp-ct-tool aria-expanded:bg-gray-200"
                                wrapperClassName="relative inline-flex"
                              >
                                <MoreVertical size={15} aria-hidden="true" />
                              </PopupMenu>
                            )}
                          </RowToolbar>
                        )}
                      </td>
                    </tr>
                    {open && <ContainerExpandedRow ct={ct} node={node} addAlert={addAlert} colSpan={COLS} />}
                  </Fragment>
                );
              })}
              {rows.length === 0 && (
                <tr><td colSpan={COLS} className="py-10 text-center text-sm text-gray-500">No container matches “{search}”.</td></tr>
              )}
            </tbody>
          </table>
          <p role="status" className="sr-only">{sortStatus}</p>
        </div>
      )}

      {actions.dialogs}
    </>
  );
};

export default ContainersTable;
