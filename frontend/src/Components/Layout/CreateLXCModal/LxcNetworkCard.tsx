import { useId } from 'react';
import { Network, Plus, Trash2 } from 'lucide-react';
import { useNodeBridges } from '../CreateVMModal/useNodeProvisioning';
import { LIMITS, newNic, type LxcNicState, type NicProblems } from './lxcForm';
import { ValidatedInput } from './fields';

/*
 * Network card: eth0, eth1, … Each interface: bridge, IPv4 (DHCP / static / none), IPv6 (SLAAC / DHCP / static /
 * none), VLAN tag and the Proxmox firewall flag. Static addresses show their address + gateway fields.
 */

interface Props {
  node: string;
  nics: LxcNicState[];
  setNics: (nics: LxcNicState[]) => void;
  problems: NicProblems[];
}

const LxcNetworkCard = ({ node, nics, setNics, problems }: Props) => {
  const id = useId();
  const bq = useNodeBridges(node);
  const bridges = bq.data ?? ['vmbr0'];
  const patch = (key: number, p: Partial<LxcNicState>) => setNics(nics.map((n) => (n.key === key ? { ...n, ...p } : n)));

  return (
    <div className="lp-lxc-card">
      <div className="flex items-center justify-between gap-2">
        <p className="lp-lxc-title"><Network size={12} aria-hidden="true" /> Network</p>
        <button type="button" className="lp-lxc-btn" disabled={nics.length >= LIMITS.nics[1]}
          onClick={() => setNics([...nics, newNic(bridges[0] ?? 'vmbr0')])}>
          <Plus size={13} aria-hidden="true" /> Add interface
        </button>
      </div>
      {nics.map((n, i) => {
        const p = problems[i] ?? {};
        const pre = `${id}-n${n.key}`;
        return (
          <fieldset key={n.key} className="lp-lxc-nic">
            <legend className="lp-lxc-nic-name">eth{i}</legend>
            {nics.length > 1 && (
              <button type="button" className="lp-lxc-icon" aria-label={`Remove eth${i}`} title={`Remove eth${i}`}
                onClick={() => setNics(nics.filter((x) => x.key !== n.key))}>
                <Trash2 size={14} aria-hidden="true" />
              </button>
            )}
            <div className="lp-lxc-grid">
              <div className="lp-lxc-field">
                <label className="lp-lxc-label" htmlFor={`${pre}-br`}>Bridge</label>
                <select id={`${pre}-br`} className="lp-lxc-input" value={n.bridge} onChange={(e) => patch(n.key, { bridge: e.target.value })}>
                  {[...new Set([n.bridge, ...bridges])].map((b) => <option key={b} value={b}>{b}</option>)}
                </select>
              </div>
              <ValidatedInput id={`${pre}-vlan`} label="VLAN tag" optional error={p.vlan}
                inputMode="numeric" value={n.vlan} onChange={(v) => patch(n.key, { vlan: v })} placeholder="none" />

              <div className="lp-lxc-field">
                <label className="lp-lxc-label" htmlFor={`${pre}-v4`}>IPv4</label>
                <select id={`${pre}-v4`} className="lp-lxc-input" value={n.ipv4}
                  onChange={(e) => patch(n.key, { ipv4: e.target.value as LxcNicState['ipv4'] })}>
                  <option value="dhcp">DHCP</option>
                  <option value="static">Static</option>
                  <option value="none">None</option>
                </select>
              </div>
              <div className="lp-lxc-field">
                <label className="lp-lxc-label" htmlFor={`${pre}-v6`}>IPv6</label>
                <select id={`${pre}-v6`} className="lp-lxc-input" value={n.ipv6}
                  onChange={(e) => patch(n.key, { ipv6: e.target.value as LxcNicState['ipv6'] })}>
                  <option value="auto">Automatic (SLAAC)</option>
                  <option value="dhcp">DHCPv6</option>
                  <option value="static">Static</option>
                  <option value="none">None</option>
                </select>
              </div>

              {n.ipv4 === 'static' && <>
                <ValidatedInput id={`${pre}-ip4`} label="IPv4 address" hint="With the prefix, e.g. 10.0.0.50/24." error={p.ipv4Cidr}
                  value={n.ipv4Cidr} onChange={(v) => patch(n.key, { ipv4Cidr: v })} placeholder="10.0.0.50/24" required />
                <ValidatedInput id={`${pre}-gw4`} label="IPv4 gateway" optional error={p.gateway}
                  value={n.gateway} onChange={(v) => patch(n.key, { gateway: v })} placeholder="10.0.0.1" />
              </>}
              {n.ipv6 === 'static' && <>
                <ValidatedInput id={`${pre}-ip6`} label="IPv6 address" hint="With the prefix, e.g. fd00::50/64." error={p.ipv6Cidr}
                  value={n.ipv6Cidr} onChange={(v) => patch(n.key, { ipv6Cidr: v })} placeholder="fd00::50/64" required />
                <ValidatedInput id={`${pre}-gw6`} label="IPv6 gateway" optional error={p.gateway6}
                  value={n.gateway6} onChange={(v) => patch(n.key, { gateway6: v })} placeholder="fd00::1" />
              </>}
            </div>
            <label className="lp-lxc-check">
              <input type="checkbox" checked={n.firewall} onChange={(e) => patch(n.key, { firewall: e.target.checked })} />
              Proxmox firewall on this interface
            </label>
          </fieldset>
        );
      })}
    </div>
  );
};

export default LxcNetworkCard;
