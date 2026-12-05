import { useQueryClient } from '@tanstack/react-query';
import { Switch } from '../../TableComponents/ExpandedRow/Firewall/FirewallControls';
import { agentActionKey, runActionResult, type StartupItem } from '../agentsApi';
import { useAgentRunner } from '../useAgentJob';
import {
  CardHead, ErrorNote, Loading, OfflineNote, ReloadButton, readError, useAgentRead, type AgentCardProps,
} from './common';

const LOCATION: Record<string, string> = {
  HKLM_Run: 'All users (registry)',
  HKLM_Run32: 'All users (registry, 32-bit)',
  HKCU_Run: 'Signed-in user (registry)',
  Startup_User: 'Signed-in user (Startup folder)',
  Startup_Common: 'All users (Startup folder)',
};

/*
 * Startup apps: `startup.list`, one switch per item (`startup.set`, which returns the updated
 * item; the switch stays busy until it has). Same effect as Task Manager's Startup tab.
 */
const StartupCard = ({ agent, isAdmin, addAlert }: AgentCardProps) => {
  const queryClient = useQueryClient();
  const can = isAdmin && agent.online;
  const key = agentActionKey(agent.id, 'startup.list');
  const list = useAgentRead<{ items: StartupItem[] }>(agent, 'startup.list', can);
  const { busy, run } = useAgentRunner(addAlert);
  const titleId = `ag-start-${agent.id}`;
  const canWrite = can && agent.capabilities.includes('startup.set');
  const items = list.data?.items ?? [];

  const toggle = (item: StartupItem, enabled: boolean) =>
    run(`startup-${item.id}`, async () => {
      const next = await runActionResult<StartupItem>(agent.id, 'startup.set', { id: item.id, enabled }, { waitS: 15 });
      queryClient.setQueryData<{ items: StartupItem[] }>(key, (old) =>
        old ? { items: old.items.map((x) => (x.id === item.id ? { ...x, ...next } : x)) } : old);
      return next;
    }, { success: `${item.name} ${enabled ? 'starts' : "doesn't start"} with Windows now` });

  return (
    <section aria-labelledby={titleId} className="w-full text-left">
      <CardHead id={titleId} title="Startup apps"
        badge={list.data && <span className="text-xs text-gray-500">{items.filter((i) => i.enabled).length} of {items.length} on</span>}>
        {can && <ReloadButton label="Reload startup apps" onClick={() => list.refetch()} spinning={list.isFetching} disabled={list.isFetching} />}
      </CardHead>

      {!agent.online && <OfflineNote what="Startup apps" />}
      {can && list.isLoading && <Loading>Reading startup apps…</Loading>}
      {can && list.error && <ErrorNote>Couldn't list startup apps: {readError(list.error)}</ErrorNote>}

      {list.data && (items.length === 0 ? (
        <p className="p-4 text-sm text-gray-600 border border-dashed border-gray-300 rounded-lg text-center">No startup apps.</p>
      ) : (
        <ul className="lp-ag-list max-h-80 overflow-y-auto">
          {items.map((item) => (
            <li key={item.id} className="flex items-start justify-between gap-3">
              <div className="min-w-0">
                <span className="block text-sm font-medium text-gray-800 truncate" title={item.name}>{item.name}</span>
                <span className="block text-xs text-gray-500">
                  {LOCATION[item.location] ?? item.location}{item.user ? ` · ${item.user}` : ''}
                </span>
                <code className="block text-[11px] text-gray-500 truncate" title={item.command}>{item.command}</code>
              </div>
              {canWrite ? (
                <Switch label={`Start ${item.name} with Windows`} hideLabel checked={item.enabled}
                  busy={busy.has(`startup-${item.id}`)} onChange={(on) => void toggle(item, on)} />
              ) : (
                <span className="text-xs text-gray-600 shrink-0">{item.enabled ? 'On' : 'Off'}</span>
              )}
            </li>
          ))}
        </ul>
      ))}
    </section>
  );
};

export default StartupCard;
