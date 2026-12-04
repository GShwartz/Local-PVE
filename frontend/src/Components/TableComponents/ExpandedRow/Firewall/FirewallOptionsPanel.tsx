import { useEffect, useId, useState } from 'react';
import { FirewallOptions } from '../../../../types';
import styles from '../../../../CSS/ExpandedArea.module.css';
import { Spinner, Switch } from './FirewallControls';
import { ACTIONS, LOG_LEVELS, effectiveOptions } from './firewallUtils';

type Draft = ReturnType<typeof effectiveOptions> & { log_level_in: string; log_level_out: string };

const toDraft = (o: FirewallOptions): Draft => ({
  ...effectiveOptions(o),
  log_level_in: o.log_level_in ?? '',
  log_level_out: o.log_level_out ?? '',
});

const FLAGS: { key: 'dhcp' | 'ndp' | 'radv' | 'macfilter' | 'ipfilter'; label: string; hint: string }[] = [
  { key: 'dhcp', label: 'DHCP', hint: 'Allow DHCP traffic' },
  { key: 'ndp', label: 'NDP', hint: 'Allow IPv6 neighbour discovery' },
  { key: 'radv', label: 'Router advertisement', hint: 'Allow the VM to send IPv6 router advertisements' },
  { key: 'macfilter', label: 'MAC filter', hint: 'Drop traffic from MAC addresses other than the NIC’s' },
  { key: 'ipfilter', label: 'IP filter', hint: 'Drop traffic from IPs not in the ipfilter-netX ipset' },
];

const selectCls = 'w-full px-2.5 py-1.5 bg-white border border-gray-300 rounded-md text-sm text-gray-900 focus:ring-2 focus:ring-blue-500/30 focus:border-blue-500 disabled:opacity-60';

/**
 * In/out policies (always visible) and the other VM firewall options (in an Advanced
 * disclosure). The firewall on/off switch is in the card header; it saves at once.
 * `onSave` gets only the changed keys; the parent decides whether to confirm first.
 */
const FirewallOptionsPanel = ({
  options, isAdmin, saving, onSave,
}: {
  options: FirewallOptions;
  isAdmin: boolean;
  saving: boolean;
  onSave: (changes: Partial<Draft>) => void;
}) => {
  const id = useId();
  const [draft, setDraft] = useState<Draft>(() => toDraft(options));
  // Reset the draft whenever Proxmox's options change (after a save, or someone else's edit).
  const serverJson = JSON.stringify(options);
  useEffect(() => setDraft(toDraft(options)), [serverJson]); // eslint-disable-line react-hooks/exhaustive-deps

  const base = toDraft(options);
  const changes = (Object.keys(draft) as (keyof Draft)[]).reduce<Partial<Draft>>((acc, k) => {
    if (k !== 'enable' && draft[k] !== base[k]) (acc as any)[k] = draft[k];
    return acc;
  }, {});
  const dirty = Object.keys(changes).length > 0;
  const set = <K extends keyof Draft>(k: K, v: Draft[K]) => setDraft((d) => ({ ...d, [k]: v }));

  return (
    <form
      className="space-y-3"
      onSubmit={(e) => { e.preventDefault(); if (dirty) onSave(changes); }}
    >
      <div className="grid gap-3 grid-cols-[repeat(auto-fit,minmax(9rem,1fr))]">
        {(['policy_in', 'policy_out'] as const).map((k) => (
          <div key={k}>
            <label htmlFor={`${id}-${k}`} className="block text-xs font-semibold text-gray-600 mb-1">
              {k === 'policy_in' ? 'Inbound policy' : 'Outbound policy'}
            </label>
            <select
              id={`${id}-${k}`}
              className={selectCls}
              value={draft[k]}
              disabled={!isAdmin || saving}
              onChange={(e) => set(k, e.target.value as Draft[typeof k])}
            >
              {ACTIONS.map((a) => <option key={a} value={a}>{a}</option>)}
            </select>
          </div>
        ))}
        {(['log_level_in', 'log_level_out'] as const).map((k) => (
          <div key={k}>
            <label htmlFor={`${id}-${k}`} className="block text-xs font-semibold text-gray-600 mb-1">
              {k === 'log_level_in' ? 'Inbound log' : 'Outbound log'}
            </label>
            <select
              id={`${id}-${k}`}
              className={selectCls}
              value={draft[k]}
              disabled={!isAdmin || saving}
              onChange={(e) => set(k, e.target.value)}
            >
              <option value="">default (nolog)</option>
              {LOG_LEVELS.map((l) => <option key={l} value={l}>{l}</option>)}
            </select>
          </div>
        ))}
      </div>

      <details className="group rounded-md border border-gray-200 bg-white">
        <summary className="cursor-pointer select-none px-3 py-2 text-xs font-semibold text-gray-600 hover:text-gray-900">
          Advanced options
        </summary>
        <div className="grid gap-x-6 gap-y-2 px-3 pb-3 pt-1 grid-cols-[repeat(auto-fit,minmax(14rem,1fr))]">
          {FLAGS.map((f) => (
            <div key={f.key} className="flex items-center justify-between gap-3" title={f.hint}>
              <Switch
                label={f.label}
                checked={!!draft[f.key]}
                disabled={!isAdmin || saving}
                onChange={(on) => set(f.key, on ? 1 : 0)}
              />
            </div>
          ))}
        </div>
      </details>

      {isAdmin && (
        <div className="flex items-center gap-2">
          <button
            type="submit"
            disabled={!dirty || saving}
            className={`${styles.button} ${!dirty || saving ? styles['button-disabled'] : styles['button-blue']}`}
          >
            {saving ? <><Spinner /> Saving…</> : 'Save options'}
          </button>
          {dirty && !saving && (
            <button
              type="button"
              onClick={() => setDraft(base)}
              className="text-xs font-medium text-gray-500 hover:text-gray-800 px-2 py-1"
            >
              Discard
            </button>
          )}
        </div>
      )}
    </form>
  );
};

export type OptionsDraft = Draft;
export default FirewallOptionsPanel;
