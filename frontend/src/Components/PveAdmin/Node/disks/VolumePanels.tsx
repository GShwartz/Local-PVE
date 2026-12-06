import { useState, type ReactNode } from 'react';
import { Info, Plus, Trash2 } from 'lucide-react';
import { useAccess } from '../../../../access';
import { useOverview, usePveAction, type AddAlert } from '../../pveAdminApi';
import { Btn, Check, DataTable, KeyValues, LoadError, Loading, Pill, Section, UsageBar, fmtBytes, type Column } from '../../ui';
import {
  createOnDevice, createZfs, diskKeys, removeVolume, useDiskList, useVolumes, useZfsDetail,
  type CreateOnDeviceBody, type CreateZfsBody, type DirStorage, type ThinPool, type VolumeGroup, type VolumeKind, type ZfsPool, type ZfsVdev,
} from './disksApi';
import { CreateOnDeviceDialog, CreateZfsDialog } from './CreateDialogs';
import { InfoDialog, TypeConfirmDialog } from './dialogs';
import { healthTone } from './disksForm';

/*
 * The LVM, LVM-Thin, Directory and ZFS tabs: a list, Create (unused disks only) and Remove (type the name;
 * optional cleanup of the storage entry and the disks). Creates and removes wait for their Proxmox task.
 */

const ADMIN_ONLY = 'Only an administrator can change disks';

type PanelProps = { node: string; addAlert: AddAlert };

interface RemoveTarget { name: string; label: string; vg?: string }

/** Shared plumbing: free disks, storage ids, the action runner, create/remove state. */
const usePanel = (node: string, kind: VolumeKind, addAlert: AddAlert) => {
  const disks = useDiskList(node);
  const overview = useOverview();
  const action = usePveAction(addAlert);
  const [creating, setCreating] = useState(false);
  const [removing, setRemoving] = useState<RemoveTarget | null>(null);
  const freeDisks = (disks.data?.disks ?? []).filter((d) => d.free);
  const storageIds = (overview.data?.storages?.[node] ?? []).map((s) => s.storage);
  const invalidate = [diskKeys.all(node), ['overview']];
  return { disks, action, creating, setCreating, removing, setRemoving, freeDisks, storageIds, invalidate, kind };
};

const RemoveDialog = ({
  target, kindLabel, busy, onConfirm, onClose, extra,
}: {
  target: RemoveTarget;
  kindLabel: string;
  busy?: boolean;
  onConfirm: (o: { cleanup_config: boolean; cleanup_disks: boolean }) => void | Promise<void>;
  onClose: () => void;
  extra?: ReactNode;
}) => {
  const [cfg, setCfg] = useState(true);
  const [wipe, setWipe] = useState(false);
  return (
    <TypeConfirmDialog
      title={`Remove ${kindLabel} ${target.label}?`}
      message={<>
        <p className="font-semibold">Every volume and file on {target.label} is lost.</p>
        <p>Make sure no VM, container or backup still uses it. This can't be undone.</p>
        {extra}
      </>}
      expected={target.name}
      what="name"
      confirmLabel="Remove"
      busy={busy}
      onConfirm={() => onConfirm({ cleanup_config: cfg, cleanup_disks: wipe })}
      onClose={onClose}
    >
      <div className="grid gap-2">
        <Check label="Clean up the storage configuration" checked={cfg} onChange={setCfg}
               hint="Remove the storage entry that uses it (or drop this node from a shared one)." />
        <Check label="Clean up the disks" checked={wipe} onChange={setWipe}
               hint="Wipe the disks afterwards so they show up as unused." />
      </div>
    </TypeConfirmDialog>
  );
};

/** Create…: waits for the disk list (the dialog offers only its unused disks). */
const CreateButton = ({ label, onClick, loading }: { label: string; onClick: () => void; loading?: boolean }) => {
  const { isAdmin } = useAccess();
  return (
    <Btn icon={Plus} tone="primary" size="sm" disabled={!isAdmin} busy={loading} title={isAdmin ? undefined : ADMIN_ONLY} onClick={onClick}>{label}</Btn>
  );
};

