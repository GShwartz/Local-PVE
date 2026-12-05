import { useId, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { FiMonitor } from 'react-icons/fi';
import ConfirmActionDialog from '../../TableComponents/ActionButtons/ConfirmActionDialog';
import { Switch } from '../../TableComponents/ExpandedRow/Firewall/FirewallControls';
import { agentActionKey, runActionResult, type RdpStatus } from '../agentsApi';
import { useAgentRunner } from '../useAgentJob';
import { useAgentDefaults, useDefaulted } from '../agentSettingsApi';
import {
  CardHead, ErrorNote, InfoLine, Loading, OfflineNote, ReloadButton, readError, useAgentRead, type AgentCardProps,
} from './common';

const YesNo = ({ on, yes = 'Yes', no = 'No' }: { on: boolean; yes?: string; no?: string }) => (
  <span className={on ? 'text-emerald-700 font-medium' : 'text-gray-600'}>{on ? yes : no}</span>
);

/*
 * Remote Desktop: `rdp.status`, and a switch that runs `rdp.enable` / `rdp.disable` (both return
 * the new status, which replaces the card's data). Turning it off asks first.
 */
const RdpCard = ({ agent, isAdmin, addAlert }: AgentCardProps) => {
  const uid = useId();
  const queryClient = useQueryClient();
  const can = isAdmin && agent.online;
  const key = agentActionKey(agent.id, 'rdp.status');
  const status = useAgentRead<RdpStatus>(agent, 'rdp.status', can);
  const { busy, run } = useAgentRunner(addAlert);
  const { defaults } = useAgentDefaults(agent.id, isAdmin); // Settings → Agents
  const [includeUser, setIncludeUser] = useDefaulted<boolean>(defaults?.rdp.include_current_user, true);
  const [confirmOff, setConfirmOff] = useState(false);
  const titleId = `ag-rdp-${agent.id}`;
  const s = status.data;
  const canWrite = can && agent.capabilities.includes('rdp.enable') && agent.capabilities.includes('rdp.disable');

  const setEnabled = (on: boolean) =>
    run('rdp', async () => {
      const next = await runActionResult<RdpStatus>(agent.id, on ? 'rdp.enable' : 'rdp.disable',
        on ? { include_current_user: includeUser } : {}, { waitS: 20 });
      queryClient.setQueryData(key, next);
      return next;
    }, { success: `Remote Desktop ${on ? 'enabled' : 'disabled'} on ${agent.name}` });

  return (
    <section aria-labelledby={titleId} className="w-full text-left">
      <CardHead id={titleId} title="Remote Desktop"
        badge={s && (
          <span className={`px-2 py-0.5 rounded-full text-xs font-semibold ${s.enabled ? 'bg-emerald-100 text-emerald-800' : 'bg-gray-200 text-gray-700'}`}>
            {s.enabled ? 'On' : 'Off'}
          </span>
        )}>
        {can && <ReloadButton label="Reload Remote Desktop status" onClick={() => status.refetch()} spinning={status.isFetching} disabled={status.isFetching || busy.has('rdp')} />}
      </CardHead>

      {!agent.online && <OfflineNote what="Remote Desktop status and changes" />}
      {can && status.isLoading && <Loading>Reading Remote Desktop settings…</Loading>}
      {can && status.error && <ErrorNote>Couldn't read Remote Desktop: {readError(status.error)}</ErrorNote>}

      {s && (
        <>
          {canWrite && (
            <div className="flex flex-wrap items-center gap-x-5 gap-y-2 mb-3">
              <Switch label="Allow Remote Desktop" checked={s.enabled} busy={busy.has('rdp')}
                onChange={(on) => { if (on) void setEnabled(true); else setConfirmOff(true); }} />
              {!s.enabled && s.current_user && (
                <label htmlFor={`${uid}-cu`} className="flex items-center gap-2 text-xs text-gray-600">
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
            <InfoLine label="Signed-in user">
              {s.current_user
                ? <>{s.current_user} <span className="text-gray-500">({s.current_user_allowed ? 'may connect' : 'may not connect'})</span></>
                : <span className="text-gray-500">No one</span>}
            </InfoLine>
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
