import { FiAlertTriangle, FiInfo } from 'react-icons/fi';
import { FirewallOverview } from '../../../../types';
import { Switch } from './FirewallControls';
import { effectiveOptions, hasInboundAccept } from './firewallUtils';

const Note = ({ tone, children }: { tone: 'warn' | 'info'; children: React.ReactNode }) => (
  <li
    className={`flex items-start gap-2 text-xs rounded-md px-3 py-2 border ${
      tone === 'warn' ? 'bg-amber-50 border-amber-200 text-amber-800' : 'bg-blue-50 border-blue-200 text-blue-800'
    }`}
  >
    {tone === 'warn'
      ? <FiAlertTriangle className="w-3.5 h-3.5 mt-0.5 shrink-0" aria-hidden="true" />
      : <FiInfo className="w-3.5 h-3.5 mt-0.5 shrink-0" aria-hidden="true" />}
    <span>{children}</span>
  </li>
);

/*
 * Why rules might not apply. Proxmox only filters a NIC's traffic when the datacenter firewall,
 * the node firewall and this VM's firewall are all on AND the NIC has firewall=1.
 */
const FirewallStatusNotes = ({
  data, isAdmin, busy, onToggleNic,
}: {
  data: FirewallOverview;
  isAdmin: boolean;
  busy: Set<string>;
  onToggleNic: (net: string, on: boolean) => void;
}) => {
  const opts = effectiveOptions(data.options);
  const vmOn = !!opts.enable;
  const anyNic = data.nics.some((n) => n.firewall);
  const lockout = vmOn && opts.policy_in !== 'ACCEPT' && !hasInboundAccept(data.rules);

  return (
    <div className="space-y-3">
      <ul className="space-y-2" aria-label="Firewall status">
        {data.datacenter_enabled === false && (
          <Note tone="warn">The Datacenter firewall is off, so no VM rules apply. Turn it on under Datacenter → Firewall → Options in Proxmox.</Note>
        )}
        {data.datacenter_enabled === null && (
          <Note tone="info">The Datacenter firewall state is unknown (this account can't read it). Rules apply only when it is on.</Note>
        )}
        {data.node_enabled === false && (
          <Note tone="warn">The node's firewall is off, so no VM rules apply on this node.</Note>
        )}
        {vmOn && data.nics.length > 0 && !anyNic && (
          <Note tone="warn">No network interface has its firewall flag on, so the rules filter nothing. Turn it on for an interface below.</Note>
        )}
        {lockout && (
          <Note tone="warn">
            Inbound policy is {opts.policy_in} and no inbound ACCEPT rule is on: all incoming connections (SSH, RDP, web) are blocked.
          </Note>
        )}
      </ul>

      {data.nics.length > 0 && (
        <div className="flex flex-wrap items-center gap-x-6 gap-y-2">
          <span className="text-xs font-semibold uppercase tracking-wide text-gray-500">Interfaces</span>
          {data.nics.map((n) => (
            <Switch
              key={n.name}
              label={`${n.name} firewall`}
              checked={n.firewall}
              disabled={!isAdmin}
              busy={busy.has(`nic-${n.name}`)}
              onChange={(on) => onToggleNic(n.name, on)}
            />
          ))}
        </div>
      )}
    </div>
  );
};

export default FirewallStatusNotes;
