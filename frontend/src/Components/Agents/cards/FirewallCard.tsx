import { runActionResult, agentActionKey } from '../agentsApi';
import { useAgentRunner } from '../useAgentJob';
import {
  CardHead, ErrorNote, HelpList, HelpP, Loading, OfflineNote, ReloadButton, Spinner, readError, useAgentRead, type AgentCardProps,
} from './common';

interface FwProfile { name: string; enabled: boolean; inbound_default: string; outbound_default: string }
interface FwResult {
  profiles: FwProfile[];
  // macOS (agent 2.7.0): the application firewall as one "Application" profile, plus these details.
  kind?: string;
  block_all?: boolean;
  stealth?: boolean | null;
  allow_signed?: boolean | null;
  allow_signed_downloaded?: boolean | null;
}

/*
 * Windows Defender Firewall: per-profile (Domain/Private/Public) on/off and default inbound/outbound action.
 * macOS: the application firewall (one "Application" profile; inbound Block = block all incoming), plus stealth
 * mode. Reads firewall.get; each change is firewall.set, then the card refetches. Admin only.
 */
const FirewallCard = ({ agent, canAct, canRead = canAct, addAlert }: AgentCardProps) => {
  const q = useAgentRead<FwResult>(agent, 'firewall.get', canRead && agent.online);
  const { busy, run } = useAgentRunner(addAlert);
  const key = agentActionKey(agent.id, 'firewall.get');
  const titleId = `ag-fw-${agent.id}`;
  const can = canAct && agent.online;
  const mac = agent.os === 'macos';
  const d = q.data;

  const setProfile = (profile: string, change: Record<string, unknown>, id: string) =>
    run(id, () => runActionResult(agent.id, 'firewall.set', { profile, ...change }, { waitS: 15 }),
      { refetch: [key], success: `Firewall ${profile} updated` });

  return (
    <section aria-labelledby={titleId} className="w-full text-left">
      <CardHead id={titleId} title="Firewall"
        help={mac ? <>
          <HelpP>The macOS application firewall (<code>firewall.get</code>, read with <code>socketfilterfw</code>). macOS has one firewall, shown as the "Application" profile.</HelpP>
          <HelpList items={[
            <>Each change (<code>firewall.set</code>, as root) applies at once, for every app on the Mac.</>,
            <><strong>Inbound: Block all incoming</strong> refuses every incoming connection except the basic network services, even for apps you allowed. <strong>Allow</strong> lets apps accept connections by the per-app rules.</>,
            <><strong>Stealth mode</strong> makes the Mac ignore pings and probes on closed ports.</>,
            'The application firewall never filters outgoing connections, so there is no outbound setting. The agent connects out to the server, so these changes don\u2019t cut it off.',
            'This card is not the Proxmox firewall of the VM.',
          ]} />
        </> : <>
          <HelpP>Windows Defender Firewall on this machine, per network profile: Domain, Private and Public (<code>firewall.get</code>).</HelpP>
          <HelpList items={[
            <>Each change (<code>firewall.set</code>, as SYSTEM) applies at once to that profile, for every program on the machine.</>,
            'Turning a profile off, or setting its inbound default to Allow, lets any computer on that kind of network reach every listening program.',
            "The agent's own connection goes out to the server, so these changes don't cut it off.",
            'The outbound default stays Allow. This card is not the Proxmox firewall of the VM (that one is in the VM row).',
          ]} />
        </>}>
        {canRead && agent.online && <ReloadButton label="Reload firewall state" onClick={() => q.refetch()} spinning={q.isFetching} />}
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
                <label className="flex items-center gap-2 text-sm"
                  title={`Turn the firewall for the ${pr.name} profile on or off (applies at once)`}>
                  <input type="checkbox" checked={pr.enabled} disabled={!can || bEn}
                    onChange={(e) => setProfile(pr.name, { enabled: e.target.checked }, `fw-${pr.name}-en`)} className="h-4 w-4" />
                  {bEn ? <Spinner /> : (pr.enabled ? 'On' : 'Off')}
                </label>
                <label className="flex items-center gap-1.5 text-xs text-gray-600 ml-auto"
                  title={mac
                    ? 'Block all incoming connections (except basic network services), or allow them by the per-app rules'
                    : 'What happens to incoming connections that no rule allows: Block (the safe default) or Allow'}>
                  Inbound
                  <select value={pr.inbound_default} disabled={!can || bIn}
                    onChange={(e) => setProfile(pr.name, { inbound: e.target.value }, `fw-${pr.name}-in`)}
                    className="px-2 py-1 text-xs border border-gray-300 rounded-md">
                    <option value="Block">{mac ? 'Block all incoming' : 'Block'}</option>
                    <option value="Allow">{mac ? 'Allow (per-app rules)' : 'Allow'}</option>
                    {!mac && <option value="NotConfigured" disabled>NotConfigured</option>}
                  </select>
                </label>
              </div>
            );
          })}
          {mac && d && d.stealth != null && (
            <div className="flex flex-wrap items-center gap-3 border border-gray-200 rounded-lg px-3 py-2">
              <span className="font-semibold text-sm w-20">Stealth</span>
              <label className="flex items-center gap-2 text-sm" title="Ignore pings and probes on closed ports (applies at once)">
                <input type="checkbox" checked={!!d.stealth} disabled={!can || busy.has('fw-stealth')}
                  onChange={(e) => setProfile('Application', { stealth: e.target.checked }, 'fw-stealth')} className="h-4 w-4" />
                {busy.has('fw-stealth') ? <Spinner /> : (d.stealth ? 'On' : 'Off')}
              </label>
            </div>
          )}
          {mac && d && (d.allow_signed != null || d.allow_signed_downloaded != null) && (
            <p className="text-xs text-gray-500">
              Signed software may accept connections automatically: built-in {d.allow_signed ? 'yes' : 'no'},
              downloaded {d.allow_signed_downloaded ? 'yes' : 'no'}.
            </p>
          )}
          <p className="text-xs text-gray-500">
            {mac
              ? 'Turning the firewall off exposes the Mac. Outgoing connections are never filtered (no outbound block on macOS).'
              : 'Turning a profile off exposes the machine. The default outbound action stays Allow.'}
          </p>
        </div>
      )}
    </section>
  );
};

export default FirewallCard;
