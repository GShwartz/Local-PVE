import { useId, useState } from 'react';
import { FirewallReferences, FirewallRuleInput } from '../../../../types';
import styles from '../../../../CSS/ExpandedArea.module.css';
import { Spinner, Switch } from './FirewallControls';
import { ACTIONS, LOG_LEVELS, PORT_PROTOCOLS, PROTOCOLS, RuleErrors, validateRule } from './firewallUtils';

const inputCls = 'w-full px-2.5 py-1.5 bg-white border rounded-md text-sm text-gray-900 placeholder-gray-400 focus:ring-2 focus:ring-blue-500/30 focus:border-blue-500 disabled:opacity-50 disabled:cursor-not-allowed';

/**
 * Add or edit one rule. Choosing a macro clears and disables protocol and ports (the macro
 * defines them). Direction "Security group" swaps the action for a group picker; a group rule
 * only takes the interface and comment besides. Checks mirror the backend's.
 * VM rules pick a NIC; datacenter, node and security-group rules type an interface name
 * (`hostIface`). A security group can't include another group (`allowGroup={false}`).
 */
const FirewallRuleForm = ({
  initial, isEdit, nics, refs, saving, serverError, onSubmit, onCancel, hostIface = false, allowGroup = true,
}: {
  initial: FirewallRuleInput;
  isEdit: boolean;
  nics: string[];
  hostIface?: boolean;
  allowGroup?: boolean;
  refs?: FirewallReferences;
  saving: boolean;
  serverError: string | null;
  onSubmit: (rule: FirewallRuleInput) => void;
  onCancel: () => void;
}) => {
  const id = useId();
  const [rule, setRule] = useState<FirewallRuleInput>(initial);
  const [errors, setErrors] = useState<RuleErrors>({});
  const [touched, setTouched] = useState(false);

  const set = <K extends keyof FirewallRuleInput>(k: K, v: FirewallRuleInput[K]) => {
    const next = { ...rule, [k]: v };
    if (k === 'macro' && v) { next.proto = ''; next.sport = ''; next.dport = ''; next.icmp_type = ''; }
    if (k === 'proto' && !PORT_PROTOCOLS.includes(String(v))) { next.sport = ''; next.dport = ''; }
    if (k === 'proto' && !['icmp', 'ipv6-icmp'].includes(String(v))) next.icmp_type = '';
    if (k === 'type') {
      if (v === 'group') next.action = refs?.groups[0]?.name ?? '';
      else if (rule.type === 'group') next.action = 'ACCEPT';
    }
    setRule(next);
    if (touched) setErrors(validateRule(next, { hostIface }));
  };

  const isGroup = rule.type === 'group';
  const hasMacro = !!rule.macro;
  const portsOk = PORT_PROTOCOLS.includes(rule.proto ?? '');
  const isIcmp = ['icmp', 'ipv6-icmp'].includes(rule.proto ?? '');
  const aliasOptions = (refs?.refs ?? []).map((r) => (r.type === 'ipset' && !r.ref.startsWith('+') ? `+${r.ref}` : r.ref));

  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    setTouched(true);
    const errs = validateRule(rule, { hostIface });
    setErrors(errs);
    if (Object.keys(errs).length === 0) onSubmit(rule);
  };

  const field = (
    k: keyof FirewallRuleInput, label: string, control: React.ReactNode, wide = false,
  ) => (
    <div className={wide ? 'col-span-full' : ''}>
      <label htmlFor={`${id}-${k}`} className="block text-xs font-semibold text-gray-600 mb-1">{label}</label>
      {control}
      {errors[k] && <p id={`${id}-${k}-err`} className="mt-1 text-xs text-red-600">{errors[k]}</p>}
    </div>
  );
  const ctl = (k: keyof FirewallRuleInput) => ({
    id: `${id}-${k}`,
    'aria-invalid': errors[k] ? true : undefined,
    'aria-describedby': errors[k] ? `${id}-${k}-err` : undefined,
    className: `${inputCls} ${errors[k] ? 'border-red-400' : 'border-gray-300'}`,
    disabled: saving,
  });
  const text = (k: 'sport' | 'dport' | 'source' | 'dest' | 'comment' | 'icmp_type', placeholder: string, extra: Record<string, unknown> = {}) => (
    <input
      type="text"
      {...ctl(k)}
      {...extra}
      autoComplete="off"
      spellCheck={false}
      placeholder={placeholder}
      value={rule[k] ?? ''}
      onChange={(e) => set(k, e.target.value)}
    />
  );

  return (
    <form
      onSubmit={submit}
      noValidate
      aria-label={isEdit ? 'Edit firewall rule' : 'Add firewall rule'}
      className="rounded-lg border border-blue-200 bg-blue-50/40 p-4 space-y-4 animate-in fade-in slide-in-from-top-1"
    >
      <div className="grid gap-3 grid-cols-[repeat(auto-fit,minmax(10rem,1fr))]">
        {field('type', 'Direction', (
          <select {...ctl('type')} value={rule.type} onChange={(e) => set('type', e.target.value as FirewallRuleInput['type'])}>
            <option value="in">In</option>
            <option value="out">Out</option>
            {allowGroup && (
              <option value="group" disabled={!refs?.groups.length}>Security group{refs?.groups.length ? '' : ' (none defined)'}</option>
            )}
          </select>
        ))}
        {isGroup
          ? field('action', 'Security group', (
            <select {...ctl('action')} value={rule.action} onChange={(e) => set('action', e.target.value)}>
              {(refs?.groups ?? []).map((g) => (
                <option key={g.name} value={g.name}>{g.name}{g.comment ? ` – ${g.comment}` : ''}</option>
              ))}
            </select>
          ))
          : field('action', 'Action', (
            <select {...ctl('action')} value={rule.action} onChange={(e) => set('action', e.target.value)}>
              {ACTIONS.map((a) => <option key={a} value={a}>{a}</option>)}
            </select>
          ))}
        {!isGroup && field('macro', 'Macro', (
          <select {...ctl('macro')} value={rule.macro ?? ''} onChange={(e) => set('macro', e.target.value)}>
            <option value="">None</option>
            {(refs?.macros ?? []).map((m) => (
              <option key={m.name} value={m.name}>{m.name}</option>
            ))}
          </select>
        ))}
        {!isGroup && field('proto', 'Protocol', (
          <select {...ctl('proto')} disabled={saving || hasMacro} value={rule.proto ?? ''} onChange={(e) => set('proto', e.target.value)}>
            <option value="">Any</option>
            {PROTOCOLS.map((p) => <option key={p} value={p}>{p}</option>)}
          </select>
        ))}
        {field('iface', 'Interface', hostIface ? (
          <>
            <input
              type="text"
              {...ctl('iface')}
              list={`${id}-ifaces`}
              autoComplete="off"
              spellCheck={false}
              maxLength={20}
              placeholder="any (e.g. vmbr0)"
              value={rule.iface ?? ''}
              onChange={(e) => set('iface', e.target.value.trim())}
            />
            <datalist id={`${id}-ifaces`}>{nics.map((n) => <option key={n} value={n} />)}</datalist>
          </>
        ) : (
          <select {...ctl('iface')} value={rule.iface ?? ''} onChange={(e) => set('iface', e.target.value)}>
            <option value="">Any</option>
            {nics.map((n) => <option key={n} value={n}>{n}</option>)}
          </select>
        ))}
      </div>

      {!isGroup && (
        <div className="grid gap-3 grid-cols-[repeat(auto-fit,minmax(10rem,1fr))]">
          {field('source', 'Source', text('source', 'any (IP, CIDR, alias, +ipset)', { list: `${id}-refs` }))}
          {field('sport', 'Source port', text('sport', portsOk ? 'any' : 'needs tcp/udp', { disabled: saving || !portsOk }))}
          {field('dest', 'Destination', text('dest', 'any (IP, CIDR, alias, +ipset)', { list: `${id}-refs` }))}
          {field('dport', 'Destination port', text('dport', portsOk ? 'e.g. 22 or 8000:8080' : 'needs tcp/udp', { disabled: saving || !portsOk }))}
          {isIcmp && field('icmp_type', 'ICMP type', text('icmp_type', 'any (e.g. echo-request)'))}
          {field('log', 'Log level', (
            <select {...ctl('log')} value={rule.log ?? ''} onChange={(e) => set('log', e.target.value)}>
              <option value="">default (nolog)</option>
              {LOG_LEVELS.map((l) => <option key={l} value={l}>{l}</option>)}
            </select>
          ))}
          <datalist id={`${id}-refs`}>
            {aliasOptions.map((r) => <option key={r} value={r} />)}
          </datalist>
        </div>
      )}

      <div className="grid gap-3 grid-cols-[repeat(auto-fit,minmax(10rem,1fr))] items-end">
        {field('comment', 'Comment', text('comment', 'optional', { maxLength: 256 }), true)}
      </div>

      {serverError && (
        <p role="alert" className="text-xs text-red-700 bg-red-50 border border-red-200 rounded-md px-3 py-2">{serverError}</p>
      )}

      <div className="flex flex-wrap items-center gap-3 pt-1">
        <Switch label="Rule on" checked={rule.enable} disabled={saving} onChange={(on) => set('enable', on)} />
        <span className="flex-1" />
        {!isEdit && <span className="text-xs text-gray-500">New rules go to the top. Rules apply from top to bottom.</span>}
        <button type="button" onClick={onCancel} disabled={saving} className="px-3 py-1.5 text-xs font-semibold text-gray-600 hover:text-gray-900 disabled:opacity-50">
          Cancel
        </button>
        <button type="submit" disabled={saving} className={`${styles.button} ${saving ? styles['button-disabled'] : styles['button-blue']}`}>
          {saving ? <><Spinner /> Saving…</> : isEdit ? 'Save rule' : 'Add rule'}
        </button>
      </div>
    </form>
  );
};

export default FirewallRuleForm;
