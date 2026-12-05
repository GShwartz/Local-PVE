/**
 * Open a machine's remote desktop in a new tab (DesktopPage, see main.tsx):
 *   /?desktop=agent&agent=<id>&name=<name>
 *   /?desktop=vm&node=<node>&vmid=<vmid>&name=<name>
 * Like openProxmoxConsole, the tab reads the session from localStorage (same origin), so no ticket
 * goes into the URL. The pre-flight in that tab decides the route (agent tunnel, direct, console).
 */
export type OpenDesktopTarget =
  | { kind: 'agent'; agent_id: string; name?: string }
  | { kind: 'vm'; node: string; vmid: number; name?: string };

export const desktopUrl = (target: OpenDesktopTarget) => {
  const params = target.kind === 'agent'
    ? new URLSearchParams({ desktop: 'agent', agent: target.agent_id })
    : new URLSearchParams({ desktop: 'vm', node: target.node, vmid: String(target.vmid) });
  if (target.name) params.set('name', target.name);
  return `${window.location.origin}/?${params}`;
};

export function openDesktop(target: OpenDesktopTarget) {
  window.open(desktopUrl(target), '_blank', 'noopener');
}
