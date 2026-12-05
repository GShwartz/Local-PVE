import ExpandedCards, { type ExpandedCard } from '../TableComponents/ExpandedRow/Cards/ExpandedCards';
import type { Agent } from './agentsApi';
import { hasCap } from './agentUtils';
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
import PowerCard from './cards/PowerCard';
import AgentInfoCard from './cards/AgentInfoCard';

export const AGENT_CARD_ORDER_KEY = 'agent-card-order';

/*
 * The agent row's cards, through the shared ExpandedCards (drag / menu re-ordering, first-line
 * height) with their own saved order. A card shows only when the agent's capabilities support
 * it. Cards that run actions are admin-only (actions are admin-only on the backend); other roles
 * see System info (from the last hello) and Agent.
 */
const AgentExpandedRow = ({
  agent, isAdmin, addAlert, admin, colSpan,
}: {
  agent: Agent;
  isAdmin: boolean;
  addAlert: (msg: string, type: string) => void;
  admin: ReturnType<typeof useAgentAdmin>;
  colSpan: number;
}) => {
  const p = { agent, isAdmin, addAlert };
  const cap = (a: string) => hasCap(agent, a);

  // Default order (the user's choice, 2026-12-05): System info, Agent, Screenshot, Windows Update (macOS: Software
  // Update), Command shell, Run a script, Files, Processes, Power, RDP, Startup, Popup, Watcher, then the Windows
  // system and report cards.
  // The user's order is saved under AGENT_CARD_ORDER_KEY; ids missing from it join at their default position.
  // New cards need a new id.
  const cards: ExpandedCard[] = [
    { id: 'sysinfo', title: 'System info', content: <SystemInfoCard {...p} /> },
    { id: 'agent', title: 'Agent', content: <AgentInfoCard {...p} admin={admin} /> },
    { id: 'screenshot', title: 'Screenshot', visible: isAdmin && cap('screenshot'), content: <ScreenshotCard {...p} /> },
    { id: 'winupdate', title: 'Windows Update', visible: isAdmin && cap('winupdate.status'), content: <WinUpdateCard {...p} /> },
    { id: 'softwareupdate', title: 'Software Update', visible: isAdmin && cap('softwareupdate.list'), content: <SoftwareUpdateCard {...p} /> },
    { id: 'shell', title: 'Command shell', fullWidth: true, visible: isAdmin && cap('shell.run'), content: <ShellCard {...p} /> },
    { id: 'scripts', title: 'Run a script', fullWidth: true, visible: isAdmin && cap('script.run'), content: <ScriptCard {...p} /> },
    { id: 'files', title: 'Files', fullWidth: true, visible: isAdmin && cap('fs.list'), content: <FilesCard {...p} /> },
    { id: 'processes', title: 'Processes', fullWidth: true, visible: isAdmin && cap('processes.list'), content: <ProcessesCard {...p} /> },
    { id: 'power', title: 'Power', visible: isAdmin && cap('power.reboot'), content: <PowerCard {...p} admin={admin} /> },
    { id: 'rdp', title: 'Windows RDP settings', visible: isAdmin && cap('rdp.status'), content: <RdpCard {...p} /> },
    { id: 'startup', title: 'Startup apps', visible: isAdmin && cap('startup.list'), content: <StartupCard {...p} /> },
    { id: 'message', title: 'Popup message', visible: isAdmin && cap('message.show'), content: <MessageCard {...p} /> },
    { id: 'watcher', title: 'Screenshot watcher', visible: isAdmin && agent.os === 'windows' && cap('fs.list') && cap('screenshot'), content: <ScreenshotWatcherCard {...p} /> },
    // Phase 2: system control (Windows)
    { id: 'firewall', title: 'Firewall', visible: isAdmin && cap('firewall.get'), content: <FirewallCard {...p} /> },
    { id: 'privacy', title: 'Privacy', visible: isAdmin && cap('privacy.get'), content: <PrivacyCard {...p} /> },
    { id: 'apps', title: 'Applications', fullWidth: true, visible: isAdmin && cap('apps.list'), content: <AppsCard {...p} /> },
    { id: 'registry', title: 'Registry', fullWidth: true, visible: isAdmin && cap('registry.get'), content: <RegistryCard {...p} /> },
    // Phase 3: report/read
    { id: 'netscan', title: 'Network scan', fullWidth: true, visible: isAdmin && cap('net.scan'), content: <NetworkScanCard {...p} /> },
    { id: 'audit', title: 'Security audit', fullWidth: true, visible: isAdmin && cap('security.audit'), content: <SecurityAuditCard {...p} /> },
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
