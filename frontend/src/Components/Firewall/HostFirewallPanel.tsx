import { useState } from 'react';
import type { IconType } from 'react-icons';
import { FiRefreshCw, FiShield, FiShieldOff } from 'react-icons/fi';
import { useQuery } from '@tanstack/react-query';
import api from '../../api';
import { FirewallReferences, FirewallScopeData } from '../../types';
import ConfirmActionDialog from '../TableComponents/ActionButtons/ConfirmActionDialog';
import { Spinner, Switch } from '../TableComponents/ExpandedRow/Firewall/FirewallControls';
import { useFirewallRunner } from '../TableComponents/ExpandedRow/Firewall/useFirewall';
import LevelOptionsForm, { OptionField } from './LevelOptionsForm';
import RulesSection from './RulesSection';
import { LoadError } from './AccessNote';
import { useAccess } from '../../access';

const CLUSTER_FIELDS: OptionField[] = [
  { key: 'policy_in', label: 'Inbound policy', kind: 'policy', def: 'DROP', hint: 'For traffic to the nodes that no rule matches.' },
  { key: 'policy_out', label: 'Outbound policy', kind: 'policy', def: 'ACCEPT' },
  { key: 'ebtables', label: 'ebtables', kind: 'bool', hint: 'Bridge-level filtering (MAC filter, ARP).' },
];

const NODE_FIELDS: OptionField[] = [
  { key: 'log_level_in', label: 'Inbound log', kind: 'log' },
  { key: 'log_level_out', label: 'Outbound log', kind: 'log' },
  { key: 'nosmurfs', label: 'SMURF filter', kind: 'bool', hint: 'Drop packets with a broadcast source address.' },
  { key: 'smurf_log_level', label: 'SMURF log', kind: 'log' },
  { key: 'tcpflags', label: 'TCP flags filter', kind: 'bool', hint: 'Drop illegal combinations of TCP flags.' },
  { key: 'tcp_flags_log_level', label: 'TCP flags log', kind: 'log' },
  { key: 'ndp', label: 'NDP', kind: 'bool', hint: 'Allow IPv6 neighbour discovery.' },
];

type Confirm = { title: string; message: string; label: string; icon: IconType; action: () => void };

export const scopeKey = (scope: string, name?: string | null) => ['fw-admin', scope, name ?? ''] as const;

/*
 * The datacenter (scope "cluster") or one node's firewall: on/off, options and rules.
 * The datacenter firewall is off unless enable=1; a node's is on unless enable=0. Nothing
 * filters while the datacenter firewall is off.
 */
