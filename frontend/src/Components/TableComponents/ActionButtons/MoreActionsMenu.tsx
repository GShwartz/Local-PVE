import { MonitorSmartphone, MoreVertical, SquareTerminal, Trash2 } from 'lucide-react';
import PopupMenu, { type PopupMenuItem } from './PopupMenu';
import RemoveConfirmModal from './RemoveConfirmModal';
import type { VM } from '../../../types';
import { openSshTerminal } from '../../Terminal/terminalStore';
import { vmIpv4s } from '../../Terminal/sshProtocol';
import { openDesktop } from '../../Desktop/openDesktop';
import { openProxmoxConsole } from './openProxmoxConsole';
import { useAccess } from '../../../access';

/**
 * "⋮" overflow menu at the end of a VM's action row: Remote SSH (Linux) or Remote Desktop
 * (Windows: docs/REMOTE_DESKTOP_DESIGN.md §16.6.8), then Remove. Each item follows its permission
 * (src/access.ts: vm.ssh, vm.desktop, vm.delete); Remove stays listed, disabled with the reason.
 * Remote Desktop on a running VM opens the desktop tab (its pre-flight picks the agent tunnel, the
 * direct LAN path or the console fallback); on a stopped or paused VM it opens the console directly.
 */

interface MoreActionsMenuProps {
  vm: Pick<VM, 'vmid' | 'name' | 'os' | 'status' | 'qmpstatus' | 'ip_address'>;
  node: string;
  vmName: string;
  canRemove: boolean;
  /** Why Remove is unavailable, shown under the item when it is disabled. */
  removeHint?: string;
  onRemoveConfirm: () => void;
  showRemoveConfirm: boolean;
  setShowRemoveConfirm: (open: boolean) => void;
}

const MoreActionsMenu = ({
  vm, node, vmName, canRemove, removeHint, onRemoveConfirm, showRemoveConfirm, setShowRemoveConfirm,
}: MoreActionsMenuProps) => {
  const { can } = useAccess();
  // A paused VM still reports status "running"; the pause is in qmpstatus.
  const running = vm.status === 'running' && (vm.qmpstatus ?? 'running') === 'running';
  const paused = vm.status === 'running' && !running;

  const remote: PopupMenuItem[] = [];
  if (vm.os === 'Linux' && can('vm.ssh')) {
    remote.push({
      key: 'ssh',
      label: 'Remote SSH',
      icon: SquareTerminal,
      disabled: !running,
      hint: paused ? 'Resume the VM first' : 'Start the VM first',
      onSelect: () => openSshTerminal({ node, vmid: vm.vmid, name: vm.name, ips: vmIpv4s(vm.ip_address) }),
    });
  } else if (vm.os === 'Windows' && (running ? can('vm.desktop') : can('vm.console'))) {
    remote.push(running ? {
      key: 'rdp',
      label: 'Remote Desktop',
      icon: MonitorSmartphone,
      title: 'Open a remote desktop in a new tab',
      onSelect: () => openDesktop({ kind: 'vm', node, vmid: vm.vmid, name: vm.name }),
    } : {
      key: 'rdp',
      label: 'Remote Desktop',
      icon: MonitorSmartphone,
      // PopupMenu shows hints under disabled items only, so this one is the tooltip.
      title: 'VM is not running: opens the console',
      onSelect: () => openProxmoxConsole(node, vm.vmid, vm.name),
    });
  }

  return (
    <PopupMenu
      // `width: auto` overrides the button group's `width: 100%`, which would otherwise
      // become this fixed-size slot's flex basis.
      wrapperStyle={{ flex: '0 0 auto', width: 'auto' }}
      triggerLabel={`More actions for ${vmName}`}
      triggerTitle="More actions"
      triggerStyle={{ height: '30px', width: '30px' }}
      triggerClassName="inline-flex items-center justify-center rounded-md border border-gray-300 bg-gray-100 text-gray-700
                        shadow-sm transition-colors hover:bg-gray-200 hover:text-gray-900
                        aria-expanded:bg-gray-200 aria-expanded:text-gray-900 aria-expanded:border-gray-400
                        focus:outline-none focus-visible:ring-2 focus-visible:ring-blue-500"
      items={[...remote, {
        key: 'remove',
        label: 'Remove VM',
        icon: Trash2,
        tone: 'danger',
        disabled: !canRemove || !can('vm.delete'),
        hint: !can('vm.delete') ? "You don't have the Remove VMs permission" : removeHint,
        onSelect: () => setShowRemoveConfirm(true),
      }]}
      after={showRemoveConfirm && (
        <RemoveConfirmModal
          vmName={vmName}
          onConfirm={() => { setShowRemoveConfirm(false); onRemoveConfirm(); }}
          onCancel={() => setShowRemoveConfirm(false)}
        />
      )}
    >
      <MoreVertical size={16} aria-hidden="true" />
    </PopupMenu>
  );
};

export default MoreActionsMenu;
