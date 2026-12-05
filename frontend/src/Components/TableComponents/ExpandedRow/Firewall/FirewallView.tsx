import { useState } from 'react';
import type { IconType } from 'react-icons';
import { FiPlus, FiRefreshCw, FiShield, FiShieldOff, FiTrash2 } from 'react-icons/fi';
import api from '../../../../api';
import { FirewallRule, FirewallRuleInput, VM } from '../../../../types';
import styles from '../../../../CSS/ExpandedArea.module.css';
import ConfirmActionDialog from '../../ActionButtons/ConfirmActionDialog';
import { Spinner, Switch } from './FirewallControls';
import FirewallOptionsPanel, { OptionsDraft } from './FirewallOptionsPanel';
import FirewallRuleForm from './FirewallRuleForm';
import FirewallRulesTable from './FirewallRulesTable';
import FirewallStatusNotes from './FirewallStatusNotes';
import { effectiveOptions, emptyRule, hasInboundAccept, ruleToInput } from './firewallUtils';
import { useFirewall } from './useFirewall';
import { useAccess } from '../../../../access';

interface FirewallViewProps {
  vm: VM;
  node: string;
  addAlert: (msg: string, type: string) => void;
  /** Called after a NIC's firewall flag changed, so the Networking card reloads. */
  onNicChange?: () => void;
}

type Confirm = {
  title: string;
  message: string;
  label: string;
  tone: 'danger' | 'warning';
  icon: IconType;
  action: () => void;
};

const LOCKOUT = 'all incoming connections (SSH, RDP, web) are blocked';

/*
 * Full-width card under Disks / Networking / Snapshots: the VM's firewall switch, the per-NIC
 * firewall flags, the options and the rules. Changing anything needs the VM firewall permission (src/access.ts;
 * the backend checks too); everyone else sees it read-only.
 */
