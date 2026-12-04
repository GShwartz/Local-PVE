import { useId } from 'react';
import { FiArrowDown, FiArrowUp, FiEdit2, FiTrash2 } from 'react-icons/fi';
import { FirewallRule } from '../../../../types';
import { IconButton, Switch } from './FirewallControls';
import { ruleKeys } from './firewallUtils';

const ACTION_TONE: Record<string, string> = {
  ACCEPT: 'bg-emerald-100 text-emerald-800',
  DROP: 'bg-red-100 text-red-800',
  REJECT: 'bg-amber-100 text-amber-800',
};

const withPort = (addr?: string, port?: string) => {
  const a = addr || 'any';
  return port ? `${a} : ${port}` : a;
};

const service = (r: FirewallRule) => {
  if (r.type === 'group') return '—';
  if (r.macro) return r.macro;
  if (r.proto) return r['icmp-type'] ? `${r.proto} (${r['icmp-type']})` : r.proto;
  return 'any';
};

/*
 * The rules in Proxmox order (top first; the first match wins). Below 760 px of its own width
 * each row stacks into labelled lines (.lp-fw-rules in index.css), so the card never scrolls
 * sideways. Keys come from the rule's content, not its position (see ruleKeys).
 */
const FirewallRulesTable = ({
  rules, isAdmin, busy, editingPos, status, onToggle, onEdit, onMove, onDelete,
}: {
  rules: FirewallRule[];
  isAdmin: boolean;
  busy: Set<string>;
  editingPos: number | null;
  /** One-line message for screen readers after a move ("Rule moved to position 2 of 5"). */
  status: string;
  onToggle: (r: FirewallRule, on: boolean) => void;
  onEdit: (r: FirewallRule) => void;
  onMove: (r: FirewallRule, dir: -1 | 1) => void;
  onDelete: (r: FirewallRule) => void;
}) => {
  const captionId = useId();
  const keys = ruleKeys(rules);
  const anyBusy = [...busy].some((b) => b.startsWith('rule-') || b === 'add');

  return (
    <div className="lp-fw-rules rounded-lg border border-gray-200 bg-white overflow-hidden" role="region" aria-labelledby={captionId}>
      <p role="status" className="sr-only">{status}</p>
      <table className="w-full text-sm">
        <caption id={captionId} className="sr-only">Firewall rules, applied from top to bottom</caption>
        <thead className="bg-gray-100 text-xs uppercase tracking-wide text-gray-500">
          <tr>
            <th scope="col" className="px-3 py-2 text-left font-semibold w-10">#</th>
            <th scope="col" className="px-3 py-2 text-left font-semibold">On</th>
            <th scope="col" className="px-3 py-2 text-left font-semibold">Dir</th>
            <th scope="col" className="px-3 py-2 text-left font-semibold">Action</th>
            <th scope="col" className="px-3 py-2 text-left font-semibold">Service</th>
            <th scope="col" className="px-3 py-2 text-left font-semibold">Source</th>
            <th scope="col" className="px-3 py-2 text-left font-semibold">Destination</th>
            <th scope="col" className="px-3 py-2 text-left font-semibold">Iface</th>
            <th scope="col" className="px-3 py-2 text-left font-semibold">Comment</th>
            {isAdmin && <th scope="col" className="lp-fw-actions px-3 py-2 font-semibold"><span className="sr-only">Actions</span></th>}
          </tr>
        </thead>
        <tbody className="divide-y divide-gray-200">
          {rules.map((r, i) => {
            const rowBusy = busy.has(`rule-${r.pos}`);
            const off = !r.enable;
            return (
              <tr
                key={keys[i]}
                className={`${editingPos === r.pos ? 'bg-blue-50' : 'hover:bg-gray-50'} ${off ? 'text-gray-400' : 'text-gray-800'} ${rowBusy ? 'opacity-60' : ''}`}
              >
                <td data-label="#" className="px-3 py-2 font-mono text-xs text-gray-500">{r.pos}</td>
                <td data-label="On" className="px-3 py-2">
                  <Switch
                    hideLabel
                    label={`Rule ${r.pos} on`}
                    checked={!off}
                    disabled={!isAdmin}
                    busy={rowBusy}
                    blocked={anyBusy}
                    onChange={(on) => onToggle(r, on)}
                  />
                </td>
                <td data-label="Dir" className="px-3 py-2 uppercase text-xs font-semibold">{r.type === 'group' ? 'group' : r.type}</td>
                <td data-label="Action" className="px-3 py-2">
                  <span className={`inline-block px-2 py-0.5 rounded text-xs font-semibold ${r.type === 'group' ? 'bg-violet-100 text-violet-800' : ACTION_TONE[r.action] ?? 'bg-gray-100 text-gray-700'}`}>
                    {r.action}
                  </span>
                </td>
                <td data-label="Service" className="px-3 py-2 font-mono text-xs">{service(r)}</td>
                <td data-label="Source" className="px-3 py-2 font-mono text-xs break-all">{r.type === 'group' ? '—' : withPort(r.source, r.sport)}</td>
                <td data-label="Destination" className="px-3 py-2 font-mono text-xs break-all">{r.type === 'group' ? '—' : withPort(r.dest, r.dport)}</td>
                <td data-label="Iface" className="px-3 py-2 font-mono text-xs">{r.iface || 'any'}</td>
                <td data-label="Comment" className="px-3 py-2 text-xs max-w-[16rem]">
                  <span className="block truncate" title={r.comment || undefined}>{r.comment || ''}</span>
                </td>
                {isAdmin && (
                  <td className="lp-fw-actions px-2 py-1 whitespace-nowrap">
                    <IconButton icon={FiEdit2} label={`Edit rule ${r.pos}`} tone="blue" blocked={anyBusy} onClick={() => onEdit(r)} />
                    <IconButton icon={FiArrowUp} label={`Move rule ${r.pos} up`} blocked={anyBusy || i === 0} onClick={() => onMove(r, -1)} />
                    <IconButton icon={FiArrowDown} label={`Move rule ${r.pos} down`} blocked={anyBusy || i === rules.length - 1} onClick={() => onMove(r, 1)} />
                    <IconButton icon={FiTrash2} label={`Delete rule ${r.pos}`} tone="red" blocked={anyBusy} onClick={() => onDelete(r)} />
                  </td>
                )}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
};

export default FirewallRulesTable;
