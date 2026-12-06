import { useId, useState } from 'react';
import {
  Archive, BadgeCheck, Boxes, Building2, ChevronDown, Cylinder, Database, Disc3, HardDrive, History, KeyRound,
  Network, PackageCheck, Server, ShieldCheck, type LucideIcon,
} from 'lucide-react';
import { sameView, setAdminView, setSelectedNode, useAdminView, useSelectedNode, type AdminView } from '../PveAdmin/adminNav';
import { useOverview } from '../PveAdmin/pveAdminApi';
import '../../CSS/pve-admin.css';

/*
 * The sidebar's Datacenter Management and PVE Management drop-downs (2026-12-06).
 * Site navigation, not an app menu: each group is a disclosure (button + aria-expanded + aria-controls, the
 * list toggled with `hidden`), items stay in the Tab order, the current one has aria-current="page".
 * One connection = one datacenter, so the Datacenter group names it. With several nodes a node picker sits at
 * the top of PVE Management and every node item follows it (instead of one long tree per node).
 */

type Nav = (page: 'pveadmin' | 'firewall') => void;

const OPEN_KEY = 'lpve-sidebar-groups';
const loadOpen = (): Record<string, boolean> => {
  try { return JSON.parse(localStorage.getItem(OPEN_KEY) || '{}') || {}; } catch { return {}; }
};

const useGroupOpen = (id: string, initial = true) => {
  const [open, setOpen] = useState(() => loadOpen()[id] ?? initial);
  const toggle = () => setOpen((o) => {
    const next = !o;
    try { localStorage.setItem(OPEN_KEY, JSON.stringify({ ...loadOpen(), [id]: next })); } catch { /* ignore */ }
    return next;
  });
  return [open, toggle] as const;
};

const Group = ({ id, label, icon: Icon, children }: { id: string; label: string; icon: LucideIcon; children: React.ReactNode }) => {
  const [open, toggle] = useGroupOpen(id);
  const listId = useId();
  return (
    <div>
      <button type="button" className="lp-sb-group-btn" aria-expanded={open} aria-controls={listId} onClick={toggle}>
        <span className="flex items-center gap-1.5"><Icon size={11} aria-hidden="true" />{label}</span>
        <ChevronDown size={12} aria-hidden="true" className={`transition-transform duration-300 ${open ? '' : '-rotate-90'}`} />
      </button>
      <div id={listId} hidden={!open} className="mt-1">{children}</div>
    </div>
  );
};

const Item = ({ label, icon: Icon, current, onClick, meta }: { label: string; icon: LucideIcon; current: boolean; onClick: () => void; meta?: string }) => (
  <li>
    <button type="button" className="lp-sb-item" aria-current={current ? 'page' : undefined} onClick={onClick}>
      <Icon size={15} strokeWidth={current ? 2.2 : 1.8} aria-hidden="true" />
      <span className="truncate">{label}</span>
      {meta && <span className="lp-sb-item-meta">{meta}</span>}
    </button>
  </li>
);

const STORAGE_TYPE: Record<string, string> = {
  dir: 'Directory', lvmthin: 'LVM-thin', lvm: 'LVM', zfspool: 'ZFS', nfs: 'NFS', cifs: 'SMB', pbs: 'PBS',
  rbd: 'Ceph RBD', cephfs: 'CephFS', iscsi: 'iSCSI', btrfs: 'Btrfs', esxi: 'ESXi',
};