const FirewallView = ({ vm, node, addAlert, onNicChange }: FirewallViewProps) => {
  const isAdmin = useAccess().can('vm.firewall'); // named for the shared firewall controls' prop
  const { overview, refs, busy, run } = useFirewall(node, vm.vmid, addAlert);
  const data = overview.data;
  const base = `/vm/${node}/qemu/${vm.vmid}/firewall`;
  const label = `VM ${vm.vmid}${vm.name ? ` (${vm.name})` : ''}`;

  const [form, setForm] = useState<{ pos: number | null; initial: FirewallRuleInput } | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const [confirm, setConfirm] = useState<Confirm | null>(null);
  const [moveStatus, setMoveStatus] = useState('');

  const opts = data ? effectiveOptions(data.options) : null;
  const vmOn = !!opts?.enable;
  const noInboundAccept = data ? !hasInboundAccept(data.rules) : false;
  const blocksInbound = (policy?: string) => !!policy && policy !== 'ACCEPT' && noInboundAccept;

  // ── Writes ────────────────────────────────────────────────────────────────

  const setEnabled = (on: boolean) => {
    if (!data) return;
    const doIt = () =>
      run('enable', () => api.put(`${base}/options`, { enable: on, digest: data.options_digest }),
        `Firewall ${on ? 'on' : 'off'} for ${label}`);
    if (!on) {
      setConfirm({
        title: 'Turn off the firewall?', label: 'Turn off', tone: 'warning', icon: FiShieldOff, action: doIt,
        message: 'All traffic to and from this VM is then allowed. Its rules are kept and apply again when you turn it back on.',
      });
    } else if (blocksInbound(opts?.policy_in) && data.nics.some((n) => n.firewall)) {
      setConfirm({
        title: 'Turn on the firewall?', label: 'Turn on anyway', tone: 'warning', icon: FiShield, action: doIt,
        message: `Inbound policy is ${opts?.policy_in} and no inbound ACCEPT rule is on, so ${LOCKOUT}. Add an inbound rule first unless that is what you want.`,
      });
    } else {
      doIt();
    }
  };

  const saveOptions = (changes: Partial<OptionsDraft>) => {
    if (!data) return;
    const doIt = () =>
      run('options', () => api.put(`${base}/options`, { ...changes, digest: data.options_digest }),
        `Firewall options saved for ${label}`);
    if (vmOn && changes.policy_in && blocksInbound(changes.policy_in)) {
      setConfirm({
        title: `Set inbound policy to ${changes.policy_in}?`, label: `Set ${changes.policy_in}`, tone: 'warning', icon: FiShield, action: doIt,
        message: `No inbound ACCEPT rule is on, so ${LOCKOUT} once this is saved.`,
      });
    } else {
      doIt();
    }
  };

  const toggleNic = (net: string, on: boolean) => {
    if (!data) return;
    const doIt = () =>
      run(`nic-${net}`, () => api.put(`${base}/nic/${net}`, { firewall: on, digest: data.config_digest }),
        `${net} firewall ${on ? 'on' : 'off'} for ${label}`).then((ok) => { if (ok) onNicChange?.(); });
    if (on && vmOn && blocksInbound(opts?.policy_in)) {
      setConfirm({
        title: `Turn on the firewall for ${net}?`, label: 'Turn on anyway', tone: 'warning', icon: FiShield, action: doIt,
        message: `Inbound policy is ${opts?.policy_in} and no inbound ACCEPT rule is on, so on ${net} ${LOCKOUT}.`,
      });
    } else {
      doIt();
    }
  };

  const submitRule = (r: FirewallRuleInput) => {
    if (!data || !form) return;
    setFormError(null);
    // A group rule takes only the group, enable, interface and comment.
    const payload = r.type === 'group'
      ? { type: r.type, action: r.action, enable: r.enable, iface: r.iface, comment: r.comment }
      : r;
    const { pos } = form;
    const write = pos === null
      ? () => api.post(`${base}/rules`, { ...payload, digest: data.rules_digest })
      : () => api.put(`${base}/rules/${pos}`, { ...payload, digest: data.rules_digest });
    run(pos === null ? 'add' : `rule-${pos}`, write,
      pos === null ? `Rule added to ${label}` : `Rule ${pos} saved for ${label}`, setFormError)
      .then((ok) => { if (ok) setForm(null); });
  };

  const toggleRule = (r: FirewallRule, on: boolean) =>
    data && run(`rule-${r.pos}`, () => api.patch(`${base}/rules/${r.pos}`, { enable: on, digest: data.rules_digest }),
      `Rule ${r.pos} ${on ? 'on' : 'off'} for ${label}`);

  const moveRule = (r: FirewallRule, dir: -1 | 1) => {
    if (!data) return;
    // Proxmox takes the rule out and re-inserts it in front of the rule now at `moveto`,
    // so one step down is pos + 2 (pos + 1 would put it back where it was).
    const moveto = dir === -1 ? r.pos - 1 : r.pos + 2;
    const target = r.pos + dir;
    run(`rule-${r.pos}`, () => api.patch(`${base}/rules/${r.pos}`, { moveto, digest: data.rules_digest }))
      .then((ok) => { if (ok) setMoveStatus(`Rule moved to position ${target} of ${data.rules.length}.`); });
  };

  const deleteRule = (r: FirewallRule) => {
    if (!data) return;
    setConfirm({
      title: `Delete rule ${r.pos}?`, label: 'Delete rule', tone: 'danger', icon: FiTrash2,
      message: `${r.type.toUpperCase()} ${r.action}${r.comment ? ` “${r.comment}”` : ''}. This can't be undone.`,
      action: () => {
        if (form?.pos === r.pos) setForm(null);
        run(`rule-${r.pos}`, () => api.delete(`${base}/rules/${r.pos}`, { params: { digest: data.rules_digest } }),
          `Rule ${r.pos} deleted from ${label}`);
      },
    });
  };

  const refresh = () => { overview.refetch(); refs.refetch(); };

  // ── Render ────────────────────────────────────────────────────────────────

  const formSaving = !!form && busy.has(form.pos === null ? 'add' : `rule-${form.pos}`);

  return (
    <section aria-labelledby={`fw-title-${vm.vmid}`} className="w-full text-left">
      <div className={styles.cardHeader}>
        <div className="flex items-center gap-3 flex-wrap">
          <h5 id={`fw-title-${vm.vmid}`} className={styles.cardTitle}>Firewall</h5>
          {data && (
            <span className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-xs font-semibold ${vmOn ? 'bg-emerald-100 text-emerald-800' : 'bg-gray-200 text-gray-600'}`}>
              {vmOn ? <FiShield className="w-3 h-3" aria-hidden="true" /> : <FiShieldOff className="w-3 h-3" aria-hidden="true" />}
              {vmOn ? 'On' : 'Off'}
            </span>
          )}
          {!isAdmin && <span className="text-xs text-gray-500">Read only</span>}
        </div>
        <div className="flex items-center gap-3 flex-wrap justify-end">
          {data && isAdmin && (
            <Switch label="Firewall" checked={vmOn} busy={busy.has('enable')} onChange={setEnabled} />
          )}
          <button
            type="button"
            onClick={refresh}
            title="Reload firewall"
            aria-label="Reload firewall"
            className="p-2 rounded-lg text-gray-500 hover:bg-gray-200 hover:text-gray-900 transition-colors"
          >
            <FiRefreshCw className={`w-4 h-4 ${overview.isFetching ? 'animate-spin' : ''}`} aria-hidden="true" />
          </button>
          {isAdmin && (
            <button
              type="button"
              onClick={() => { setFormError(null); setForm({ pos: null, initial: emptyRule() }); }}
              disabled={!data || !!form}
              className={`${styles.button} ${!data || form ? styles['button-disabled'] : styles['button-blue']}`}
            >
              <FiPlus aria-hidden="true" /> Add rule
            </button>
          )}
        </div>
      </div>

      {overview.isLoading && (
        <p className="flex items-center gap-2 text-sm text-gray-500" role="status"><Spinner /> Loading firewall…</p>
      )}
      {overview.error && !data && (
        <p className="text-sm text-red-600">Couldn't load the firewall: {(overview.error as any)?.response?.data?.detail || (overview.error as Error).message}</p>
      )}

      {data && (
        <div className="space-y-5">
          <FirewallStatusNotes data={data} isAdmin={isAdmin} busy={busy} onToggleNic={toggleNic} />

          <div className="lp-fw-layout"><div>
            <div>
              <h6 className="text-xs font-semibold uppercase tracking-wide text-gray-500 mb-2">Options</h6>
              <FirewallOptionsPanel options={data.options} isAdmin={isAdmin} saving={busy.has('options')} onSave={saveOptions} />
            </div>

            <div className="min-w-0 space-y-3">
              <h6 className="text-xs font-semibold uppercase tracking-wide text-gray-500">
                Rules <span className="font-normal normal-case tracking-normal">({data.rules.length}, first match wins)</span>
              </h6>

              {form && (
                <FirewallRuleForm
                  key={form.pos ?? 'new'}
                  initial={form.initial}
                  isEdit={form.pos !== null}
                  nics={data.nics.map((n) => n.name)}
                  refs={refs.data}
                  saving={formSaving}
                  serverError={formError}
                  onSubmit={submitRule}
                  onCancel={() => { setForm(null); setFormError(null); }}
                />
              )}

              {data.rules.length === 0 ? (
                <div className="flex items-center justify-center p-6 text-gray-500 text-sm italic border border-dashed border-gray-300 rounded-lg">
                  No rules. Traffic follows the {opts?.policy_in} inbound / {opts?.policy_out} outbound policy.
                </div>
              ) : (
                <FirewallRulesTable
                  rules={data.rules}
                  isAdmin={isAdmin}
                  busy={busy}
                  editingPos={form?.pos ?? null}
                  status={moveStatus}
                  onToggle={toggleRule}
                  onEdit={(r) => { setFormError(null); setForm({ pos: r.pos, initial: ruleToInput(r) }); }}
                  onMove={moveRule}
                  onDelete={deleteRule}
                />
              )}
            </div>
          </div></div>
        </div>
      )}

      {confirm && (
        <ConfirmActionDialog
          title={confirm.title}
          message={confirm.message}
          confirmLabel={confirm.label}
          icon={confirm.icon}
          tone={confirm.tone}
          onConfirm={() => { const a = confirm.action; setConfirm(null); a(); }}
          onCancel={() => setConfirm(null)}
        />
      )}
    </section>
  );
};

export default FirewallView;
