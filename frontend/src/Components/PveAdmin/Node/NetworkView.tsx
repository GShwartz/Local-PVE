import { useState } from 'react';
import { Cable, Network, Pencil, Plus, RotateCcw, Trash2, Zap } from 'lucide-react';
import { FiAlertTriangle } from 'react-icons/fi';
import {
  AdminPage, Btn, DataTable, Empty, KeyValues, LoadError, Loading, Note, Pill, RefreshButton, Section, useConfirm, type Column,
} from '../ui';
import type { AdminView } from '../adminNav';
import { usePveAction, type AddAlert } from '../pveAdminApi';
import { useAccess } from '../../../access';
import { LOCAL_ZONE, netApi, netKey, useNetwork, type NetBridge, type NetIface, type NetOverview } from './network/networkApi';
import IfaceDialog from './network/IfaceDialog';
import AclSection from './network/AclSection';
import '../../../CSS/pve-network.css';

/*
 * PVE Management → Local network (2026-12-06): the node's SDN zone `localnetwork` (Proxmox's tree shows it as
 * "localnetwork (<node>)") or a real SDN zone. Summary, pending changes (Apply / Revert), bridges with the guests
 * plugged in right now, the node's other interfaces (ports to pick, VLANs to add), and the zone's permissions.
 * Interface changes are pending in Proxmox until applied; writes are admin-only and need Sys.Modify on the node.
 */

type Dialog = null | { kind: 'create'; type: 'bridge' | 'vlan' } | { kind: 'edit'; iface: NetIface };

const yesNo = (v: boolean) => (v ? 'Yes' : 'No');

const DiffView = ({ diff }: { diff: string }) => (
  <pre className="lp-pa-log lp-pnet-diff" aria-label="Pending changes to /etc/network/interfaces">
    {diff.split('\n').map((l, i) => {
      const cls = l.startsWith('+++') || l.startsWith('---') ? 'lp-pnet-diff-file' : l.startsWith('+') ? 'lp-pnet-diff-add' : l.startsWith('-') ? 'lp-pnet-diff-del' : l.startsWith('@@') ? 'lp-pnet-diff-hunk' : '';
      return <span key={i} className={cls}>{l}{'\n'}</span>;
    })}
  </pre>
);

