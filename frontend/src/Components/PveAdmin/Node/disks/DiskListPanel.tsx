import { useState } from 'react';
import { Activity, Eraser, FileSymlink } from 'lucide-react';
import { useAccess } from '../../../../access';
import type { AddAlert } from '../../pveAdminApi';
import { usePveAction } from '../../pveAdminApi';
import { Btn, DataTable, KeyValues, LoadError, Loading, Note, Pill, Section, fmtBytes, type Column } from '../../ui';
import { diskKeys, initGpt, useDiskList, useSmart, wipeDisk, type Disk, type Partition } from './disksApi';
import { healthTone, typeLabel, usageLabel, wearoutLabel } from './disksForm';
import { InfoDialog, TypeConfirmDialog } from './dialogs';

type Row = { kind: 'disk'; key: string; d: Disk } | { kind: 'part'; key: string; p: Partition; d: Disk };

const ADMIN_ONLY = 'Only an administrator can change disks';

const initReason = (d: Disk): string | undefined => {
  if (d.free) return undefined;
  if (d.blockers.length) return `In use: ${d.blockers.join('; ')}`;
  if (d.partitions.length) return 'It has partitions: wipe it first';
  return `In use (${d.used || 'unknown'})`;
};

const wipeReason = (r: { blockers: string[] }, system?: boolean): string | undefined => {
  if (r.blockers.length) return `Can't wipe: ${r.blockers.join('; ')}`;
  if (system) return "Can't wipe the Proxmox system disk";
  return undefined;
};

