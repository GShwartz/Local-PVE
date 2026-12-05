import { runActionResult, agentActionKey } from '../agentsApi';
import { useAgentRunner } from '../useAgentJob';
import {
  CardHead, ErrorNote, HelpList, HelpP, Loading, OfflineNote, ReloadButton, Spinner, readError, useAgentRead, type AgentCardProps,
} from './common';

interface PrivacySetting { key: string; label: string; enabled: boolean | null }
interface PrivacyResult { settings: PrivacySetting[] }

/*
 * Privacy toggles (info.txt): telemetry, advertising ID, location, activity history, app diagnostics — each backed
 * by a registry value. "On" means the data collection / feature is enabled. Reads privacy.get; a toggle is
 * privacy.set. Admin only.
 */
const PrivacyCard = ({ agent, canAct, canRead = canAct, addAlert }: AgentCardProps) => {
  const q = useAgentRead<PrivacyResult>(agent, 'privacy.get', canRead && agent.online);
  const { busy, run } = useAgentRunner(addAlert);
  const key = agentActionKey(agent.id, 'privacy.get');
  const titleId = `ag-priv-${agent.id}`;
  const can = canAct && agent.online;

  const toggle = (setting: string, enabled: boolean) =>
    run(`pv-${setting}`, () => runActionResult(agent.id, 'privacy.set', { setting, enabled }, { waitS: 15 }),
      { refetch: [key], success: 'Privacy setting updated' });

  return (
    <section aria-labelledby={titleId} className="w-full text-left">
      <CardHead id={titleId} title="Privacy"
        help={<>
          <HelpP>Windows data-collection settings: telemetry, advertising ID, location, activity history and app diagnostics (<code>privacy.get</code>).</HelpP>
          <HelpList items={[
            <>Each switch (<code>privacy.set</code>) writes one machine-wide registry value as SYSTEM, for every user of the machine.</>,
            '"Enabled" means Windows may collect that data or use that feature. "Not set" means Windows uses its own default.',
            'Some settings apply only after the user signs out or the machine restarts. Windows Settings may show them as "managed by your organization".',
          ]} />
        </>}>
        {canRead && agent.online && <ReloadButton label="Reload privacy settings" onClick={() => q.refetch()} spinning={q.isFetching} />}
      </CardHead>
      {!agent.online && <div className="mb-3"><OfflineNote what="Privacy settings" /></div>}
      {q.isLoading && <Loading>Loading settings…</Loading>}
      {q.error && <ErrorNote>{readError(q.error)}</ErrorNote>}

      {q.data && (
        <ul className="space-y-1.5">
          {q.data.settings.map((s) => {
            const b = busy.has(`pv-${s.key}`);
            const on = s.enabled === true;
            return (
              <li key={s.key} className="flex items-center gap-3 border border-gray-200 rounded-lg px-3 py-2">
                <span className="text-sm flex-1">{s.label}
                  {s.enabled === null && <span className="ml-2 text-xs text-gray-400">(not set — OS default)</span>}
                </span>
                {b ? <Spinner /> : (
                  <label className="flex items-center gap-2 text-xs text-gray-600"
                    title={`Allow (ticked) or turn off ${s.label} for the whole machine`}>
                    <input type="checkbox" checked={on} disabled={!can} onChange={(e) => toggle(s.key, e.target.checked)} className="h-4 w-4" />
                    {on ? 'Enabled' : 'Disabled'}
                  </label>
                )}
              </li>
            );
          })}
        </ul>
      )}
      <p className="text-xs text-gray-500 mt-2">Disabling a setting turns off that data collection for the machine.</p>
    </section>
  );
};

export default PrivacyCard;