const NetworkView = ({ view, addAlert }: { view: AdminView; addAlert: AddAlert }) => {
  const node = view.node as string;
  const zone = view.zone || LOCAL_ZONE;
  const local = zone === LOCAL_ZONE;
  const { isAdmin } = useAccess();
  const q = useNetwork(node, zone);
  const { run, busy, anyBusy } = usePveAction(addAlert);
  const [confirmDialog, confirm] = useConfirm();
  const [dialog, setDialog] = useState<Dialog>(null);

  const data = q.data;
  const canNet = isAdmin && !!data?.can.modify_network;
  const netOff = !isAdmin ? 'Only an administrator can change the network' : data && !data.can.modify_network ? 'Your Proxmox account lacks Sys.Modify on this node' : undefined;
  const title = local ? 'Local network' : `Zone ${zone}`;

  const remove = async (i: NetIface) => {
    const ok = await confirm({
      title: `Remove ${i.iface}?`,
      message: (
        <>
          <p><strong>{i.iface}</strong> ({i.type === 'vlan' ? 'VLAN' : 'bridge'}) is removed from the pending configuration of node {node}.</p>
          <p className="mt-2">Guests whose network card uses it lose their network after you apply. Nothing changes until then.</p>
        </>
      ),
      confirmLabel: `Remove ${i.iface}`,
    });
    if (!ok) return;
    await run(`rm:${i.iface}`, () => netApi.remove(node, i.iface), {
      success: `Removed ${i.iface} (pending until you apply)`, failure: `Could not remove ${i.iface}`, invalidate: [netKey(node, zone)],
    });
  };

  const apply = async (d: NetOverview) => {
    const ok = await confirm({
      title: 'Apply the network configuration?',
      message: (
        <>
          <p>Node {node} reloads its network ({d.pending.ifaces.length ? d.pending.ifaces.join(', ') : 'all interfaces'}).</p>
          <p className="mt-2">A wrong address, gateway or bridge port can cut the node, and this app, off the network. Check the changes first.</p>
        </>
      ),
      confirmLabel: 'Apply configuration',
      tone: 'warning',
      icon: FiAlertTriangle,
    });
    if (!ok) return;
    await run('apply', () => netApi.apply(node), {
      node, success: `Applied the network configuration on ${node}`, failure: 'Could not apply the network configuration', invalidate: [netKey(node, zone)],
    });
  };

  const revert = async () => {
    const ok = await confirm({
      title: 'Revert the pending changes?',
      message: <p>Every network change on node {node} that wasn't applied yet is thrown away. The live network stays as it is.</p>,
      confirmLabel: 'Revert changes',
    });
    if (!ok) return;
    await run('revert', () => netApi.revert(node), {
      success: `Reverted the pending network changes on ${node}`, failure: 'Could not revert', invalidate: [netKey(node, zone)],
    });
  };

  const rowActions = (i: NetIface) => (i.editable && local ? (
    <>
      <Btn icon={Pencil} size="sm" tone="ghost" disabled={!canNet || anyBusy} title={netOff ?? `Edit ${i.iface}`}
           aria-label={`Edit ${i.iface}`} onClick={() => setDialog({ kind: 'edit', iface: i })}>Edit</Btn>
      <Btn icon={Trash2} size="sm" tone="ghost" busy={busy(`rm:${i.iface}`)}
           disabled={!canNet || !!i.gateway || !!i.gateway6 || (anyBusy && !busy(`rm:${i.iface}`))}
           title={netOff ?? (i.gateway || i.gateway6 ? `${i.iface} carries the default gateway; it can't be removed here` : `Remove ${i.iface}`)}
           aria-label={`Remove ${i.iface}`} onClick={() => void remove(i)}>Remove</Btn>
    </>
  ) : null);

  const nameCell = (i: NetIface) => (
    <span className="lp-pnet-name">
      <span>{i.iface}</span>
      {i.pending && <Pill tone="amber" title="Changed; not applied yet">pending</Pill>}
      {i.altnames.length > 0 && <span className="lp-pnet-alt">{i.altnames.join(', ')}</span>}
    </span>
  );

  const bridgeCols: Column<NetBridge>[] = [
    { key: 'iface', label: 'Bridge', render: nameCell },
    { key: 'ports', label: 'Ports', render: (b) => (b.ports.length ? b.ports.join(', ') : <span className="text-gray-400">none (internal)</span>) },
    { key: 'cidr', label: 'IPv4 / CIDR', render: (b) => b.cidr || '—' },
    { key: 'gateway', label: 'Gateway', render: (b) => b.gateway || '—' },
    { key: 'ipv6', label: 'IPv6', render: (b) => (b.cidr6 ? `${b.cidr6}${b.gateway6 ? ` via ${b.gateway6}` : ''}` : '—') },
    { key: 'vlan_aware', label: 'VLAN aware', render: (b) => (b.vlan_aware ? `Yes${b.vids ? ` (${b.vids})` : ''}` : 'No') },
    { key: 'autostart', label: 'Autostart', render: (b) => yesNo(b.autostart) },
    { key: 'active', label: 'Active', render: (b) => (b.active ? <Pill tone="green">Active</Pill> : <Pill tone="gray">Inactive</Pill>) },
    {
      key: 'guests', label: 'Guests now', render: (b) => (b.guests.length
        ? <span className="lp-pnet-guests">{b.guests.map((g) => <Pill key={g.port} tone="blue" title={g.port}>{`${g.vmid}${g.index != null ? ` · net${g.index}` : ''}`}</Pill>)}</span>
        : '—'),
    },
    { key: 'comments', label: 'Comment', render: (b) => b.comments || '—' },
  ];

  const others = (data?.interfaces ?? []).filter((i) => i.type !== 'bridge' && i.type !== 'OVSBridge');
  const usedBy = (name: string) => (data?.interfaces ?? []).find((b) => (b.type === 'bridge' || b.type === 'OVSBridge') && b.ports.includes(name))?.iface;
  const ifaceCols: Column<NetIface>[] = [
    { key: 'iface', label: 'Interface', render: nameCell },
    { key: 'type', label: 'Type', render: (i) => (i.type === 'eth' ? 'Network card' : i.type === 'vlan' ? `VLAN${i.vlan_id != null ? ` ${i.vlan_id}` : ''}${i.vlan_raw_device ? ` on ${i.vlan_raw_device}` : ''}` : i.type) },
    { key: 'active', label: 'Active', render: (i) => (i.active ? <Pill tone="green">Active</Pill> : <Pill tone="gray">Inactive</Pill>) },
    { key: 'usedby', label: 'Port of', render: (i) => usedBy(i.iface) ?? <span className="text-gray-400">free</span> },
    { key: 'cidr', label: 'Address', render: (i) => i.cidr || i.cidr6 || '—' },
    { key: 'autostart', label: 'Autostart', render: (i) => yesNo(i.autostart) },
    { key: 'comments', label: 'Comment', render: (i) => i.comments || '—' },
  ];

  const guestsNow = (data?.bridges ?? []).reduce((n, b) => n + b.guests.length, 0);

  return (
    <AdminPage
      title={title}
      crumb={`Node ${node}`}
      icon={Network}
      subtitle={local
        ? <>The node's own Linux bridges (SDN zone <code>localnetwork</code>). Changes stay pending until you apply them.</>
        : <>SDN zone on node {node}: its bridges, VNets and permissions. VNets are edited in the datacenter's SDN settings.</>}
      actions={<RefreshButton onClick={() => void q.refetch()} busy={q.isFetching} />}
    >
      {confirmDialog}
      {q.isLoading ? <Loading what="Loading the network…" />
        : q.isError ? <LoadError error={q.error} what={`the network of node ${node}`} privilege="Sys.Audit" path={`/nodes/${node}`} />
          : data ? (
            <>
              {data.pending.changes && (
                <section className="lp-pnet-pending" aria-labelledby="lp-pnet-pending-title">
                  <div className="lp-pnet-pending-head">
                    <FiAlertTriangle aria-hidden="true" className="shrink-0" />
                    <div className="min-w-0">
                      <h3 id="lp-pnet-pending-title" className="font-semibold">Pending network changes</h3>
                      <p className="text-sm">
                        {data.pending.ifaces.length ? <>Changed: {data.pending.ifaces.join(', ')}. </> : null}
                        They take effect only when you apply them (or after a reboot).
                      </p>
                    </div>
                    <div className="lp-pa-head-actions">
                      <Btn icon={RotateCcw} busy={busy('revert')} disabled={!canNet || (anyBusy && !busy('revert'))} title={netOff} onClick={() => void revert()}>Revert</Btn>
                      <Btn icon={Zap} tone="primary" busy={busy('apply')} disabled={!canNet || (anyBusy && !busy('apply'))} title={netOff} onClick={() => void apply(data)}>Apply configuration</Btn>
                    </div>
                  </div>
                  {data.pending.diff && (
                    <details className="lp-pnet-details">
                      <summary>Show the changes</summary>
                      <DiffView diff={data.pending.diff} />
                    </details>
                  )}
                </section>
              )}

              {isAdmin && !data.can.modify_network && local && (
                <Note tone="warn">Your Proxmox account can't change this node's network (it needs <code>Sys.Modify</code> on <code>/nodes/{node}</code>).</Note>
              )}

              <Section title="Summary">
                <KeyValues items={[
                  ['Zone', <>{data.zone.zone}{local ? ` (${node})` : ''}</>],
                  ['Type', local ? 'Local (node bridges)' : data.zone.type ?? '—'],
                  ['Status', data.zone.status ? <Pill tone={data.zone.status === 'available' ? 'green' : data.zone.status === 'error' ? 'red' : 'amber'}>{data.zone.status}</Pill> : '—'],
                  ['Bridges', String(data.bridges.length)],
                  ...(local ? [['Other interfaces', String(others.length)] as [string, string]] : [['VNets', String(data.vnets.length)] as [string, string]]),
                  ['Guests connected now', String(guestsNow)],
                  ['Pending changes', data.pending.changes ? <Pill tone="amber">Yes</Pill> : 'None'],
                  ...(!local && data.zone.config
                    ? Object.entries(data.zone.config).filter(([k]) => !['zone', 'type'].includes(k)).slice(0, 8)
                      .map(([k, v]) => [k, String(v)] as [string, string])
                    : []),
                ]} />
              </Section>

              <Section
                title={local ? 'Bridges' : 'Bridges in this zone'}
                description={local
                  ? 'Linux bridges guests plug into. "Guests now" lists running guests whose network card is on the bridge.'
                  : 'Bridges Proxmox built for this zone\'s VNets.'}
                actions={local ? (
                  <Btn icon={Plus} size="sm" tone="primary" disabled={!canNet} title={netOff} onClick={() => setDialog({ kind: 'create', type: 'bridge' })}>Add bridge</Btn>
                ) : undefined}
                flush
              >
                {!data.bridges_readable && (
                  <div className="lp-pa-section-body"><Note>Live bridge ports aren't readable with your account (needs <code>SDN.Audit</code> on <code>/sdn/zones/{zone}</code>); the list comes from the node configuration.</Note></div>
                )}
                <DataTable
                  caption={`Bridges of ${zone} on node ${node}`}
                  columns={bridgeCols}
                  rows={data.bridges}
                  rowKey={(b) => b.iface}
                  empty={local ? 'No bridges on this node yet.' : 'No bridges in this zone on this node.'}
                  actions={local ? rowActions : undefined}
                />
              </Section>

              {!local && (
                <Section title="VNets" description="The zone's virtual networks on this node." flush>
                  <DataTable
                    caption={`VNets of zone ${zone}`}
                    columns={[
                      { key: 'vnet', label: 'VNet' },
                      { key: 'status', label: 'Status', render: (v) => (v.status ? <Pill tone={v.status === 'available' ? 'green' : 'amber'}>{v.status}</Pill> : '—') },
                      { key: 'statusmsg', label: 'Details', render: (v) => v.statusmsg || '—' },
                    ]}
                    rows={data.vnets}
                    rowKey={(v) => v.vnet}
                    empty="No VNets in this zone."
                  />
                </Section>
              )}

              {local && (
                <Section
                  title="Interfaces"
                  description="The node's network cards, bonds and VLANs: the ports a bridge can use."
                  actions={<Btn icon={Cable} size="sm" disabled={!canNet} title={netOff} onClick={() => setDialog({ kind: 'create', type: 'vlan' })}>Add VLAN</Btn>}
                  flush
                >
                  {others.length ? (
                    <DataTable
                      caption={`Interfaces of node ${node}`}
                      columns={ifaceCols}
                      rows={others}
                      rowKey={(i) => i.iface}
                      actions={rowActions}
                    />
                  ) : <div className="lp-pa-section-body"><Empty>No other interfaces.</Empty></div>}
                </Section>
              )}

              <AclSection node={node} zone={zone} bridges={data.bridges} canModify={data.can.modify_permissions} addAlert={addAlert} />

              {dialog && (
                <IfaceDialog
                  node={node}
                  zone={zone}
                  mode={dialog}
                  overview={data}
                  onClose={() => setDialog(null)}
                  onSaved={(msg) => { setDialog(null); addAlert(msg, 'success'); }}
                />
              )}
            </>
          ) : null}
    </AdminPage>
  );
};

export default NetworkView;