const SmartDialog = ({ node, disk, onClose }: { node: string; disk: string; onClose: () => void }) => {
  const q = useSmart(node, disk);
  const attrs = q.data?.attributes ?? [];
  return (
    <InfoDialog title={`S.M.A.R.T. values: ${disk}`} onClose={onClose} wide>
      {q.isLoading && <Loading what="Reading S.M.A.R.T.…" />}
      {q.isError && <LoadError error={q.error} what="S.M.A.R.T. values" privilege="Sys.Audit" />}
      {q.data && (
        <>
          <p className="text-sm text-gray-700">
            Health: <Pill tone={healthTone(q.data.health)}>{q.data.health}</Pill>
          </p>
          {attrs.length > 0 ? (
            <div className="lp-fit-table lp-pa-table lp-pdk-smart">
              <table className="w-full text-sm">
                <caption className="sr-only">S.M.A.R.T. attributes of {disk}</caption>
                <thead>
                  <tr>
                    {['ID', 'Attribute', 'Value', 'Normalized', 'Worst', 'Threshold', 'Flags', 'Failing'].map((h) => <th key={h} scope="col">{h}</th>)}
                  </tr>
                </thead>
                <tbody>
                  {attrs.map((a, i) => (
                    <tr key={`${a.id ?? i}`}>
                      <td data-label="ID">{String(a.id ?? '').trim()}</td>
                      <th scope="row" className="lp-pa-rowhead">{String(a.name ?? '')}</th>
                      <td data-label="Value">{String(a.raw ?? '')}</td>
                      <td data-label="Normalized">{String(a.normalized ?? a.value ?? '')}</td>
                      <td data-label="Worst">{String(a.worst ?? '')}</td>
                      <td data-label="Threshold">{String(a.threshold ?? '')}</td>
                      <td data-label="Flags">{String(a.flags ?? '')}</td>
                      <td data-label="Failing">{String(a.fail ?? '')}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <pre className="lp-pa-log" tabIndex={0} aria-label={`S.M.A.R.T. output of ${disk}`}>{q.data.text || 'No S.M.A.R.T. output.'}</pre>
          )}
        </>
      )}
    </InfoDialog>
  );
};

const DiskListPanel = ({ node, addAlert }: { node: string; addAlert: AddAlert }) => {
  const { isAdmin } = useAccess();
  const q = useDiskList(node);
  const action = usePveAction(addAlert);
  const [smart, setSmart] = useState<string | null>(null);
  const [confirm, setConfirm] = useState<null | { op: 'wipe' | 'init'; dev: string; kind: 'disk' | 'partition' }>(null);

  if (q.isLoading) return <Loading what="Reading the disks…" />;
  if (q.isError) return <LoadError error={q.error} what="the disks" privilege="Sys.Audit" path={`/nodes/${node}`} />;
  const data = q.data!;
  const rows: Row[] = data.disks.flatMap((d) => [
    { kind: 'disk' as const, key: d.devpath, d },
    ...d.partitions.map((p) => ({ kind: 'part' as const, key: p.devpath, p, d })),
  ]);

  const columns: Column<Row>[] = [
    {
      key: 'device', label: 'Device',
      render: (r) => r.kind === 'disk' ? (
        <span className="lp-pdk-dev">
          <span className="font-mono">{r.d.devpath}</span>
          {(r.d.vendor || r.d.model || r.d.serial) && (
            <span className="lp-pdk-sub">{[r.d.vendor, r.d.model].filter(Boolean).join(' ')}{r.d.serial ? ` · SN ${r.d.serial}` : ''}</span>
          )}
        </span>
      ) : (
        <span className="lp-pdk-dev lp-pdk-part"><span aria-hidden="true">└ </span><span className="font-mono">{r.p.devpath}</span></span>
      ),
    },
    { key: 'type', label: 'Type', render: (r) => (r.kind === 'disk' ? typeLabel(r.d.type, r.d.rpm) : 'Partition') },
    {
      key: 'usage', label: 'Usage',
      render: (r) => {
        if (r.kind === 'disk') {
          return (
            <span className="lp-pdk-usage">
              {r.d.free ? <Pill tone="green">Unused</Pill> : <span>{usageLabel(r.d.used)}</span>}
              {r.d.system && <Pill tone="blue" title="Has BIOS boot / EFI partitions">System</Pill>}
              {r.d.osd && <Pill tone="amber">Ceph OSD</Pill>}
              {r.d.mounted && <Pill tone="amber">Mounted</Pill>}
            </span>
          );
        }
        return (
          <span className="lp-pdk-usage">
            <span>{usageLabel(r.p.used)}</span>
            {r.p.mounted && <Pill tone="amber">Mounted</Pill>}
          </span>
        );
      },
    },
    { key: 'size', label: 'Size', numeric: true, render: (r) => fmtBytes(r.kind === 'disk' ? r.d.size : r.p.size) },
    { key: 'gpt', label: 'GPT', render: (r) => ((r.kind === 'disk' ? r.d.gpt : r.p.gpt) ? 'Yes' : 'No') },
    {
      key: 'health', label: 'S.M.A.R.T.',
      render: (r) => r.kind === 'disk' ? (
        <span className="lp-pdk-usage">
          <Pill tone={healthTone(r.d.health)}>{r.d.health || 'Unknown'}</Pill>
          <span className="lp-pdk-sub" title="Wearout (SSDs)">Wearout {wearoutLabel(r.d.wearout)}</span>
        </span>
      ) : '—',
    },
  ];

  const actions = (r: Row) => {
    if (r.kind === 'part') {
      const why = !isAdmin ? ADMIN_ONLY : wipeReason(r.p);
      return (
        <span className="lp-pdk-actions">
          <Btn size="sm" tone="ghost" icon={Eraser} disabled={!!why} title={why ?? `Wipe ${r.p.devpath}`}
               aria-label={`Wipe ${r.p.devpath}`}
               onClick={() => setConfirm({ op: 'wipe', dev: r.p.devpath, kind: 'partition' })}>Wipe</Btn>
        </span>
      );
    }
    const initWhy = !isAdmin ? ADMIN_ONLY : initReason(r.d);
    const wipeWhy = !isAdmin ? ADMIN_ONLY : wipeReason(r.d, r.d.system);
    return (
      <span className="lp-pdk-actions">
        <Btn size="sm" icon={Activity} onClick={() => setSmart(r.d.devpath)} aria-label={`S.M.A.R.T. values of ${r.d.devpath}`}
             title="Show S.M.A.R.T. values">S.M.A.R.T.</Btn>
        <Btn size="sm" icon={FileSymlink} disabled={!!initWhy} title={initWhy ?? 'Initialize the disk with an empty GPT'}
             aria-label={`Initialize ${r.d.devpath} with GPT`}
             onClick={() => setConfirm({ op: 'init', dev: r.d.devpath, kind: 'disk' })}>Initialize GPT</Btn>
        <Btn size="sm" tone="ghost" icon={Eraser} disabled={!!wipeWhy} title={wipeWhy ?? `Wipe ${r.d.devpath}`}
             aria-label={`Wipe ${r.d.devpath}`}
             onClick={() => setConfirm({ op: 'wipe', dev: r.d.devpath, kind: 'disk' })}>Wipe</Btn>
      </span>
    );
  };

  const bad = data.summary.health_problems;
  const busyId = confirm ? `${confirm.op}:${confirm.dev}` : '';
  const run = async () => {
    if (!confirm) return;
    const { op, dev } = confirm;
    const ok = await action.run(busyId, () => (op === 'wipe' ? wipeDisk(node, dev, dev) : initGpt(node, dev, dev)), {
      node,
      invalidate: [diskKeys.all(node)],
      success: op === 'wipe' ? `Wiped ${dev}` : `Initialized ${dev} with GPT`,
      failure: op === 'wipe' ? `Couldn't wipe ${dev}` : `Couldn't initialize ${dev}`,
    });
    if (ok) setConfirm(null);
  };

  return (
    <div className="space-y-4">
      <Section title="Summary">
        <KeyValues items={[
          ['Disks', String(data.summary.disks)],
          ['Unused disks', data.summary.unused ? String(data.summary.unused) : 'None'],
          ['Total capacity', fmtBytes(data.summary.total_size)],
          ['S.M.A.R.T.', bad.length ? <Pill tone="red">{bad.length} failing: {bad.join(', ')}</Pill> : <Pill tone="green">All passed</Pill>],
        ]} />
      </Section>
      <Section
        title="Disks"
        description="Whole disks with their partitions. Only an unused disk can be initialized or used for LVM, LVM-Thin, a directory or ZFS."
        flush
      >
        <div className="lp-pdk-disks">
          <DataTable caption={`Disks of node ${node}`} columns={columns} rows={rows} rowKey={(r) => r.key} actions={actions}
                     empty="Proxmox reports no disks on this node." />
        </div>
      </Section>
      {data.free.length === 0 && (
        <Note>
          <p>No unused disks on this node: creating LVM, LVM-Thin, a directory or a ZFS pool needs an empty disk.</p>
        </Note>
      )}

      {smart && <SmartDialog node={node} disk={smart} onClose={() => setSmart(null)} />}
      {confirm && confirm.op === 'wipe' && (
        <TypeConfirmDialog
          title={`Wipe ${confirm.dev}?`}
          message={<>
            <p className="font-semibold">This erases {confirm.kind === 'partition' ? 'the partition' : 'every partition and filesystem signature on the disk'}.</p>
            <p>Any data on <code className="lp-pdk-code">{confirm.dev}</code> is lost. This can't be undone.</p>
          </>}
          expected={confirm.dev}
          what="device path"
          confirmLabel="Wipe"
          busy={action.busy(busyId)}
          onConfirm={run}
          onClose={() => setConfirm(null)}
        />
      )}
      {confirm && confirm.op === 'init' && (
        <TypeConfirmDialog
          title={`Initialize ${confirm.dev} with GPT?`}
          message={<>
            <p className="font-semibold">This writes a new, empty GPT partition table.</p>
            <p>Anything on <code className="lp-pdk-code">{confirm.dev}</code> becomes unreadable.</p>
          </>}
          expected={confirm.dev}
          what="device path"
          confirmLabel="Initialize"
          busy={action.busy(busyId)}
          onConfirm={run}
          onClose={() => setConfirm(null)}
        />
      )}
    </div>
  );
};

export default DiskListPanel;