const RemoveButton = ({ label, system, systemWhy, onClick }: { label: string; system: boolean; systemWhy: string; onClick: () => void }) => {
  const { isAdmin } = useAccess();
  const why = !isAdmin ? ADMIN_ONLY : system ? systemWhy : undefined;
  return (
    <Btn size="sm" tone="ghost" icon={Trash2} disabled={!!why} title={why ?? `Remove ${label}`} aria-label={`Remove ${label}`} onClick={onClick}>
      Remove
    </Btn>
  );
};

// ── LVM ──────────────────────────────────────────────────────────────────────
export const LvmPanel = ({ node, addAlert }: PanelProps) => {
  const q = useVolumes<VolumeGroup>(node, 'lvm');
  const p = usePanel(node, 'lvm', addAlert);
  const columns: Column<VolumeGroup>[] = [
    { key: 'name', label: 'Name', render: (v) => <span className="lp-pdk-usage">{v.name}{v.system && <Pill tone="blue">System</Pill>}</span> },
    { key: 'pvs', label: 'Physical volumes', render: (v) => <span className="font-mono text-xs">{v.pvs.map((x) => x.name).join(', ') || '—'}</span> },
    { key: 'size', label: 'Size', numeric: true, render: (v) => fmtBytes(v.size) },
    { key: 'free', label: 'Free', numeric: true, render: (v) => fmtBytes(v.free) },
    { key: 'usage', label: 'Usage', render: (v) => <UsageBar used={v.size != null && v.free != null ? v.size - v.free : null} total={v.size} label={`${v.name} usage`} /> },
    { key: 'lvcount', label: 'Volumes', numeric: true, render: (v) => String(v.lvcount) },
  ];
  const create = (body: CreateOnDeviceBody) => p.action.run('create', () => createOnDevice(node, 'lvm', body), {
    node, invalidate: p.invalidate, success: `Created volume group ${body.name}`, failure: `Couldn't create volume group ${body.name}`,
  }).then((ok) => { if (ok) p.setCreating(false); });
  const remove = (t: RemoveTarget) => (o: { cleanup_config: boolean; cleanup_disks: boolean }) =>
    p.action.run('remove', () => removeVolume(node, 'lvm', t.name, { confirm: t.name, ...o }), {
      node, invalidate: p.invalidate, success: `Removed volume group ${t.name}`, failure: `Couldn't remove volume group ${t.name}`,
    }).then((ok) => { if (ok) p.setRemoving(null); });

  return (
    <Section title="LVM volume groups" description="Volume groups on this node and the physical volumes they use."
             actions={<CreateButton label="Create: Volume Group" loading={p.disks.isLoading} onClick={() => p.setCreating(true)} />} flush>
      <div className="lp-pdk-vol lp-pdk-vol-lvm">{q.isLoading ? <div className="lp-pa-section-body"><Loading /></div>
        : q.isError ? <div className="lp-pa-section-body"><LoadError error={q.error} what="the volume groups" privilege="Sys.Audit" /></div>
          : <DataTable caption="LVM volume groups" columns={columns} rows={q.data ?? []} rowKey={(v) => v.name} empty="No volume groups."
                       actions={(v) => <RemoveButton label={`volume group ${v.name}`} system={v.system} systemWhy="Holds the Proxmox system"
                                                     onClick={() => p.setRemoving({ name: v.name, label: v.name })} />} />}</div>
      {p.creating && (
        <CreateOnDeviceDialog kind="lvm" freeDisks={p.freeDisks} taken={(q.data ?? []).map((v) => v.name)} storageIds={p.storageIds}
                              busy={p.action.busy('create')} onSubmit={create} onClose={() => p.setCreating(false)} />
      )}
      {p.removing && (
        <RemoveDialog target={p.removing} kindLabel="volume group" busy={p.action.busy('remove')}
                      onConfirm={remove(p.removing)} onClose={() => p.setRemoving(null)} />
      )}
    </Section>
  );
};

