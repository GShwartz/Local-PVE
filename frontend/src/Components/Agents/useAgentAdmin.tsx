import { useState, type ReactNode } from 'react';
import { FiPower, FiRotateCw } from 'react-icons/fi';
import ConfirmActionDialog from '../TableComponents/ActionButtons/ConfirmActionDialog';
import { RemoveAgentDialog, RenameAgentDialog } from './AgentDialogs';
import {
  agentKey, deleteAgent, patchAgent, runActionResult, type Agent,
} from './agentsApi';
import { agentLabel } from './agentUtils';
import { useAgentRunner } from './useAgentJob';

/*
 * Rename, enable/disable, remove and reboot an agent, with their dialogs. Shared by the agents
 * table's row menu, the Agent and Power cards and the admin Agents page. Render `dialogs`.
 * Busy ids: `rename-<id>`, `enable-<id>`, `remove-<id>`, `reboot-<id>`.
 */
export const useAgentAdmin = (addAlert: (msg: string, type: string) => void) => {
  const { busy, run } = useAgentRunner(addAlert);
  const [rename, setRename] = useState<Agent | null>(null);
  const [remove, setRemove] = useState<Agent | null>(null);
  const [confirm, setConfirm] = useState<{ agent: Agent; kind: 'disable' | 'reboot'; delay?: number } | null>(null);

  const doRename = (a: Agent, name: string) =>
    run(`rename-${a.id}`, () => patchAgent(a.id, { name }), {
      refetch: [agentKey(a.id)], success: `Agent renamed to ${name}`,
    });

  const doEnable = (a: Agent, enabled: boolean) =>
    run(`enable-${a.id}`, () => patchAgent(a.id, { enabled }), {
      refetch: [agentKey(a.id)], success: `${agentLabel(a)} ${enabled ? 'enabled' : 'disabled'}`,
    });

  const doRemove = (a: Agent) =>
    run(`remove-${a.id}`, () => deleteAgent(a.id), { success: `Agent ${agentLabel(a)} removed` });

  const doReboot = (a: Agent, delay = 5) =>
    run(`reboot-${a.id}`, () => runActionResult<{ scheduled: boolean; delay_s: number }>(a.id, 'power.reboot', { delay_s: delay }, { waitS: 15 }), {
      success: `Reboot of ${agentLabel(a)} scheduled in ${delay} s`,
    });

  /** Enabling is immediate; disabling asks first (it drops the agent's connection). */
  const toggleEnabled = (a: Agent) => {
    if (a.enabled) setConfirm({ agent: a, kind: 'disable' });
    else void doEnable(a, true);
  };

  const dialogs: ReactNode = (
    <>
      {rename && (
        <RenameAgentDialog
          current={rename.name || rename.hostname}
          onSave={(name) => { const a = rename; setRename(null); void doRename(a, name); }}
          onCancel={() => setRename(null)}
        />
      )}
      {remove && (
        <RemoveAgentDialog
          name={agentLabel(remove)}
          onConfirm={() => { const a = remove; setRemove(null); void doRemove(a); }}
          onCancel={() => setRemove(null)}
        />
      )}
      {confirm?.kind === 'disable' && (
        <ConfirmActionDialog
          title={`Disable ${agentLabel(confirm.agent)}?`}
          message="Its connection is closed and it can't reconnect or run actions until you enable it again. Nothing on the machine changes."
          confirmLabel="Disable"
          icon={FiPower}
          tone="warning"
          onConfirm={() => { const a = confirm.agent; setConfirm(null); void doEnable(a, false); }}
          onCancel={() => setConfirm(null)}
        />
      )}
      {confirm?.kind === 'reboot' && (
        <ConfirmActionDialog
          title={`Reboot ${agentLabel(confirm.agent)}?`}
          message={`The machine restarts in ${confirm.delay ?? 5} s. Unsaved work of anyone signed in on it is lost, and the agent is offline until the machine is back up.`}
          confirmLabel="Reboot"
          icon={FiRotateCw}
          tone="danger"
          onConfirm={() => { const { agent, delay } = confirm; setConfirm(null); void doReboot(agent, delay); }}
          onCancel={() => setConfirm(null)}
        />
      )}
    </>
  );

  return {
    busy,
    openRename: (a: Agent) => setRename(a),
    openRemove: (a: Agent) => setRemove(a),
    askReboot: (a: Agent, delay = 5) => setConfirm({ agent: a, kind: 'reboot', delay }),
    toggleEnabled,
    dialogs,
  };
};
