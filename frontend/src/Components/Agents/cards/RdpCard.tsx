import { useId, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { FiMonitor } from 'react-icons/fi';
import { MonitorSmartphone } from 'lucide-react';
import { openDesktop } from '../../Desktop/openDesktop';
import ConfirmActionDialog from '../../TableComponents/ActionButtons/ConfirmActionDialog';
import { Switch } from '../../TableComponents/ExpandedRow/Firewall/FirewallControls';
import { agentActionKey, runActionResult, type RdpSession, type RdpStatus } from '../agentsApi';
import { agentLabel, hasCap } from '../agentUtils';
import { useAgentRunner } from '../useAgentJob';
import { useAgentDefaults, useDefaulted } from '../agentSettingsApi';
import { useAccess } from '../../../access';
import {
  CardButton, CardHead, ErrorNote, HelpList, HelpP, InfoLine, Loading, OfflineNote, ReloadButton, readError, useAgentRead,
  type AgentCardProps,
} from './common';

const YesNo = ({ on, yes = 'Yes', no = 'No' }: { on: boolean; yes?: string; no?: string }) => (
  <span className={on ? 'text-emerald-700 font-medium' : 'text-gray-600'}>{on ? yes : no}</span>
);

const SESSION_STATE: Record<RdpSession['state'], string> = { active: 'Active', disconnected: 'Disconnected', other: 'Other' };
const PROTOCOL: Record<RdpSession['protocol'], string> = { console: 'console', rdp: 'RDP', other: 'other' };

/** "gil · Active · RDP from LPVE-WEB (127.0.0.1) · locked" */
const sessionText = (x: RdpSession) => [
  x.user,
  SESSION_STATE[x.state] ?? x.state,
  x.protocol === 'rdp'
    ? `RDP${x.client_name ? ` from ${x.client_name}` : ''}${x.client_addr ? ` (${x.client_addr})` : ''}`
    : PROTOCOL[x.protocol] ?? x.protocol,
  x.ours ? 'our viewer' : null,
  x.locked ? 'locked' : null,
].filter(Boolean).join(' · ');

/*
 * Windows RDP settings: `rdp.status`, and a switch that runs `rdp.enable` / `rdp.disable` (both return
 * the new status, which replaces the card's data). Turning it off asks first. "Open remote desktop"
 * opens the browser viewer (docs/REMOTE_DESKTOP_DESIGN.md) with the Remote desktop permission when the agent can tunnel.
 */
const RdpCard = ({ agent, canAct, canRead = canAct, addAlert }: AgentCardProps) => {
  const uid = useId();
  const queryClient = useQueryClient();
  const can = canAct && agent.online;
  const key = agentActionKey(agent.id, 'rdp.status');
  const status = useAgentRead<RdpStatus>(agent, 'rdp.status', canRead && agent.online);
  const { busy, run } = useAgentRunner(addAlert);
  const { defaults } = useAgentDefaults(agent.id, canAct); // Settings → Agents
  const [includeUser, setIncludeUser] = useDefaulted<boolean>(defaults?.rdp.include_current_user, true);
  const [confirmOff, setConfirmOff] = useState(false);
  const titleId = `ag-rdp-${agent.id}`;
  const s = status.data;
  const canWrite = can && agent.capabilities.includes('rdp.enable') && agent.capabilities.includes('rdp.disable');
  // Opening the viewer is its own permission (Remote desktop); enabling RDP is System settings (canAct).
  const canOpen = useAccess().can('agent.desktop') && agent.online && hasCap(agent, 'rdp.tunnel');

  const setEnabled = (on: boolean) =>
    run('rdp', async () => {
      const next = await runActionResult<RdpStatus>(agent.id, on ? 'rdp.enable' : 'rdp.disable',
        on ? { include_current_user: includeUser } : {}, { waitS: 20 });
      queryClient.setQueryData(key, next);
      return next;
    }, { success: `Remote Desktop ${on ? 'enabled' : 'disabled'} on ${agent.name}` });

  return (
    <section aria-labelledby={titleId} className="w-full text-left">
      <CardHead id={titleId} title="Windows RDP settings"
        help={<>
          <HelpP>Whether this machine accepts Remote Desktop connections, who may connect, and who is signed in (<code>rdp.status</code>).</HelpP>
          <HelpList items={[
            <><strong>Allow Remote Desktop</strong> on (<code>rdp.enable</code>) turns on Remote Desktop and opens Windows Firewall's "Remote Desktop" rules for every network profile. "Also allow" adds the signed-in user to the Remote Desktop Users group.</>,
            'Turning it off (asks first) refuses new connections and closes those firewall rules; people connected now may be disconnected.',
            <><strong>Open remote desktop</strong> opens a browser viewer in a new tab, through the agent's own connection (no firewall rule needed). You sign in with a Windows account each time; nothing is stored. It is refused while someone else is actively using the machine.</>,
            'Changes apply at once and are made as SYSTEM in the registry and firewall.',
          ]} />
          <HelpP>Default for "Also allow": Settings → Agents.</HelpP>
        </>}
        badge={s && (
          <span className={`px-2 py-0.5 rounded-full text-xs font-semibold ${s.enabled ? 'bg-emerald-100 text-emerald-800' : 'bg-gray-200 text-gray-700'}`}>
            {s.enabled ? 'On' : 'Off'}
          </span>
        )}>
        {canRead && agent.online && <ReloadButton label="Reload Remote Desktop status" onClick={() => status.refetch()} spinning={status.isFetching} disabled={status.isFetching || busy.has('rdp')} />}
      </CardHead>

      {canOpen && (
        <div className="mb-3">
          <CardButton onClick={() => openDesktop({ kind: 'agent', agent_id: agent.id, name: agentLabel(agent) })}
            title="Open this machine's desktop in a new browser tab (asks for a Windows sign-in)">
            <MonitorSmartphone size={14} aria-hidden="true" /> Open remote desktop
          </CardButton>
        </div>
      )}
      {!agent.online && <OfflineNote what="Remote Desktop status and changes" />}
      {canRead && agent.online && status.isLoading && <Loading>Reading Remote Desktop settings…</Loading>}
      {canRead && agent.online && status.error && <ErrorNote>Couldn't read Remote Desktop: {readError(status.error)}</ErrorNote>}

      {s && (
        <>
          {canWrite && (
            <div className="flex flex-wrap items-center gap-x-5 gap-y-2 mb-3">
              <Switch label="Allow Remote Desktop" checked={s.enabled} busy={busy.has('rdp')}
                onChange={(on) => { if (on) void setEnabled(true); else setConfirmOff(true); }} />
              {!s.enabled && s.current_user && (
                <label htmlFor={`${uid}-cu`} className="flex items-center gap-2 text-xs text-gray-600"
                  title="When turning Remote Desktop on, also add this user to the Remote Desktop Users group">
                  <input id={`${uid}-cu`} type="checkbox" checked={includeUser} onChange={(e) => setIncludeUser(e.target.checked)} />
                  Also allow {s.current_user}
                </label>
              )}
            </div>
          )}
          <dl className="lp-ag-info">
            <InfoLine label="Enabled"><YesNo on={s.enabled} /></InfoLine>
            <InfoLine label="Port"><span className="tabular-nums">{s.port}</span></InfoLine>
            <InfoLine label="Network Level Auth"><YesNo on={s.nla} yes="Required" no="Not required" /></InfoLine>
            <InfoLine label="Firewall rule"><YesNo on={s.firewall_enabled} yes="Open" no="Closed" /></InfoLine>
            <InfoLine label="Allowed users">{s.rdp_users.length ? s.rdp_users.join(', ') : <span className="text-gray-500">Administrators only</span>}</InfoLine>
            {s.edition !== undefined && (
              <InfoLine label="Edition">
                {s.edition ?? <span className="text-gray-500">Unknown</span>}
                {s.build && <span className="text-gray-500"> · build {s.build}</span>}
                {s.can_host === false && <span className="text-amber-700"> · can't host Remote Desktop</span>}
              </InfoLine>
            )}
            {s.listening !== undefined && (
              <InfoLine label="Listening"><YesNo on={s.listening} yes={`Yes, on port ${s.port}`} no="No" /></InfoLine>
            )}
            <InfoLine label="Signed-in user">
              {s.current_user
                ? <>{s.current_user} <span className="text-gray-500">({s.current_user_allowed ? 'may connect' : 'may not connect'})</span></>
                : <span className="text-gray-500">No one</span>}
            </InfoLine>
            {s.sessions !== undefined && (
              <InfoLine label="Sessions">
                {s.sessions.length === 0
                  ? <span className="text-gray-500">No one signed in</span>
                  : (
                    <ul className="m-0 p-0 list-none grid gap-0.5">
                      {s.sessions.map((x) => <li key={`${x.id}-${x.user}`}>{sessionText(x)}</li>)}
                    </ul>
                  )}
              </InfoLine>
            )}
          </dl>
        </>
      )}

      {confirmOff && (
        <ConfirmActionDialog
          title="Turn off Remote Desktop?"
          message="New Remote Desktop connections are refused and the firewall rule is closed. Anyone connected now may be disconnected."
          confirmLabel="Turn off"
          icon={FiMonitor}
          tone="warning"
          onConfirm={() => { setConfirmOff(false); void setEnabled(false); }}
          onCancel={() => setConfirmOff(false)}
        />
      )}
    </section>
  );
};

export default RdpCard;
