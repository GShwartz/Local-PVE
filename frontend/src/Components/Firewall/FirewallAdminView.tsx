import { useEffect, useId, useRef, useState } from 'react';
import { Server, ShieldCheck, Users } from 'lucide-react';
import { useQuery } from '@tanstack/react-query';
import api from '../../api';
import { FirewallReferences, FirewallScopeData } from '../../types';
import HostFirewallPanel, { scopeKey } from './HostFirewallPanel';
import SecurityGroupsPanel from './SecurityGroupsPanel';
import { useAccess } from '../../access';
import ReadOnlyNote from '../common/ReadOnlyNote';

const supportsFocusgroup = typeof HTMLElement !== 'undefined' && 'focusGroup' in HTMLElement.prototype;

type Tab = { id: string; label: string; icon: typeof Server };

/*
 * The datacenter firewall, the security groups and each node's firewall, one tab each. Every role may open it;
 * only admins change anything (the backend refuses other roles, and Proxmox needs Sys.Audit just to read it,
 * so an account without it sees the privilege note).
 *
 * Tabs: focusgroup="tablist" gives arrow keys natively; elsewhere a roving tabindex with a
 * keydown handler does. A tab is selected on activation (click, Enter, Space), not on focus,
 * because each panel loads from Proxmox when shown. The tablist scrolls sideways when the
 * tabs don't fit.
 */
const FirewallAdminView = ({ addAlert }: { addAlert: (msg: string, type: string) => void }) => {
  const id = useId();
  const { isAdmin } = useAccess();
  const [tab, setTab] = useState('dc');
  const tabRefs = useRef(new Map<string, HTMLButtonElement>());

  const cluster = useQuery({
    queryKey: scopeKey('cluster'),
    queryFn: async () => (await api.get<FirewallScopeData>('/firewall/scope/cluster')).data,
    retry: (n, err: any) => err?.response?.status !== 403 && n < 2,
  });
  const nodes = useQuery({
    queryKey: ['fw-admin-nodes'],
    queryFn: async () => (await api.get<{ node: string; status?: string }[]>('/firewall/nodes')).data,
    staleTime: 5 * 60_000,
  });
  const refs = useQuery({
    queryKey: ['fw-admin-refs'],
    queryFn: async () => (await api.get<FirewallReferences>('/firewall/references')).data,
    staleTime: 5 * 60_000,
  });

  const tabs: Tab[] = [
    { id: 'dc', label: 'Datacenter', icon: ShieldCheck },
    { id: 'groups', label: 'Security groups', icon: Users },
    ...(nodes.data ?? []).map((n) => ({ id: `node:${n.node}`, label: n.node, icon: Server })),
  ];
  const selected = tabs.find((t) => t.id === tab) ?? tabs[0];
  const tabId = (t: Tab) => `${id}-tab-${t.id}`;
  const dcOpts = cluster.data?.options;
  const datacenterOn = cluster.data ? Number(dcOpts?.enable ?? 0) > 0 : cluster.error ? null : undefined;

  useEffect(() => {
    tabRefs.current.get(selected.id)?.scrollIntoView({ block: 'nearest', inline: 'nearest', container: 'nearest' } as ScrollIntoViewOptions);
  }, [selected.id]);

  // Arrow keys between tabs when focusgroup is not native (focus moves; Enter/Space selects).
  const onKeyDown = (e: React.KeyboardEvent) => {
    if (supportsFocusgroup || !['ArrowRight', 'ArrowLeft', 'Home', 'End'].includes(e.key)) return;
    const ids = tabs.map((t) => t.id);
    const at = ids.indexOf((document.activeElement as HTMLElement)?.dataset.tab ?? selected.id);
    const next = e.key === 'Home' ? 0 : e.key === 'End' ? ids.length - 1
      : (at + (e.key === 'ArrowRight' ? 1 : -1) + ids.length) % ids.length;
    e.preventDefault();
    tabRefs.current.get(ids[next])?.focus();
  };

  const groupProps: Record<string, unknown> = supportsFocusgroup
    ? { focusgroup: 'tablist nomemory' }
    : { focusgroup: 'tablist nomemory', role: 'tablist' };

  return (
    <div className="animate-fade-in-up space-y-5 text-left">
      <div>
        <h2 className="text-xl font-bold text-gray-900">Firewall</h2>
        <p className="text-sm text-gray-500 mt-0.5">
          Datacenter, security-group and node firewalls. Each VM's own firewall is in its row on the dashboard.
        </p>
      </div>
      {!isAdmin && <ReadOnlyNote>Read-only: only an administrator changes the datacenter, node and group firewalls.</ReadOnlyNote>}

      <div className="rounded-xl border border-gray-200 bg-white shadow-sm">
        <div className="lp-tabs border-b border-gray-200 px-3" aria-label="Firewall level" onKeyDown={onKeyDown} {...groupProps}>
          {tabs.map((t) => {
            const active = t.id === selected.id;
            const Icon = t.icon;
            return (
              <button
                key={t.id}
                ref={(el) => { if (el) tabRefs.current.set(t.id, el); else tabRefs.current.delete(t.id); }}
                type="button"
                id={tabId(t)}
                data-tab={t.id}
                {...(supportsFocusgroup ? {} : { role: 'tab', tabIndex: active ? 0 : -1 })}
                {...(active ? { focusgroupstart: '' } : {})}
                aria-selected={active}
                onClick={() => setTab(t.id)}
              >
                <Icon size={15} aria-hidden="true" />
                {t.id.startsWith('node:') && <span className="sr-only">Node </span>}
                {t.label}
              </button>
            );
          })}
        </div>
        {nodes.error && (
          <p className="px-5 pt-3 text-xs text-red-600">Couldn't list the nodes: {(nodes.error as any)?.response?.data?.detail || (nodes.error as Error).message}</p>
        )}

        <div role="tabpanel" aria-labelledby={tabId(selected)} className="p-5">
          {selected.id === 'dc' && (
            <HostFirewallPanel scope="cluster" refs={refs.data} addAlert={addAlert} />
          )}
          {selected.id === 'groups' && (
            <SecurityGroupsPanel cluster={cluster.data} clusterError={cluster.error} refs={refs.data} addAlert={addAlert} />
          )}
          {selected.id.startsWith('node:') && (
            <HostFirewallPanel
              key={selected.id}
              scope="node"
              name={selected.id.slice(5)}
              refs={refs.data}
              addAlert={addAlert}
              datacenterOn={datacenterOn}
            />
          )}
        </div>
      </div>
    </div>
  );
};

export default FirewallAdminView;