// ── LVM-Thin ─────────────────────────────────────────────────────────────────
export const ThinPanel = ({ node, addAlert }: PanelProps) => {
  const q = useVolumes<ThinPool>(node, 'lvmthin');
  const vgs = useVolumes<VolumeGroup>(node, 'lvm');
  const p = usePanel(node, 'lvmthin', addAlert);
  const columns: Column<ThinPool>[] = [
    { key: 'lv', label: 'Name', render: (t) => <span className="lp-pdk-usage">{t.lv}{t.system && <Pill tone="blue">System</Pill>}</span> },
    { key: 'vg', label: 'Volume group' },
    { key: 'size', label: 'Size', numeric: true, render: (t) => fmtBytes(t.size) },
    { key: 'used', label: 'Usage', render: (t) => <UsageBar used={t.used} total={t.size} label={`${t.vg}/${t.lv} usage`} /> },
    { key: 'meta', label: 'Metadata', render: (t) => <UsageBar used={t.metadata_used} total={t.metadata_size} label={`${t.vg}/${t.lv} metadata usage`} /> },
  ];
  const taken = [...(q.data ?? []).map((t) => t.lv), ...(vgs.data ?? []).map((v) => v.name)];
  const create = (body: CreateOnDeviceBody) => p.action.run('create', () => createOnDevice(node, 'lvmthin', body), {
    node, invalidate: p.invalidate, success: `Created thin pool ${body.name}`, failure: `Couldn't create thin pool ${body.name}`,
  }).then((ok) => { if (ok) p.setCreating(false); });
  const remove = (t: RemoveTarget) => (o: { cleanup_config: boolean; cleanup_disks: boolean }) =>
    p.action.run('remove', () => removeVolume(node, 'lvmthin', t.name, { confirm: t.name, volume_group: t.vg, ...o }), {
      node, invalidate: p.invalidate, success: `Removed thin pool ${t.label}`, failure: `Couldn't remove thin pool ${t.label}`,
    }).then((ok) => { if (ok) p.setRemoving(null); });

  return (
    <Section title="LVM thin pools" description="Thin pools hold thin-provisioned VM and container disks (with snapshots)."
             actions={<CreateButton label="Create: Thin Pool" loading={p.disks.isLoading} onClick={() => p.setCreating(true)} />} flush>
      <div className="lp-pdk-vol lp-pdk-vol-lvmthin">{q.isLoading ? <div className="lp-pa-section-body"><Loading /></div>
        : q.isError ? <div className="lp-pa-section-body"><LoadError error={q.error} what="the thin pools" privilege="Sys.Audit" /></div>
          : <DataTable caption="LVM thin pools" columns={columns} rows={q.data ?? []} rowKey={(t) => `${t.vg}/${t.lv}`} empty="No thin pools."
                       actions={(t) => <RemoveButton label={`thin pool ${t.vg}/${t.lv}`} system={t.system}
                                                     systemWhy="Lives in the Proxmox system volume group"
                                                     onClick={() => p.setRemoving({ name: t.lv, label: `${t.vg}/${t.lv}`, vg: t.vg })} />} />}</div>
      {p.creating && (
        <CreateOnDeviceDialog kind="lvmthin" freeDisks={p.freeDisks} taken={taken} storageIds={p.storageIds}
                              busy={p.action.busy('create')} onSubmit={create} onClose={() => p.setCreating(false)} />
      )}
      {p.removing && (
        <RemoveDialog target={p.removing} kindLabel="thin pool" busy={p.action.busy('remove')}
                      onConfirm={remove(p.removing)} onClose={() => p.setRemoving(null)}
                      extra={<p>The volume group <code className="lp-pdk-code">{p.removing.vg}</code> stays.</p>} />
      )}
    </Section>
  );
};

