import { useId } from 'react';
import { RotateCw } from 'lucide-react';
import { CardButton, CardHead, HelpList, HelpP, OfflineNote, type AgentCardProps } from './common';
import type { useAgentAdmin } from '../useAgentAdmin';
import { useAgentDefaults, useDefaulted, withValue } from '../agentSettingsApi';

const DELAYS = [5, 30, 60, 300];

/** Power: reboot the machine (`power.reboot`), after a confirmation. */
const PowerCard = ({ agent, isAdmin, admin }: AgentCardProps & { admin: ReturnType<typeof useAgentAdmin> }) => {
  const uid = useId();
  const { defaults } = useAgentDefaults(agent.id, isAdmin); // Settings → Agents
  const [delay, setDelay] = useDefaulted<number>(defaults?.power.reboot_delay_s, 5);
  const titleId = `ag-power-${agent.id}`;
  const busy = admin.busy.has(`reboot-${agent.id}`);
  const can = isAdmin && agent.online;

  return (
    <section aria-labelledby={titleId} className="w-full text-left">
      <CardHead id={titleId} title="Power"
        help={<>
          <HelpP>Restarts the machine with the agent's <code>power.reboot</code> action, after you confirm.</HelpP>
          <HelpList items={[
            agent.os === 'windows'
              ? 'Windows counts down the delay with a "Restart requested by the Local-PVE agent" notice, then closes every app: unsaved work in them is lost.'
              : agent.os === 'macos'
                ? 'The agent waits for the delay, then restarts the Mac (shutdown -r now) without warning signed-in users: unsaved work is lost.'
                : 'The agent waits for the delay, then restarts the machine (systemctl reboot) without warning signed-in users: unsaved work is lost.',
            'The agent goes offline during the restart and reconnects by itself when the machine is back.',
          ]} />
          <HelpP>Default delay: Settings → Agents.</HelpP>
        </>} />
      {!agent.online && <div className="mb-3"><OfflineNote what="Power actions" /></div>}
      {isAdmin ? (
        <div className="flex flex-wrap items-end gap-3">
          <label htmlFor={`${uid}-d`} className="flex flex-col gap-1 text-xs font-semibold text-gray-600"
            title="How long to wait before the restart">
            Delay
            <select id={`${uid}-d`} value={delay} onChange={(e) => setDelay(Number(e.target.value))} disabled={!can || busy}
              className="h-8 px-2 text-sm font-normal border border-gray-300 rounded-lg">
              {withValue(DELAYS, delay).map((d) => <option key={d} value={d}>{d < 60 ? `${d} seconds` : `${d / 60} minute${d > 60 ? 's' : ''}`}</option>)}
            </select>
          </label>
          <CardButton tone="red" onClick={() => admin.askReboot(agent, delay)} disabled={!can || busy} busy={busy}
            title="Restart the machine after the delay (asks first)">
            {!busy && <RotateCw size={13} aria-hidden="true" />} Reboot…
          </CardButton>
        </div>
      ) : (
        <p className="text-sm text-gray-500">Only admins can reboot the machine.</p>
      )}
      <p className="mt-3 text-xs text-gray-500">The agent goes offline during the restart and reconnects by itself.</p>
    </section>
  );
};

export default PowerCard;
