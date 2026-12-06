import ExpandedCards, { type ExpandedCard } from '../TableComponents/ExpandedRow/Cards/ExpandedCards';
import type { Agent } from './agentsApi';
import { hasCap } from './agentUtils';
import { useAccess, type Permission } from '../../access';
import type { useAgentAdmin } from './useAgentAdmin';
import SystemInfoCard from './cards/SystemInfoCard';
import ProcessesCard from './cards/ProcessesCard';
import ShellCard from './cards/ShellCard';
import WinUpdateCard from './cards/WinUpdateCard';
import SoftwareUpdateCard from './cards/SoftwareUpdateCard';
import RdpCard from './cards/RdpCard';
import StartupCard from './cards/StartupCard';
import ScreenshotCard from './cards/ScreenshotCard';
import ScreenshotWatcherCard from './cards/ScreenshotWatcherCard';
import FilesCard from './cards/FilesCard';
import ScriptCard from './cards/ScriptCard';
import MessageCard from './cards/MessageCard';
import FirewallCard from './cards/FirewallCard';
import PrivacyCard from './cards/PrivacyCard';
import RegistryCard from './cards/RegistryCard';
import AppsCard from './cards/AppsCard';
import NetworkScanCard from './cards/NetworkScanCard';
import SecurityAuditCard from './cards/SecurityAuditCard';
import TerminalHistoryCard from './cards/TerminalHistoryCard';
import PowerCard from './cards/PowerCard';
import AgentInfoCard from './cards/AgentInfoCard';

export const AGENT_CARD_ORDER_KEY = 'agent-card-order';

/*
 * The agent row's cards, through the shared ExpandedCards (drag / menu re-ordering, first-line
 * height) with their own saved order. A card shows only when the agent's capabilities support it.
 * Role-based access (src/access.ts, backend permissions_pure.py): each card's actions need its permission
 * (canAct). Cards that only read status (System info, Processes, updates, RDP, Startup, Firewall, Privacy,
 * Applications) load for every role and stay read-only without the permission; cards that show private data or
 * only act (Screenshot, Shell, Scripts, Files, Popup, Watcher, Registry, Network scan, Audit) are hidden without it.
 */
const AgentExpandedRow = ({
  agent, addAlert, admin, colSpan,
}: {
  agent: Agent;
  addAlert: (msg: string, type: string) => void;
  admin: ReturnType<typeof useAgentAdmin>;
  colSpan: number;
}) => {
  const { can, role } = useAccess();
  const cap = (a: string) => hasCap(agent, a);
  // A card that acts with `perm`; `read`: its data is a status read (every role sees it, read-only).
  const p = (perm: Permission, read = false) => ({ agent, addAlert, canAct: can(perm), canRead: read || can(perm) });
  const show = (perm: Permission, read = false) => read || can(perm);

  // Default order (the user's choice, 2026-12-05): System info, Agent, Screenshot, Windows Update (macOS: Software
  // Update), Command shell, Run a script, Files, Processes, Power, RDP, Startup, Popup, Watcher, then the Windows
  // system and report cards.
  // The user's order is saved under AGENT_CARD_ORDER_KEY; ids missing from it join at their default position.
  // New cards need a new id.
  const cards: ExpandedCard[] = [
    { id: 'sysinfo', title: 'System info', content: <SystemInfoCard agent={agent} addAlert={addAlert} canAct={false} canRead /> },
    { id: 'agent', title: 'Agent', content: <AgentInfoCard {...p('agent.updates', true)} admin={admin} /> },
    { id: 'screenshot', title: 'Screenshot', visible: show('agent.screenshot') && cap('screenshot'), content: <ScreenshotCard {...p('agent.screenshot')} /> },
    { id: 'winupdate', title: 'Windows Update', visible: cap('winupdate.status'), content: <WinUpdateCard {...p('agent.updates', true)} /> },
    { id: 'softwareupdate', title: 'Software Update', visible: cap('softwareupdate.list'), content: <SoftwareUpdateCard {...p('agent.updates', true)} /> },
    { id: 'shell', title: 'Command shell', fullWidth: true, visible: show('agent.shell') && cap('shell.run'), content: <ShellCard {...p('agent.shell')} /> },
    { id: 'scripts', title: 'Run a script', fullWidth: true, visible: show('agent.shell') && cap('script.run'), content: <ScriptCard {...p('agent.shell')} /> },
    { id: 'files', title: 'Files', fullWidth: true, visible: show('agent.files') && cap('fs.list'), content: <FilesCard {...p('agent.files')} /> },
    { id: 'processes', title: 'Processes', fullWidth: true, visible: cap('processes.list'), content: <ProcessesCard {...p('agent.processes', true)} /> },
    { id: 'power', title: 'Power', visible: cap('power.reboot'), content: <PowerCard {...p('agent.power', true)} admin={admin} /> },
    { id: 'rdp', title: 'Windows RDP settings', visible: cap('rdp.status'), content: <RdpCard {...p('agent.system', true)} /> },
    { id: 'startup', title: 'Startup apps', visible: cap('startup.list'), content: <StartupCard {...p('agent.system', true)} /> },
    { id: 'message', title: 'Popup message', visible: show('agent.message') && cap('message.show'), content: <MessageCard {...p('agent.message')} /> },
    { id: 'watcher', title: 'Screenshot watcher', visible: show('agent.screenshot') && agent.os === 'windows' && cap('fs.list') && cap('screenshot'), content: <ScreenshotWatcherCard {...p('agent.screenshot')} /> },
    // Phase 2: system control (Windows)
    { id: 'firewall', title: 'Firewall', visible: cap('firewall.get'), content: <FirewallCard {...p('agent.system', true)} /> },
    { id: 'privacy', title: 'Privacy', visible: cap('privacy.get'), content: <PrivacyCard {...p('agent.system', true)} /> },
    { id: 'apps', title: 'Applications', fullWidth: true, visible: cap('apps.list'), content: <AppsCard {...p('agent.apps', true)} /> },
    { id: 'registry', title: 'Registry', fullWidth: true, visible: show('agent.system') && cap('registry.get'), content: <RegistryCard {...p('agent.system')} /> },
    // Phase 3: report/read
    { id: 'netscan', title: 'Network scan', fullWidth: true, visible: show('agent.network') && cap('net.scan'), content: <NetworkScanCard {...p('agent.network')} /> },
    { id: 'audit', title: 'Security audit', fullWidth: true, visible: show('agent.network') && cap('security.audit'), content: <SecurityAuditCard {...p('agent.network')} /> },
    // Terminal history (§16): admin only — not a grantable permission. The backend enforces it too.
    { id: 'history', title: 'Terminal history', fullWidth: true, visible: role === 'admin',
      content: <TerminalHistoryCard agent={agent} addAlert={addAlert} canAct={role === 'admin'} canRead={role === 'admin'} /> },
  ];

  return (
    <tr className="lp-agexp">
      <td colSpan={colSpan} className="px-2 py-2 align-top bg-gray-100 text-left">
        <ExpandedCards
          cards={cards}
          orderKey={AGENT_CARD_ORDER_KEY}
          label={`Details of agent ${agent.name || agent.hostname}`}
        />
      </td>
    </tr>
  );
};

export default AgentExpandedRow;
