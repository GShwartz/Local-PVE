import { useState } from 'react';
import { FiPlus, FiTrash2 } from 'react-icons/fi';
import api from '../../api';
import { FirewallReferences, FirewallRule, FirewallRuleInput } from '../../types';
import styles from '../../CSS/ExpandedArea.module.css';
import ConfirmActionDialog from '../TableComponents/ActionButtons/ConfirmActionDialog';
import FirewallRuleForm from '../TableComponents/ExpandedRow/Firewall/FirewallRuleForm';
import FirewallRulesTable from '../TableComponents/ExpandedRow/Firewall/FirewallRulesTable';
import { emptyRule, ruleToInput } from '../TableComponents/ExpandedRow/Firewall/firewallUtils';

type Run = (id: string, write: () => Promise<unknown>, success?: string, onError?: (m: string) => void) => Promise<boolean>;

/*
 * The rules of one firewall on the admin page (datacenter, node or security group): the rule
 * form, the table and the write calls. The same table and form as the VM card; host-level
 * rules type their interface (vmbr0, eno1) instead of picking a VM NIC.
 */
const RulesSection = ({
  rules, digest, url, params, label, isAdmin, busy, run, refs, allowGroup = true, ifaceHints = [], emptyText, idPrefix = '',
}: {
  rules: FirewallRule[];
  digest?: string;
  /** Rules collection, e.g. /firewall/scope/node/rules. */
  url: string;
  params?: Record<string, string>;
  /** Names the firewall in alerts, e.g. "Node pve". */
  label: string;
  isAdmin: boolean;
  busy: Set<string>;
  run: Run;
  refs?: FirewallReferences;
  /** false inside a security group (no group-in-group). */
  allowGroup?: boolean;
  ifaceHints?: string[];
  emptyText: string;
  /** Busy-id prefix, when several sections share one runner. */
  idPrefix?: string;
}) => {
  const [form, setForm] = useState<{ pos: number | null; initial: FirewallRuleInput } | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const [confirmDelete, setConfirmDelete] = useState<FirewallRule | null>(null);
  const [moveStatus, setMoveStatus] = useState('');
  const bid = (id: string) => `${idPrefix}${id}`;
  const ruleBusy = new Set([...busy].filter((b) => b.startsWith(idPrefix)).map((b) => b.slice(idPrefix.length)));

  const submitRule = (r: FirewallRuleInput) => {
    if (!form) return;
    setFormError(null);
    const payload = r.type === 'group'
      ? { type: r.type, action: r.action, enable: r.enable, iface: r.iface, comment: r.comment }
      : r;
    const { pos } = form;
    const write = pos === null
      ? () => api.post(url, { ...payload, digest }, { params })
      : () => api.put(`${url}/${pos}`, { ...payload, digest }, { params });
    run(bid(pos === null ? 'add' : `rule-${pos}`), write,
      pos === null ? `Rule added to ${label}` : `Rule ${pos} saved for ${label}`, setFormError)
      .then((ok) => { if (ok) setForm(null); });
  };

  const toggleRule = (r: FirewallRule, on: boolean) =>
    run(bid(`rule-${r.pos}`), () => api.patch(`${url}/${r.pos}`, { enable: on, digest }, { params }),
      `Rule ${r.pos} ${on ? 'on' : 'off'} for ${label}`);

  const moveRule = (r: FirewallRule, dir: -1 | 1) => {
    // Proxmox re-inserts the rule in front of the one now at `moveto`: one step down is pos + 2.
    const moveto = dir === -1 ? r.pos - 1 : r.pos + 2;
    const target = r.pos + dir;
    run(bid(`rule-${r.pos}`), () => api.patch(`${url}/${r.pos}`, { moveto, digest }, { params }))
      .then((ok) => { if (ok) setMoveStatus(`Rule moved to position ${target} of ${rules.length}.`); });
  };

  const deleteRule = (r: FirewallRule) => {
    if (form?.pos === r.pos) setForm(null);
    run(bid(`rule-${r.pos}`), () => api.delete(`${url}/${r.pos}`, { params: { ...params, digest } }),
      `Rule ${r.pos} deleted from ${label}`);
  };

  const formSaving = !!form && ruleBusy.has(form.pos === null ? 'add' : `rule-${form.pos}`);

  return (
    <div className="min-w-0 space-y-3">
      <div className="flex items-center justify-between gap-3 flex-wrap">
        <h4 className="text-xs font-semibold uppercase tracking-wide text-gray-500">
          Rules <span className="font-normal normal-case tracking-normal">({rules.length}, first match wins)</span>
        </h4>
        {isAdmin && (
          <button
            type="button"
            onClick={() => { setFormError(null); setForm({ pos: null, initial: emptyRule() }); }}
            disabled={!!form}
            className={`${styles.button} ${form ? styles['button-disabled'] : styles['button-blue']}`}
          >
            <FiPlus aria-hidden="true" /> Add rule
          </button>
        )}
      </div>

      {form && (
        <FirewallRuleForm
          key={form.pos ?? 'new'}
          initial={form.initial}
          isEdit={form.pos !== null}
          nics={ifaceHints}
          hostIface
          allowGroup={allowGroup}
          refs={refs}
          saving={formSaving}
          serverError={formError}
          onSubmit={submitRule}
          onCancel={() => { setForm(null); setFormError(null); }}
        />
      )}

      {rules.length === 0 ? (
        <div className="flex items-center justify-center p-6 text-gray-500 text-sm italic border border-dashed border-gray-300 rounded-lg">
          {emptyText}
        </div>
      ) : (
        <FirewallRulesTable
          rules={rules}
          isAdmin={isAdmin}
          busy={ruleBusy}
          editingPos={form?.pos ?? null}
          status={moveStatus}
          onToggle={toggleRule}
          onEdit={(r) => { setFormError(null); setForm({ pos: r.pos, initial: ruleToInput(r) }); }}
          onMove={moveRule}
          onDelete={setConfirmDelete}
        />
      )}

      {confirmDelete && (
        <ConfirmActionDialog
          title={`Delete rule ${confirmDelete.pos}?`}
          message={`${confirmDelete.type.toUpperCase()} ${confirmDelete.action}${confirmDelete.comment ? ` “${confirmDelete.comment}”` : ''} from ${label}. This can't be undone.`}
          confirmLabel="Delete rule"
          icon={FiTrash2}
          tone="danger"
          onConfirm={() => { const r = confirmDelete; setConfirmDelete(null); deleteRule(r); }}
          onCancel={() => setConfirmDelete(null)}
        />
      )}
    </div>
  );
};

export default RulesSection;