// ── Directory ────────────────────────────────────────────────────────────────
export const DirPanel = ({ node, addAlert }: PanelProps) => {
  const q = useVolumes<DirStorage>(node, 'directory');
  const p = usePanel(node, 'directory', addAlert);
  const columns: Column<DirStorage>[] = [
    { key: 'path', label: 'Path', render: (d) => <span className="font-mono">{d.path}</span> },
    { key: 'device', label: 'Device', render: (d) => <span className="font-mono text-xs lp-pdk-wrap">{d.device || '—'}</span> },
    { key: 'type', label: 'Filesystem' },
    { key: 'options', label: 'Options' },
    { key: 'unitfile', label: 'Mount unit', render: (d) => <span className="font-mono text-xs lp-pdk-wrap">{d.unitfile || '—'}</span> },
  ];
  const create = (body: CreateOnDeviceBody) => p.action.run('create', () => createOnDevice(node, 'directory', body), {
    node, invalidate: p.invalidate, success: `Created directory /mnt/pve/${body.name}`, failure: `Couldn't create directory ${body.name}`,
  }).then((ok) => { if (ok) p.setCreating(false); });
  const remove = (t: RemoveTarget) => (o: { cleanup_config: boolean; cleanup_disks: boolean }) =>
    p.action.run('remove', () => removeVolume(node, 'directory', t.name, { confirm: t.name, ...o }), {
      node, invalidate: p.invalidate, success: `Removed directory ${t.label}`, failure: `Couldn't remove directory ${t.label}`,
    }).then((ok) => { if (ok) p.setRemoving(null); });

  return (
    <Section title="Directory storages" description="Disks Proxmox formatted and mounts under /mnt/pve (systemd mount units)."
             actions={<CreateButton label="Create: Directory" loading={p.disks.isLoading} onClick={() => p.setCreating(true)} />} flush>
      <div className="lp-pdk-vol lp-pdk-vol-directory">{q.isLoading ? <div className="lp-pa-section-body"><Loading /></div>
        : q.isError ? <div className="lp-pa-section-body"><LoadError error={q.error} what="the directory storages" privilege="Sys.Audit" /></div>
          : <DataTable caption="Directory storages" columns={columns} rows={q.data ?? []} rowKey={(d) => d.path} empty="No directory storages."
                       actions={(d) => <RemoveButton label={`directory ${d.path}`} system={false} systemWhy=""
                                                     onClick={() => p.setRemoving({ name: d.name, label: d.path })} />} />}</div>
      {p.creating && (
        <CreateOnDeviceDialog kind="directory" freeDisks={p.freeDisks} taken={(q.data ?? []).map((d) => d.name)} storageIds={p.storageIds}
                              busy={p.action.busy('create')} onSubmit={create} onClose={() => p.setCreating(false)} />
      )}
      {p.removing && (
        <RemoveDialog target={p.removing} kindLabel="directory" busy={p.action.busy('remove')}
                      onConfirm={remove(p.removing)} onClose={() => p.setRemoving(null)}
                      extra={<p>It is unmounted and its mount unit removed.</p>} />
      )}
    </Section>
  );
};

// ── ZFS ──────────────────────────────────────────────────────────────────────
const flatten = (vs: ZfsVdev[], depth = 0): { v: ZfsVdev; depth: number; key: string }[] =>
  vs.flatMap((v, i) => [{ v, depth, key: `${depth}-${i}-${v.name}` }, ...flatten(v.children ?? [], depth + 1).map((x) => ({ ...x, key: `${depth}-${i}/${x.key}` }))]);

