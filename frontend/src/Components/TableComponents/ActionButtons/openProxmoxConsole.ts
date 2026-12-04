/**
 * Open the VM's console in a new tab: the app's own noVNC page (src/Components/Console/ConsolePage).
 * It reads the session from localStorage (same origin), so no ticket goes into the URL.
 *
 * (This used to send the tab to Proxmox's own noVNC page, which needs a Proxmox login cookie
 * in the browser and showed "401: No ticket" without one.)
 */
export function openProxmoxConsole(node: string, vmid: number, vmName?: string) {
  const params = new URLSearchParams({ console: String(vmid), node });
  if (vmName) params.set('name', vmName);
  window.open(`${window.location.origin}/?${params}`, `lpve-console-${node}-${vmid}`);
}