const SidebarPveGroups = ({ activePage, onNavigate }: { activePage: string; onNavigate: Nav }) => {
  const view = useAdminView();
  const chosen = useSelectedNode();
  const overview = useOverview();
  const nodeSelectId = useId();
  const data = overview.data;
  const nodes = data?.nodes ?? [];
  const node = (chosen && nodes.some((n) => n.node === chosen) ? chosen : nodes[0]?.node) ?? null;
  const onAdmin = activePage === 'pveadmin';

  const open = (v: AdminView) => { setAdminView(v); onNavigate('pveadmin'); };
  const is = (v: AdminView) => onAdmin && sameView(view, v);

  const storages = node ? data?.storages?.[node] ?? [] : [];
  const zones = node ? data?.zones?.[node] ?? [{ zone: 'localnetwork' }] : [];
  const nodeItem = (area: AdminView['area'], extra: Partial<AdminView> = {}): AdminView => ({ area, node: node ?? undefined, ...extra });

  return (
    <>
      <Group id="dc" label="Datacenter Management" icon={Building2}>
        {data?.datacenter?.cluster && (
          <p className="lp-sb-sub" title="Cluster">{data.datacenter.name}</p>
        )}
        <ul className="space-y-0.5">
          <Item label="Storage" icon={Database} current={is({ area: 'dc-storage' })} onClick={() => open({ area: 'dc-storage' })} />
          <Item label="Backup" icon={Archive} current={is({ area: 'dc-backup' })} onClick={() => open({ area: 'dc-backup' })} />
          <Item label="ACME" icon={BadgeCheck} current={is({ area: 'dc-acme' })} onClick={() => open({ area: 'dc-acme' })} />
          <Item label="Permissions" icon={KeyRound} current={is({ area: 'dc-permissions' })}
                onClick={() => open({ area: 'dc-permissions', tab: view.area === 'dc-permissions' ? view.tab : undefined })} />
        </ul>
      </Group>

      <Group id="pve" label="PVE Management" icon={Server}>
        {nodes.length > 1 ? (
          <div className="lp-sb-node">
            <label htmlFor={nodeSelectId}>Node</label>
            <select
              id={nodeSelectId}
              value={node ?? ''}
              onChange={(e) => {
                setSelectedNode(e.target.value);
                // Stay on the same kind of page for the new node (a storage or zone it lacks falls back to Updates).
                if (onAdmin && view.area.startsWith('node-')) {
                  const n = e.target.value;
                  const has = view.area === 'node-storage' ? data?.storages?.[n]?.some((s) => s.storage === view.storage) : true;
                  setAdminView(has ? { ...view, node: n } : { area: 'node-updates', node: n });
                }
              }}
            >
              {nodes.map((n) => (
                <option key={n.node} value={n.node}>{n.node}{n.status && n.status !== 'online' ? ` (${n.status})` : ''}</option>
              ))}
            </select>
          </div>
        ) : node ? (
          <p className="lp-sb-sub normal-case tracking-normal font-medium">Node {node}</p>
        ) : null}
        <ul className="space-y-0.5">
          <Item label="Firewall" icon={ShieldCheck} current={activePage === 'firewall'} onClick={() => onNavigate('firewall')} />
          {node && (
            <>
              <Item label="Updates" icon={PackageCheck} current={is(nodeItem('node-updates'))} onClick={() => open(nodeItem('node-updates'))} />
              {zones.map((z) => (
                <Item
                  key={z.zone}
                  label={z.zone === 'localnetwork' ? 'Local network' : z.zone}
                  icon={Network}
                  meta={z.zone === 'localnetwork' ? undefined : 'zone'}
                  current={is(nodeItem('node-network', { zone: z.zone }))}
                  onClick={() => open(nodeItem('node-network', { zone: z.zone }))}
                />
              ))}
              {storages.map((s) => (
                <Item
                  key={s.storage}
                  label={s.storage}
                  icon={HardDrive}
                  meta={STORAGE_TYPE[s.type ?? ''] ?? s.type}
                  current={is(nodeItem('node-storage', { storage: s.storage }))}
                  onClick={() => open(nodeItem('node-storage', { storage: s.storage }))}
                />
              ))}
              <Item label="Disks" icon={Disc3} current={is(nodeItem('node-disks'))} onClick={() => open(nodeItem('node-disks'))} />
              <Item label="Ceph" icon={Cylinder} current={is(nodeItem('node-ceph'))} onClick={() => open(nodeItem('node-ceph'))} />
              <Item label="Task History" icon={History} current={is(nodeItem('node-tasks'))} onClick={() => open(nodeItem('node-tasks'))} />
            </>
          )}
        </ul>
        {overview.isError && <p className="lp-sb-sub normal-case tracking-normal text-red-600">Couldn't load the nodes</p>}
        {overview.isLoading && <p className="lp-sb-sub normal-case tracking-normal"><Boxes size={11} className="inline mr-1" aria-hidden="true" />Loading…</p>}
      </Group>
    </>
  );
};

export default SidebarPveGroups;