const HostFirewallPanel = ({
  scope, name, refs, addAlert, datacenterOn,
}: {
  scope: 'cluster' | 'node';
  name?: string;
  refs?: FirewallReferences;
  addAlert: (msg: string, type: string) => void;
  /** Node panels: the datacenter switch (null: unknown), for the "has no effect" note. */
  datacenterOn?: boolean | null;
}) => {
  const isCluster = scope === 'cluster';
  // Datacenter/node firewall: admins only (not a grantable permission); everyone else reads it.
  const { isAdmin } = useAccess();
  const label = isCluster ? 'Datacenter' : `Node ${name}`;
  const key = scopeKey(scope, name);
  const params = isCluster ? undefined : { name: name! };
  const q = useQuery({
    queryKey: key,
    queryFn: async () => (await api.get<FirewallScopeData>(`/firewall/scope/${scope}`, { params })).data,
    retry: (n, err: any) => err?.response?.status !== 403 && n < 2,
  });
  const { busy, run } = useFirewallRunner(key, label, addAlert);
  const [confirm, setConfirm] = useState<Confirm | null>(null);
  const data = q.data;
  const opts = data?.options ?? {};
  const on = isCluster ? Number(opts.enable ?? 0) > 0 : opts.enable === undefined || Number(opts.enable) !== 0;
  const policyIn = String(opts.policy_in ?? 'DROP');

  const put = (changes: Record<string, string | number>, id: string, success: string) =>
    run(id, () => api.put(`/firewall/scope/${scope}/options`, { options: changes, digest: data?.options_digest }, { params }), success);

  const setEnabled = (next: boolean) => {
    const doIt = () => put({ enable: next ? 1 : 0 }, 'enable', `${label} firewall ${next ? 'on' : 'off'}`);
    if (isCluster && next) {
      setConfirm({
        title: 'Turn on the datacenter firewall?', label: 'Turn on', icon: FiShield, action: doIt,
        message: `Every node then filters its traffic, and VMs whose own firewall is on start filtering too. Inbound traffic to the nodes follows the inbound policy (${policyIn}): Proxmox keeps the web UI (8006) and SSH (22) open only from the cluster's local network, so you may be cut off if you reach Proxmox from another network. Add ACCEPT rules for that first.`,
      });
    } else if (isCluster) {
      setConfirm({
        title: 'Turn off the datacenter firewall?', label: 'Turn off', icon: FiShieldOff, action: doIt,
        message: 'While it is off no node or VM firewall filters anything: all traffic is allowed. Rules and settings are kept.',
      });
    } else if (!next) {
      setConfirm({
        title: `Turn off the firewall on node ${name}?`, label: 'Turn off', icon: FiShieldOff, action: doIt,
        message: 'Its host rules stop applying, and so do the firewalls of the VMs on this node. Rules and settings are kept.',
      });
    } else {
      doIt();
    }
  };

  const saveOptions = (changes: Record<string, string | number>) => {
    const doIt = () => put(changes, 'options', `${label} firewall options saved`);
    const newIn = changes.policy_in;
    if (isCluster && on && typeof newIn === 'string' && newIn !== 'ACCEPT') {
      setConfirm({
        title: `Set the inbound policy to ${newIn}?`, label: `Set ${newIn}`, icon: FiShield, action: doIt,
        message: `Inbound traffic to every node that no rule accepts is then ${newIn === 'DROP' ? 'dropped' : 'rejected'}, except the web UI and SSH from the cluster's local network.`,
      });
    } else {
      doIt();
    }
  };

  const titleId = `fw-admin-${scope}-${name ?? 'dc'}`;
  return (
    <section aria-labelledby={titleId} className="space-y-5">
      <div className="flex items-center justify-between gap-3 flex-wrap border-b border-gray-200 pb-3">
        <div className="flex items-center gap-3 flex-wrap">
          <h3 id={titleId} className="text-base font-semibold text-gray-900">{isCluster ? 'Datacenter firewall' : `Node ${name} firewall`}</h3>
          {data && (
            <span className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-xs font-semibold ${on ? 'bg-emerald-100 text-emerald-800' : 'bg-gray-200 text-gray-600'}`}>
              {on ? <FiShield className="w-3 h-3" aria-hidden="true" /> : <FiShieldOff className="w-3 h-3" aria-hidden="true" />}
              {on ? 'On' : 'Off'}
            </span>
          )}
        </div>
        <div className="flex items-center gap-3">
          {data && <Switch label="Firewall" checked={on} busy={busy.has('enable')} onChange={setEnabled} disabled={!isAdmin} />}
          <button
            type="button"
            onClick={() => q.refetch()}
            title={`Reload ${label.toLowerCase()} firewall`}
            aria-label={`Reload ${label.toLowerCase()} firewall`}
            className="p-2 rounded-lg text-gray-500 hover:bg-gray-200 hover:text-gray-900 transition-colors"
          >
            <FiRefreshCw className={`w-4 h-4 ${q.isFetching ? 'animate-spin' : ''}`} aria-hidden="true" />
          </button>
        </div>
      </div>

      {q.isLoading && <p className="flex items-center gap-2 text-sm text-gray-500" role="status"><Spinner /> Loading firewall…</p>}
      {q.error && !data && <LoadError error={q.error} what={isCluster ? 'the datacenter firewall' : `the firewall of node ${name}`} path={isCluster ? '/' : `/nodes/${name}`} />}

      {data && (
        <>
          {!isCluster && datacenterOn === false && (
            <p className="text-sm rounded-md border border-amber-200 bg-amber-50 text-amber-800 px-3 py-2">
              The datacenter firewall is off, so nothing here filters traffic until it is turned on.
            </p>
          )}
          {isCluster && !on && (
            <p className="text-sm rounded-md border border-amber-200 bg-amber-50 text-amber-800 px-3 py-2">
              The datacenter firewall is off: no node or VM rule filters traffic.
            </p>
          )}
          <div className="lp-fw-layout"><div>
            <div>
              <h4 className="text-xs font-semibold uppercase tracking-wide text-gray-500 mb-2">Options</h4>
              <LevelOptionsForm
                fields={isCluster ? CLUSTER_FIELDS : NODE_FIELDS}
                options={opts}
                isAdmin={isAdmin}
                saving={busy.has('options')}
                onSave={saveOptions}
              />
            </div>
            <RulesSection
              rules={data.rules}
              digest={data.rules_digest}
              url={`/firewall/scope/${scope}/rules`}
              params={params}
              label={label}
              isAdmin={isAdmin}
              busy={busy}
              run={run}
              refs={refs}
              ifaceHints={['vmbr0']}
              emptyText={isCluster
                ? `No datacenter rules. Inbound traffic to the nodes follows the ${policyIn} policy.`
                : 'No rules for this node. The datacenter rules and policies apply.'}
            />
          </div></div>
        </>
      )}

      {confirm && (
        <ConfirmActionDialog
          title={confirm.title}
          message={confirm.message}
          confirmLabel={confirm.label}
          icon={confirm.icon}
          tone="warning"
          onConfirm={() => { const a = confirm.action; setConfirm(null); a(); }}
          onCancel={() => setConfirm(null)}
        />
      )}
    </section>
  );
};

export default HostFirewallPanel;
