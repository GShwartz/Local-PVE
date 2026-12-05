import { runActionResult, agentActionKey } from '../agentsApi';
import { useAgentRunner } from '../useAgentJob';
import { CardHead, ErrorNote, Loading, OfflineNote, ReloadButton, Spinner, readError, useAgentRead, type AgentCardProps } from './common';

interface FwProfile { name: string; enabled: boolean; inbound_default: string; outbound_default: string }
interface FwResult { profiles: FwProfile[] }

/*
 * Windows Defender Firewall: per-profile (Domain/Private/Public) on/off and default inbound/outbound action.
 * Reads firewall.get; each change is firewall.set, then the card refetches. Admin only.
 */
const FirewallCard = ({ agent, isAdmin, addAlert }: AgentCardProps) => {
  const q = useAgentRead<FwResult>(agent, 'firewall.get', isAdmin && agent.online);
  const { busy, run } = useAgentRunner(addAlert);
  const key = agentActionKey(agent.id, 'firewall.get');
  const titleId = `ag-fw-${agent.id}`;
  const can = isAdmin && agent.online;

  const setProfile = (profile: string, change: Record<string, unknown>, id: string) =>
    run(id, () => runActionResult(agent.id, 'firewall.set', { profile, ...change }, { waitS: 15 }),
      { refetch: [key], success: `Firewall ${profile} updated` });

  return (
    <section aria-labelledby={titleId} className="w-full text-left">
      <CardHead id={titleId} title="Firewall">
        {can && <ReloadButton label="Reload firewall state" onClick={() => q.refetch()} spinning={q.isFetching} />}
      </CardHead>
      {!agent.online && <div className="mb-3"><OfflineNote what="The firewall" /></div>}
      {q.isLoading && <Loading>Loading firewall…</Loading>}
      {q.error && <ErrorNote>{readError(q.error)}</ErrorNote>}

      {q.data && (
        <div className="space-y-2">
          {q.data.profiles.map((pr) => {
            const bEn = busy.has(`fw-${pr.name}-en`);
            const bIn = busy.has(`fw-${pr.name}-in`);
            return (
              <div key={pr.name} className="flex flex-wrap items-center gap-3 border border-gray-200 rounded-lg px-3 py-2">
                <span className="font-semibold text-sm w-20">{pr.name}</span>
                <label className="flex items-center gap-2 text-sm">
                  <input type="checkbox" checked={pr.enabled} disabled={!can || bEn}
                    onChange={(e) => setProfile(pr.name, { enabled: e.target.checked }, `fw-${pr.name}-en`)} className="h-4 w-4" />
                  {bEn ? <Spinner /> : (pr.enabled ? 'On' : 'Off')}
                </label>
                <label className="flex items-center gap-1.5 text-xs text-gray-600 ml-auto">
                  Inbound
                  <select value={pr.inbound_default} disabled={!can || bIn}
                    onChange={(e) => setProfile(pr.name, { inbound: e.target.value }, `fw-${pr.name}-in`)}
                    className="px-2 py-1 text-xs border border-gray-300 rounded-md">
                    <option value="Block">Block</option>
                    <option value="Allow">Allow</option>
                    <option value="NotConfigured" disabled>NotConfigured</option>
                  </select>
                </label>
              </div>
            );
          })}
          <p className="text-xs text-gray-500">Turning a profile off exposes the machine. The default outbound action stays Allow.</p>
        </div>
      )}
    </section>
  );
};

export default FirewallCard;
