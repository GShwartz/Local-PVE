import { useCallback, useState } from 'react';
import { useQuery, useQueryClient, type QueryKey } from '@tanstack/react-query';
import api from '../../../../api';
import { FirewallOverview, FirewallReferences } from '../../../../types';
import { errorMessage } from './firewallUtils';

export const firewallKey = (node: string, vmid: number) => ['firewall', node, vmid] as const;

/*
 * Proxmox firewall writes are synchronous (no UPID to poll). A control stays busy until the
 * write has returned AND the data has been refetched, so the spinner ends when the new state
 * is on screen, not when the HTTP call returns.
 *
 * `useFirewallRunner` is that logic for any firewall query (the VM card here, the datacenter /
 * node / security-group admin page); `label` names the firewall in alerts.
 */
export const useFirewallRunner = (
  key: QueryKey,
  label: string,
  addAlert: (msg: string, type: string) => void,
) => {
  const queryClient = useQueryClient();
  const keyJson = JSON.stringify(key);
  const [busy, setBusy] = useState<Set<string>>(new Set());
  const mark = (id: string, on: boolean) =>
    setBusy((prev) => {
      const next = new Set(prev);
      if (on) next.add(id); else next.delete(id);
      return next;
    });

  /**
   * Run one write. `id` names the busy control (e.g. 'options', 'rule-3', 'nic-net0').
   * Resolves true on success; on failure shows the error (a 409 means someone else changed
   * the firewall: the data is reloaded) and resolves false. `onError` receives other errors
   * instead of the navbar alert (the rule form shows them inline).
   */
  const run = useCallback(
    async (
      id: string,
      write: () => Promise<unknown>,
      success?: string,
      onError?: (message: string) => void,
    ): Promise<boolean> => {
      mark(id, true);
      try {
        await write();
        await queryClient.refetchQueries({ queryKey: key, exact: true });
        if (success) addAlert(success, 'success');
        return true;
      } catch (err: any) {
        if (err?.response?.status === 409) {
          addAlert(`${label} firewall was changed elsewhere; reloaded. Try again.`, 'warning');
          await queryClient.refetchQueries({ queryKey: key, exact: true });
        } else if (onError) {
          onError(errorMessage(err));
        } else {
          addAlert(`${label} firewall: ${errorMessage(err)}`, 'error');
        }
        return false;
      } finally {
        mark(id, false);
      }
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [keyJson, label, addAlert, queryClient],
  );

  return { busy, run };
};

export const useFirewall = (
  node: string,
  vmid: number,
  addAlert: (msg: string, type: string) => void,
) => {
  const key = firewallKey(node, vmid);

  const overview = useQuery({
    queryKey: key,
    queryFn: async () => (await api.get<FirewallOverview>(`/vm/${node}/qemu/${vmid}/firewall`)).data,
  });

  const refs = useQuery({
    queryKey: ['firewall-refs', node, vmid],
    queryFn: async () => (await api.get<FirewallReferences>(`/vm/${node}/qemu/${vmid}/firewall/references`)).data,
    staleTime: 5 * 60_000,
  });

  const { busy, run } = useFirewallRunner(key, `VM ${vmid}`, addAlert);
  return { overview, refs, busy, run };
};
