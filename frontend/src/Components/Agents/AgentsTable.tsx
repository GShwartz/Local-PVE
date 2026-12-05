import { Fragment, useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import {
  ArrowDown, ArrowUp, ChevronDown, ChevronUp, MonitorSmartphone, MoreVertical, Pencil, Power, RotateCw, Trash2,
} from 'lucide-react';
import { openDesktop } from '../Desktop/openDesktop';
import PopupMenu, { type PopupMenuItem } from '../TableComponents/ActionButtons/PopupMenu';
import { agentsKey, fetchAgents, type Agent } from './agentsApi';
import {
  agentLabel, formatDateTime, formatDuration, formatRelative, hasCap, osLabel, secondsSince,
} from './agentUtils';
import AgentExpandedRow from './AgentExpandedRow';
import { useAgentAdmin } from './useAgentAdmin';
import { useAccess } from '../../access';

type SortKey = 'status' | 'name' | 'os' | 'vm' | 'version' | 'seen';

const collator = new Intl.Collator(undefined, { numeric: true, sensitivity: 'base' });

/** Hypervisors whose guests can be Proxmox VMs (the backend's `virt` hint). */
const PROXMOX_VIRT = new Set(['Proxmox', 'QEMU/KVM']);

/** The VM column: the linked Proxmox VM; else the other hypervisor the agent's NIC comes from
 *  (e.g. a VMware Workstation guest), so "—" is left for machines that are no VM at all. */
function VmCell({ agent: a }: { agent: Agent }) {
  if (a.vm) {
    const how = a.vm.match === 'ip' ? '\nLinked by IP address (no network card MAC matched)' : '';
    return (
      <span className="lp-ag-clip" title={`VM ${a.vm.vmid} ${a.vm.name} on ${a.vm.node}${how}`}>
        <span className="font-semibold text-blue-700">{a.vm.vmid}</span> {a.vm.name}
      </span>
    );
  }
  if (a.virt && !PROXMOX_VIRT.has(a.virt)) {
    return (
      <span className="lp-ag-clip text-gray-500 italic"
        title={`Not a Proxmox VM: its network card is a ${a.virt} one (${(a.macs ?? []).join(', ')}). Only Proxmox VMs are linked here.`}>
        {a.virt}
      </span>
    );
  }
  const why = a.virt
    ? 'Its network card looks like a Proxmox VM\'s, but none of the VMs you can see has it (deleted VM, another cluster, or no access)'
    : 'No Proxmox VM\'s network card or address matches this machine';
  return <span className="text-gray-400" title={why}>—</span>;
}

const sortValue = (a: Agent, key: SortKey): string | number => {
  switch (key) {
    case 'status': return (a.online ? 0 : 2) + (a.enabled ? 0 : 1);
    case 'name': return agentLabel(a);
    case 'os': return osLabel(a);
    case 'vm': return a.vm ? a.vm.vmid : Number.MAX_SAFE_INTEGER;
    case 'version': return a.agent_version || '';
    // Online agents first (most recent connection first), then offline by last seen.
    case 'seen': return a.online ? -(Date.parse(a.connected_since ?? '') || 0) - 1e15 : -(Date.parse(a.last_seen ?? '') || 0);
  }
};

const COLS = 10;

/** Online / offline / disabled: a dot plus text, so it is not told by colour alone. */
export const AgentStatus = ({ agent }: { agent: Agent }) => {
  const state = !agent.enabled ? 'disabled' : agent.online ? 'online' : 'offline';
  const text = { online: 'Online', offline: 'Offline', disabled: 'Disabled' }[state];
  return (
    <span className="lp-ag-status" data-state={state}>
      <span className="lp-ag-dot" aria-hidden="true" />
      <span className="lp-ag-status-text">{text}</span>
    </span>
  );
};

/*
 * Agents on the dashboard (the "Agents" side of the view switch). Every role sees the list and
 * the details; actions are admin-only. .lp-agtable adapts to its own width (agents.css) so it
 * never scrolls sideways: columns fold into the name cell, then rows become stacked cards.
 */
const AgentsTable = ({
  addAlert, onOpenAgentsPage,
}: {
  addAlert: (msg: string, type: string) => void;
  /** Admins: open the Agents page (enrollment). */
  onOpenAgentsPage?: () => void;
}) => {
  const { isAdmin, can } = useAccess();
  const agents = useQuery({ queryKey: agentsKey, queryFn: fetchAgents, refetchInterval: 5000 });
  const admin = useAgentAdmin(addAlert);
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const [sort, setSort] = useState<{ key: SortKey; dir: 'ascending' | 'descending' }>({ key: 'name', dir: 'ascending' });
  const [search, setSearch] = useState('');
  const [sortStatus, setSortStatus] = useState('');

  const rows = useMemo(() => {
    const q = search.trim().toLowerCase();
    const list = (agents.data ?? []).filter((a) => !q
      || agentLabel(a).toLowerCase().includes(q)
      || a.hostname?.toLowerCase().includes(q)
      || osLabel(a).toLowerCase().includes(q)
      || a.current_user?.toLowerCase().includes(q)
      || a.ips?.some((ip) => ip.toLowerCase().includes(q))
      || (a.vm && (`${a.vm.vmid}`.includes(q) || a.vm.name?.toLowerCase().includes(q)))
      || (!a.vm && !!a.virt && a.virt.toLowerCase().includes(q)));
    const f = sort.dir === 'ascending' ? 1 : -1;
    return [...list].sort((a, b) => {
      const av = sortValue(a, sort.key);
      const bv = sortValue(b, sort.key);
      const c = typeof av === 'number' && typeof bv === 'number' ? av - bv : collator.compare(String(av), String(bv));
      return f * c || collator.compare(agentLabel(a), agentLabel(b));
    });
  }, [agents.data, search, sort]);

  const toggle = (id: string) => setExpanded((prev) => {
    const next = new Set(prev);
    if (next.has(id)) next.delete(id); else next.add(id);
    return next;
  });

  const headers: { key: SortKey | null; col: string; label: string }[] = [
    { key: 'status', col: 'status', label: 'Status' },
    { key: 'name', col: 'name', label: 'Name' },
    { key: 'os', col: 'os', label: 'OS' },
    { key: null, col: 'ip', label: 'IP addresses' },
    { key: 'vm', col: 'vm', label: 'VM' },
    { key: null, col: 'user', label: 'User' },
    { key: 'version', col: 'version', label: 'Version' },
    { key: 'seen', col: 'seen', label: 'Last seen / uptime' },
  ];

  const sortBy = (key: SortKey, label: string) => {
    const dir = sort.key === key && sort.dir === 'ascending' ? 'descending' : 'ascending';
    setSort({ key, dir });
    setSortStatus(`Sorted by ${label}, ${dir}.`);
  };

  if (agents.isLoading) {
    return (
      <div className="flex justify-center items-center py-20" role="status" aria-label="Loading agents">
        <div className="animate-spin rounded-full h-10 w-10 border-b-2 border-blue-500" />
      </div>
    );
  }

  // Remote desktop (Windows agents, the Remote desktop permission): needs the agent online with rdp.tunnel (2.6.0, not Home).
  const desktopItem = (a: Agent): PopupMenuItem[] => (a.os !== 'windows' || !can('agent.desktop') ? [] : [{
    key: 'desktop',
    label: 'Remote desktop…',
    icon: MonitorSmartphone,
    disabled: !a.online || !hasCap(a, 'rdp.tunnel'),
    hint: !a.online ? 'Agent offline' : !hasCap(a, 'rdp.tunnel') ? 'Needs agent 2.6.0 on Windows Pro or later' : undefined,
    onSelect: () => openDesktop({ kind: 'agent', agent_id: a.id, name: agentLabel(a) }),
  }]);

  // Each item follows its permission (src/access.ts); rename/disable/remove are admin-only.
  const menuItems = (a: Agent): PopupMenuItem[] => [
    ...desktopItem(a),
    ...(can('agent.power') ? [{
      key: 'reboot', label: 'Reboot…', icon: RotateCw, tone: 'danger' as const,
      disabled: !a.online || !hasCap(a, 'power.reboot') || admin.busy.has(`reboot-${a.id}`),
      hint: !a.online ? 'Agent is offline' : !hasCap(a, 'power.reboot') ? 'Not supported' : undefined,
      onSelect: () => admin.askReboot(a),
    }] : []),
    ...(isAdmin ? [
      { key: 'rename', label: 'Rename…', icon: Pencil, onSelect: () => admin.openRename(a) },
      { key: 'enable', label: a.enabled ? 'Disable…' : 'Enable', icon: Power, onSelect: () => admin.toggleEnabled(a) },
      { key: 'remove', label: 'Remove…', icon: Trash2, tone: 'danger' as const, onSelect: () => admin.openRemove(a) },
    ] : []),
  ];

  const total = agents.data?.length ?? 0;
  const online = agents.data?.filter((a) => a.online).length ?? 0;

  return (
    <>
      <div className="mb-3 flex flex-wrap items-center gap-3">
        <input
          type="search"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          placeholder="Search by name, OS, IP, user or VM…"
          aria-label="Search agents by name, OS, IP, user or VM"
          className="w-full max-w-xs px-3 py-1.5 text-sm bg-white border border-gray-200 rounded-lg text-gray-800 placeholder-gray-400 focus:outline-none focus:ring-2 focus:ring-blue-500/20 focus:border-blue-400"
        />
        {total > 0 && <span className="text-xs text-gray-500">{online} of {total} online</span>}
      </div>

      {agents.error && (
        <div className="mb-4 p-4 rounded-xl border border-red-200 bg-red-50 text-red-700 text-sm">
          Error fetching agents: {(agents.error as any)?.response?.data?.detail || (agents.error as Error).message}
        </div>
      )}

      {total === 0 && !agents.error ? (
        <div className="flex flex-col items-center justify-center gap-3 py-20 text-gray-500 text-sm text-center">
          <p>No agents yet. An agent is a small service on a machine (Windows, Linux or macOS) that lets you manage it from here.</p>
          {isAdmin && onOpenAgentsPage && (
            <button type="button" onClick={onOpenAgentsPage}
              className="px-3 py-1.5 rounded-lg bg-blue-600 hover:bg-blue-700 text-white text-xs font-semibold">
              Install an agent
            </button>
          )}
        </div>
      ) : total > 0 && (
        <div className="lp-agtable mb-6 bg-white rounded-xl border border-gray-200 shadow-sm">
          <table className="w-full text-sm text-gray-700 border-collapse">
            <caption className="sr-only">Agents</caption>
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
              {rows.map((a) => {
                const open = expanded.has(a.id);
                const ips = a.ips ?? [];
                const up = a.online ? secondsSince(a.boot_time) : null;
                const name = agentLabel(a);
                return (
                  <Fragment key={a.id}>
                    <tr className={`lp-agrow border-b border-gray-100 hover:bg-blue-50/40 ${open ? 'bg-blue-50/30' : ''}`} data-state={a.online ? 'online' : 'offline'}>
                      <td data-col="toggle">
                        <button type="button" onClick={() => toggle(a.id)} aria-expanded={open}
                          aria-label={`${open ? 'Hide' : 'Show'} details of ${name}`} title={open ? 'Hide details' : 'Show details'}
                          className="p-1.5 rounded-md text-gray-500 hover:bg-gray-200 hover:text-gray-900">
                          {open ? <ChevronUp size={18} aria-hidden="true" /> : <ChevronDown size={18} aria-hidden="true" />}
                        </button>
                      </td>
                      <td data-col="status"><AgentStatus agent={a} /></td>
                      <td data-col="name">
                        <span className="lp-ag-name" title={name}>{name}</span>
                        {a.hostname && a.hostname !== name && <span className="lp-ag-sub" title={a.hostname}>{a.hostname}</span>}
                        <span className="lp-ag-meta">
                          {[osLabel(a), a.current_user, a.agent_version && `v${a.agent_version}`].filter(Boolean).join(' · ')}
                        </span>
                      </td>
                      <td data-col="os" data-label="OS">
                        <span className="lp-ag-clip" title={`${osLabel(a)} ${a.os_version ?? ''}`.trim()}>{osLabel(a)}</span>
                      </td>
                      <td data-col="ip" data-label="IP">
                        {ips.length === 0 ? <span className="text-gray-400">—</span> : (
                          <span className="lp-ag-ips font-mono text-xs" title={ips.join('\n')}>
                            {ips.map((ip, i) => <span key={ip} className={`lp-ag-ip ${i > 0 ? 'lp-ag-ip-extra' : ''}`}>{ip}</span>)}
                            {ips.length > 1 && <span className="lp-ag-ip-more text-gray-500">+{ips.length - 1}</span>}
                          </span>
                        )}
                      </td>
                      <td data-col="vm" data-label="VM"><VmCell agent={a} /></td>
                      <td data-col="user" data-label="User">
                        {a.current_user ? <span className="lp-ag-clip" title={a.current_user}>{a.current_user}</span> : <span className="text-gray-400">—</span>}
                      </td>
                      <td data-col="version" data-label="Version"><span className="font-mono text-xs">{a.agent_version || '—'}</span></td>
                      <td data-col="seen" data-label={a.online ? 'Uptime' : 'Seen'}>
                        {a.online
                          ? <span title={`Connected since ${formatDateTime(a.connected_since)}; booted ${formatDateTime(a.boot_time)}`}>up {formatDuration(up)}</span>
                          : <span className="text-gray-500" title={formatDateTime(a.last_seen)}>{formatRelative(a.last_seen)}</span>}
                      </td>
                      <td data-col="actions">
                        {menuItems(a).length > 0 && (
                          <PopupMenu
                            items={menuItems(a)}
                            triggerLabel={`More actions for ${name}`}
                            triggerTitle="More actions"
                            triggerClassName="p-1.5 rounded-md text-gray-500 hover:bg-gray-200 hover:text-gray-900 aria-expanded:bg-gray-200"
                            wrapperClassName="relative inline-flex"
                          >
                            <MoreVertical size={16} aria-hidden="true" />
                          </PopupMenu>
                        )}
                      </td>
                    </tr>
                    {open && (
                      <AgentExpandedRow agent={a} addAlert={addAlert} admin={admin} colSpan={COLS} />
                    )}
                  </Fragment>
                );
              })}
              {rows.length === 0 && (
                <tr><td colSpan={COLS} className="py-10 text-center text-sm text-gray-500">No agent matches “{search}”.</td></tr>
              )}
            </tbody>
          </table>
          <p role="status" className="sr-only">{sortStatus}</p>
        </div>
      )}

      {admin.dialogs}
    </>
  );
};

export default AgentsTable;