const ZfsDetailDialog = ({ node, name, onClose }: { node: string; name: string; onClose: () => void }) => {
  const q = useZfsDetail(node, name);
  const d = q.data;
  return (
    <InfoDialog title={`ZFS pool ${name}`} onClose={onClose} wide>
      {q.isLoading && <Loading />}
      {q.isError && <LoadError error={q.error} what={`pool ${name}`} privilege="Sys.Audit" />}
      {d && (
        <>
          <KeyValues items={[
            ['State', <Pill tone={d.state === 'ONLINE' ? 'green' : d.state ? 'red' : 'gray'}>{d.state || 'unknown'}</Pill>],
            ['Scan', d.scan || '—'],
            ['Errors', d.errors || '—'],
            ...(d.status ? [['Status', d.status] as [ReactNode, ReactNode]] : []),
            ...(d.action ? [['Action', d.action] as [ReactNode, ReactNode]] : []),
          ]} />
          <div className="lp-fit-table lp-pa-table">
            <table className="w-full text-sm">
              <caption className="sr-only">Devices of pool {name}</caption>
              <thead>
                <tr>{['Device', 'State', 'Read', 'Write', 'Checksum', 'Message'].map((h) => <th key={h} scope="col">{h}</th>)}</tr>
              </thead>
              <tbody>
                {flatten(d.children ?? []).map(({ v, depth, key }) => (
                  <tr key={key}>
                    <th scope="row" className="lp-pa-rowhead" style={{ paddingInlineStart: `${1 + depth * 1.25}rem` }}>{v.name}</th>
                    <td data-label="State">{v.state ? <Pill tone={v.state === 'ONLINE' ? 'green' : 'red'}>{v.state}</Pill> : '—'}</td>
                    <td data-label="Read">{v.read ?? '—'}</td>
                    <td data-label="Write">{v.write ?? '—'}</td>
                    <td data-label="Checksum">{v.cksum ?? '—'}</td>
                    <td data-label="Message">{v.msg || '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </InfoDialog>
  );
};

export const ZfsPanel = ({ node, addAlert }: PanelProps) => {
  const q = useVolumes<ZfsPool>(node, 'zfs');
  const p = usePanel(node, 'zfs', addAlert);
  const [detail, setDetail] = useState<string | null>(null);
  const columns: Column<ZfsPool>[] = [
    { key: 'name', label: 'Name', render: (z) => <span className="lp-pdk-usage">{z.name}{z.system && <Pill tone="blue">System</Pill>}</span> },
    { key: 'size', label: 'Size', numeric: true, render: (z) => fmtBytes(z.size) },
    { key: 'usage', label: 'Usage', render: (z) => <UsageBar used={z.alloc} total={z.size} label={`${z.name} usage`} /> },
    { key: 'free', label: 'Free', numeric: true, render: (z) => fmtBytes(z.free) },
    { key: 'frag', label: 'Fragmentation', numeric: true, render: (z) => (z.frag == null ? '—' : `${z.frag}%`) },
    { key: 'dedup', label: 'Dedup', numeric: true, render: (z) => (z.dedup == null ? '—' : `${Number(z.dedup).toFixed(2)}×`) },
    { key: 'health', label: 'Health', render: (z) => <Pill tone={z.health === 'ONLINE' ? 'green' : healthTone(z.health)}>{z.health || 'unknown'}</Pill> },
  ];
  const create = (body: CreateZfsBody) => p.action.run('create', () => createZfs(node, body), {
    node, invalidate: p.invalidate, success: `Created ZFS pool ${body.name}`, failure: `Couldn't create ZFS pool ${body.name}`,
  }).then((ok) => { if (ok) p.setCreating(false); });
  const remove = (t: RemoveTarget) => (o: { cleanup_config: boolean; cleanup_disks: boolean }) =>
    p.action.run('remove', () => removeVolume(node, 'zfs', t.name, { confirm: t.name, ...o }), {
      node, invalidate: p.invalidate, success: `Destroyed ZFS pool ${t.name}`, failure: `Couldn't destroy ZFS pool ${t.name}`,
    }).then((ok) => { if (ok) p.setRemoving(null); });

  return (
    <Section title="ZFS pools" description="Pools on this node. Detail shows the state and the devices of each pool."
             actions={<CreateButton label="Create: ZFS" loading={p.disks.isLoading} onClick={() => p.setCreating(true)} />} flush>
      <div className="lp-pdk-vol lp-pdk-vol-zfs">{q.isLoading ? <div className="lp-pa-section-body"><Loading /></div>
        : q.isError ? <div className="lp-pa-section-body"><LoadError error={q.error} what="the ZFS pools" privilege="Sys.Audit" /></div>
          : <DataTable caption="ZFS pools" columns={columns} rows={q.data ?? []} rowKey={(z) => z.name} empty="No ZFS pools on this node."
                       actions={(z) => (
                         <span className="lp-pdk-actions">
                           <Btn size="sm" icon={Info} onClick={() => setDetail(z.name)} aria-label={`Detail of pool ${z.name}`}>Detail</Btn>
                           <RemoveButton label={`ZFS pool ${z.name}`} system={z.system} systemWhy="Holds the Proxmox system"
                                         onClick={() => p.setRemoving({ name: z.name, label: z.name })} />
                         </span>
                       )} />}</div>
      {detail && <ZfsDetailDialog node={node} name={detail} onClose={() => setDetail(null)} />}
      {p.creating && (
        <CreateZfsDialog freeDisks={p.freeDisks} taken={(q.data ?? []).map((z) => z.name)} storageIds={p.storageIds}
                         busy={p.action.busy('create')} onSubmit={create} onClose={() => p.setCreating(false)} />
      )}
      {p.removing && (
        <RemoveDialog target={p.removing} kindLabel="ZFS pool" busy={p.action.busy('remove')}
                      onConfirm={remove(p.removing)} onClose={() => p.setRemoving(null)} />
      )}
    </Section>
  );
};
