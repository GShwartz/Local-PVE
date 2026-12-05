import { useState } from 'react';
import { ArrowUpCircle, Pencil, Power, Trash2 } from 'lucide-react';
import { useQueryClient } from '@tanstack/react-query';
import { agentsKey } from '../agentsApi';
import { formatDateTime, formatRelative } from '../agentUtils';
import { jobStateError, useAgentJob } from '../useAgentJob';
import type { useAgentAdmin } from '../useAgentAdmin';
import { CardButton, CardHead, ErrorNote, InfoLine, Spinner, type AgentCardProps } from './common';

/*
 * The agent itself: version, connection, capabilities; for admins update, rename, disable/enable
 * and remove. `agent.update` takes no params from the UI: the backend fills in its package's
 * url, sha256 and version (the UI can't read GET /agents/package/info, which is agent-only).
 */
const AgentInfoCard = ({ agent, isAdmin, addAlert, admin }: AgentCardProps & { admin: ReturnType<typeof useAgentAdmin> }) => {
  const queryClient = useQueryClient();
  const update = useAgentJob<{ restarting: boolean }>(agent.id);
  const [showCaps, setShowCaps] = useState(false);
  const titleId = `ag-agent-${agent.id}`;
  const canUpdate = isAdmin && agent.online && agent.capabilities.includes('agent.update');
  const err = jobStateError(update.state);

  const runUpdate = async () => {
    const final = await update.start('agent.update', {}, { waitS: 25, streamOutput: false });
    if (final.phase === 'ok') {
      addAlert(`${agent.name} is updating and will reconnect shortly.`, 'info');
      void queryClient.refetchQueries({ queryKey: agentsKey, exact: true });
    }
  };

  return (
    <section aria-labelledby={titleId} className="w-full text-left">
      <CardHead id={titleId} title="Agent"
        badge={!agent.enabled && <span className="px-2 py-0.5 rounded-full text-xs font-semibold bg-amber-100 text-amber-800">Disabled</span>} />
      <dl className="lp-ag-info">
        <InfoLine label="Version"><span className="font-mono">{agent.agent_version || '—'}</span></InfoLine>
        <InfoLine label="Installed as">{agent.packaging === 'exe' ? 'lpve-agent.exe' : 'Python package'}</InfoLine>
        <InfoLine label="Status">{agent.online ? 'Online' : 'Offline'}{!agent.enabled ? ', disabled' : ''}</InfoLine>
        {agent.online
          ? <InfoLine label="Connected since">{formatDateTime(agent.connected_since)}</InfoLine>
          : <InfoLine label="Last seen"><span title={formatDateTime(agent.last_seen)}>{formatRelative(agent.last_seen)}</span></InfoLine>}
        <InfoLine label="Agent ID"><code className="text-[11px] break-all">{agent.id}</code></InfoLine>
        <InfoLine label="Linked VM">{agent.vm ? `${agent.vm.vmid} ${agent.vm.name} (${agent.vm.node})` : <span className="text-gray-500">None (no MAC match)</span>}</InfoLine>
        <InfoLine label="Capabilities">
          <button type="button" className="text-xs font-semibold text-blue-700 hover:underline" aria-expanded={showCaps}
            onClick={() => setShowCaps((v) => !v)}>
            {agent.capabilities.length} actions {showCaps ? '(hide)' : '(show)'}
          </button>
        </InfoLine>
      </dl>
      {showCaps && (
        <ul className="flex flex-wrap gap-1 mt-2" aria-label="Capabilities">
          {agent.capabilities.map((c) => (
            <li key={c} className="px-1.5 py-0.5 rounded bg-gray-100 border border-gray-200 font-mono text-[11px] text-gray-700">{c}</li>
          ))}
        </ul>
      )}

      {isAdmin && (
        <div className="flex flex-wrap gap-2 mt-4">
          <CardButton onClick={() => void runUpdate()} disabled={!canUpdate || update.running} busy={update.running}
            title={agent.online ? 'Install the backend\'s agent package if it is newer' : 'Needs the agent online'}>
            {!update.running && <ArrowUpCircle size={13} aria-hidden="true" />} Update
          </CardButton>
          <CardButton tone="gray" onClick={() => admin.openRename(agent)} busy={admin.busy.has(`rename-${agent.id}`)}
            disabled={admin.busy.has(`rename-${agent.id}`)}>
            <Pencil size={13} aria-hidden="true" /> Rename
          </CardButton>
          <CardButton tone="gray" onClick={() => admin.toggleEnabled(agent)} busy={admin.busy.has(`enable-${agent.id}`)}
            disabled={admin.busy.has(`enable-${agent.id}`)}>
            <Power size={13} aria-hidden="true" /> {agent.enabled ? 'Disable' : 'Enable'}
          </CardButton>
          <CardButton tone="red" onClick={() => admin.openRemove(agent)} busy={admin.busy.has(`remove-${agent.id}`)}
            disabled={admin.busy.has(`remove-${agent.id}`)}>
            <Trash2 size={13} aria-hidden="true" /> Remove
          </CardButton>
        </div>
      )}
      <div role="status" className="mt-2 text-xs">
        {update.running && <span className="flex items-center gap-2 text-gray-600"><Spinner /> Updating the agent…</span>}
        {update.state.phase === 'ok' && <span className="text-emerald-700">Update installed; the agent is restarting.</span>}
      </div>
      {err && <div className="mt-2"><ErrorNote>Update failed: {err}</ErrorNote></div>}
    </section>
  );
};

export default AgentInfoCard;
