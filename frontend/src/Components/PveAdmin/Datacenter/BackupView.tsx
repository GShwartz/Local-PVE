import { useState } from 'react';
import { Archive, Pencil, Play, Plus, Trash2, Users } from 'lucide-react';
import api from '../../../api';
import { useAccess } from '../../../access';
import type { AdminView } from '../adminNav';
import { enc, errorText, usePveAction, usePveQuery, waitForTask, type AddAlert } from '../pveAdminApi';
import {
  AdminPage, Btn, Check, DataTable, Empty, Field, FormDialog, LoadError, Loading, Note, Pill, RefreshButton, Section,
  fmtTime, inputCls, useConfirm,
} from '../ui';
import { RetentionFields, retentionText } from './StorageView';

/*
 * Datacenter Management → Backup: scheduled vzdump jobs (create, edit, enable/disable, run now, remove),
 * what each job covers, and the guests no job backs up.
 */
interface Job {
  id: string; schedule: string; storage: string; node?: string | null; selection: 'all' | 'include' | 'exclude' | 'pool';
  vmids: number[]; pool?: string | null; mode: string; compress: string; enabled: boolean; comment?: string | null;
  notes_template?: string | null; mailto?: string | null; mailnotification?: string | null; notification_mode?: string | null;
  prune_backups: Record<string, number>; repeat_missed: boolean; next_run?: number | null; digest?: string;
}
interface Guest { vmid: number; name?: string; type: string; node?: string; status?: string; template?: boolean }
interface BackupData {
  jobs: Job[]; not_backed_up: { vmid: number; name?: string; type?: string }[]; storages: string[]; guests: Guest[];
  pools: string[]; modes: string[]; compress: string[];
}

const SELECTION: Record<Job['selection'], string> = { all: 'All guests', include: 'Selected guests', exclude: 'All except', pool: 'Pool' };
const COMPRESS: Record<string, string> = { zstd: 'ZSTD (fast and good)', lzo: 'LZO (fastest)', gzip: 'GZIP (good)', '0': 'None' };
const MODE: Record<string, string> = { snapshot: 'Snapshot', suspend: 'Suspend', stop: 'Stop' };
const SCHEDULES = ['daily', 'sun 01:00', 'mon..fri 21:00', 'sat 02:00', '*-*-* 03:30', 'weekly', 'monthly'];

const guestLabel = (g: { vmid: number; name?: string; type?: string }) =>
  `${g.vmid}${g.name ? ` (${g.name})` : ''}${g.type === 'lxc' ? ' · CT' : ''}`;

const BackupView = ({ addAlert }: { view: AdminView; addAlert: AddAlert }) => {
  const { isAdmin } = useAccess();
  const q = usePveQuery<BackupData>(['dc-backup'], '/pve/datacenter/backup', { refetchInterval: 30_000 });
  const { run, busy } = usePveAction(addAlert);
  const [dialog, confirm] = useConfirm();
  const [edit, setEdit] = useState<Job | 'new' | null>(null);
  const [included, setIncluded] = useState<Job | null>(null);

  const remove = async (j: Job) => {
    if (!(await confirm({ title: 'Remove this backup job?', confirmLabel: 'Remove',
      message: <>The schedule “{j.schedule}” to {j.storage} stops. Backups it already made stay on the storage.</> }))) return;
    await run(`rm:${j.id}`, () => api.delete(`/pve/datacenter/backup/${enc(j.id)}`), {
      success: 'Backup job removed', failure: 'Remove failed', invalidate: [['dc-backup']],
    });
  };

  const toggle = (j: Job) => run(`en:${j.id}`, () => api.put(`/pve/datacenter/backup/${enc(j.id)}`, { ...jobBody(j), enabled: !j.enabled }), {
    success: `Backup job ${j.enabled ? 'disabled' : 'enabled'}`, failure: 'Change failed', invalidate: [['dc-backup']],
  });

  const runNow = async (j: Job) => {
    if (!(await confirm({ title: 'Run this backup now?', confirmLabel: 'Run now', tone: 'warning',
      message: <>Every guest the job covers is backed up to {j.storage} right away ({MODE[j.mode] ?? j.mode} mode{j.mode === 'stop' ? ': running guests are shut down for the backup' : ''}).</> }))) return;
    await run(`run:${j.id}`, async () => {
      const { data } = await api.post<{ tasks: { node: string; upid: string }[] }>(`/pve/datacenter/backup/${enc(j.id)}/run`);
      addAlert(`Backup started on ${data.tasks.map((t) => t.node).join(', ')}`, 'info');
      await Promise.all(data.tasks.map((t) => waitForTask(t.node, t.upid, { timeoutMs: 6 * 3600_000, intervalMs: 3000 })));
    }, { success: 'Backup finished', failure: 'Backup failed', invalidate: [['dc-backup']] });
  };

  return (
    <AdminPage
      title="Backup"
      crumb="Datacenter"
      icon={Archive}
      subtitle="Scheduled backup jobs (vzdump) for VMs and containers."
      actions={<>
        <RefreshButton onClick={() => void q.refetch()} busy={q.isFetching && !q.isLoading} />
        {isAdmin && <Btn tone="primary" size="sm" icon={Plus} onClick={() => setEdit('new')} disabled={!q.data?.storages.length}
                         title={q.data && !q.data.storages.length ? 'No storage holds backups: add Backup content to a storage first' : undefined}>Add job</Btn>}
      </>}
    >
      {dialog}
      {q.error ? <LoadError error={q.error} what="the backup jobs" privilege="Sys.Audit" path="/" />
        : q.isLoading ? <Loading /> : (
        <>
          <Section title="Jobs" flush>
            <DataTable<Job>
              caption="Backup jobs"
              rows={q.data!.jobs}
              rowKey={(j) => j.id}
              empty="No backup jobs yet."
              columns={[
                { key: 'schedule', label: 'Schedule', render: (j) => <span>{j.schedule}{j.comment && <span className="block text-xs font-normal text-gray-500">{j.comment}</span>}</span> },
                { key: 'enabled', label: 'Status', render: (j) => <Pill tone={j.enabled ? 'green' : 'gray'}>{j.enabled ? 'Enabled' : 'Disabled'}</Pill> },
                { key: 'next', label: 'Next run', render: (j) => j.enabled ? fmtTime(j.next_run) : '—' },
                { key: 'storage', label: 'Storage' },
                { key: 'selection', label: 'Guests', render: (j) => j.selection === 'pool' ? `Pool ${j.pool}`
                    : j.selection === 'all' ? 'All' : `${SELECTION[j.selection]}: ${j.vmids.join(', ')}` },
                { key: 'mode', label: 'Mode', render: (j) => `${MODE[j.mode] ?? j.mode} · ${j.compress === '0' ? 'no compression' : j.compress}` },
                { key: 'node', label: 'Node', render: (j) => j.node || 'All' },
                { key: 'keep', label: 'Retention', render: (j) => retentionText(j.prune_backups) },
              ]}
              actions={(j) => <>
                <Btn size="sm" tone="ghost" icon={Users} onClick={() => setIncluded(j)} aria-label="Guests in this job">Guests</Btn>
                {isAdmin && <>
                  <Btn size="sm" tone="ghost" icon={Play} busy={busy(`run:${j.id}`)} onClick={() => void runNow(j)}>Run now</Btn>
                  <Btn size="sm" busy={busy(`en:${j.id}`)} onClick={() => void toggle(j)}>{j.enabled ? 'Disable' : 'Enable'}</Btn>
                  <Btn size="sm" tone="ghost" icon={Pencil} onClick={() => setEdit(j)} aria-label="Edit job">Edit</Btn>
                  <Btn size="sm" tone="ghost" icon={Trash2} busy={busy(`rm:${j.id}`)} onClick={() => void remove(j)} aria-label="Remove job">Remove</Btn>
                </>}
              </>}
            />
          </Section>

          <Section title="Guests without a backup job" description="VMs and containers no enabled job covers.">
            {q.data!.not_backed_up.length
              ? <ul className="flex flex-wrap gap-2">{q.data!.not_backed_up.map((g) => <li key={g.vmid}><Pill tone="amber">{guestLabel(g)}</Pill></li>)}</ul>
              : <Empty>Every guest is in a backup job.</Empty>}
          </Section>
        </>
      )}
      {edit && q.data && <JobDialog job={edit === 'new' ? null : edit} data={q.data} addAlert={addAlert} onClose={() => setEdit(null)} />}
      {included && <IncludedDialog job={included} onClose={() => setIncluded(null)} />}
    </AdminPage>
  );
};

const jobBody = (j: Job) => ({
  schedule: j.schedule, storage: j.storage, node: j.node ?? '', selection: j.selection, vmids: j.vmids, pool: j.pool ?? '',
  mode: j.mode, compress: j.compress, enabled: j.enabled, comment: j.comment ?? '', notes_template: j.notes_template ?? '',
  mailto: j.mailto ?? '', mailnotification: j.mailnotification ?? 'always', notification_mode: j.notification_mode ?? '',
  prune_backups: j.prune_backups, repeat_missed: j.repeat_missed, digest: j.digest,
});

const JobDialog = ({ job, data, addAlert, onClose }: { job: Job | null; data: BackupData; addAlert: AddAlert; onClose: () => void }) => {
  const [f, setF] = useState(() => job ? jobBody(job) : {
    schedule: 'sun 01:00', storage: data.storages[0] ?? '', node: '', selection: 'all' as Job['selection'], vmids: [] as number[],
    pool: '', mode: 'snapshot', compress: 'zstd', enabled: true, comment: '', notes_template: '{{guestname}}', mailto: '',
    mailnotification: 'always', notification_mode: '', prune_backups: {} as Record<string, number>, repeat_missed: false,
    digest: undefined as string | undefined,
  });
  const { run, busy } = usePveAction(addAlert);
  const set = <K extends keyof typeof f>(k: K, v: (typeof f)[K]) => setF({ ...f, [k]: v });
  const nodes = [...new Set(data.guests.map((g) => g.node).filter(Boolean))] as string[];
  const pick = f.selection === 'include' || f.selection === 'exclude';

  const save = async () => {
    const ok = await run('save', () => job ? api.put(`/pve/datacenter/backup/${enc(job.id)}`, f) : api.post('/pve/datacenter/backup', f), {
      success: job ? 'Backup job saved' : 'Backup job created', failure: 'Save failed', invalidate: [['dc-backup']],
    });
    if (ok) onClose();
  };

  return (
    <FormDialog title={job ? 'Edit backup job' : 'New backup job'} submitLabel={job ? 'Save' : 'Create'} onClose={onClose} onSubmit={save} busy={busy('save')} wide>
      <div className="lp-pa-form">
        <Field label="Schedule" hint="Calendar event: daily, sun 01:00, mon..fri 21:00, *-*-* 03:30">
          <input className={inputCls} required list="lp-pa-schedules" value={f.schedule} onChange={(e) => set('schedule', e.target.value)} />
          <datalist id="lp-pa-schedules">{SCHEDULES.map((s) => <option key={s} value={s} />)}</datalist>
        </Field>
        <Field label="Storage">
          <select className={inputCls} required value={f.storage} onChange={(e) => set('storage', e.target.value)}>
            {data.storages.map((s) => <option key={s} value={s}>{s}</option>)}
          </select>
        </Field>
        <Field label="Node" hint="Only guests on this node">
          <select className={inputCls} value={f.node} onChange={(e) => set('node', e.target.value)}>
            <option value="">All nodes</option>{nodes.map((n) => <option key={n} value={n}>{n}</option>)}
          </select>
        </Field>
        <Field label="Selection">
          <select className={inputCls} value={f.selection} onChange={(e) => set('selection', e.target.value as Job['selection'])}>
            {Object.entries(SELECTION).map(([k, l]) => <option key={k} value={k} disabled={k === 'pool' && !data.pools.length}>{l}</option>)}
          </select>
        </Field>
        {f.selection === 'pool' && (
          <Field label="Pool">
            <select className={inputCls} required value={f.pool} onChange={(e) => set('pool', e.target.value)}>
              <option value="" disabled>Pick a pool</option>{data.pools.map((p) => <option key={p} value={p}>{p}</option>)}
            </select>
          </Field>
        )}
        {pick && (
          <fieldset className="lp-pa-field lp-pa-field-wide">
            <legend className="lp-pa-field-label mb-1">{f.selection === 'include' ? 'Back up' : 'Leave out'}</legend>
            {data.guests.length ? (
              <div className="grid gap-1.5 grid-cols-[repeat(auto-fill,minmax(14rem,1fr))] max-h-48 overflow-y-auto">
                {data.guests.filter((g) => !f.node || g.node === f.node).map((g) => (
                  <Check key={g.vmid} label={guestLabel(g)} checked={f.vmids.includes(g.vmid)}
                         onChange={(on) => set('vmids', on ? [...f.vmids, g.vmid] : f.vmids.filter((x) => x !== g.vmid))} />
                ))}
              </div>
            ) : <Empty>No guests.</Empty>}
          </fieldset>
        )}
        <Field label="Mode" hint="Snapshot: no downtime. Stop: cleanest, shuts the guest down.">
          <select className={inputCls} value={f.mode} onChange={(e) => set('mode', e.target.value)}>
            {data.modes.map((m) => <option key={m} value={m}>{MODE[m] ?? m}</option>)}
          </select>
        </Field>
        <Field label="Compression">
          <select className={inputCls} value={f.compress} onChange={(e) => set('compress', e.target.value)}>
            {data.compress.map((c) => <option key={c} value={c}>{COMPRESS[c] ?? c}</option>)}
          </select>
        </Field>
        <Field label="Email to" hint="Optional, comma-separated">
          <input className={inputCls} value={f.mailto} onChange={(e) => set('mailto', e.target.value)} placeholder="ops@example.com" />
        </Field>
        {f.mailto && (
          <Field label="Send email">
            <select className={inputCls} value={f.mailnotification} onChange={(e) => set('mailnotification', e.target.value)}>
              <option value="always">Always</option><option value="failure">On failure only</option>
            </select>
          </Field>
        )}
        <Field label="Comment"><input className={inputCls} maxLength={200} value={f.comment} onChange={(e) => set('comment', e.target.value)} /></Field>
        <Field label="Backup notes" hint="Template: {{guestname}}, {{node}}, {{vmid}}, {{cluster}}">
          <input className={inputCls} maxLength={1024} value={f.notes_template} onChange={(e) => set('notes_template', e.target.value)} />
        </Field>
        <Check label="Enabled" checked={f.enabled} onChange={(v) => set('enabled', v)} />
        <Check label="Run missed jobs" checked={f.repeat_missed} onChange={(v) => set('repeat_missed', v)} hint="If the node was off at the scheduled time, run when it's back." />
        <RetentionFields value={f.prune_backups} onChange={(v) => set('prune_backups', v)} />
        {f.mode === 'stop' && <div className="lp-pa-field-wide"><Note tone="warn">Stop mode shuts running guests down for the backup and starts them again afterwards.</Note></div>}
      </div>
    </FormDialog>
  );
};

const IncludedDialog = ({ job, onClose }: { job: Job; onClose: () => void }) => {
  const q = usePveQuery<{ guests: { vmid: number; name?: string; type?: string; volumes: { id: string; name?: string; included: boolean; reason?: string }[] }[] }>(
    ['dc-backup-included', job.id], `/pve/datacenter/backup/${enc(job.id)}/included`);
  return (
    <FormDialog title={`Guests in the job (${job.schedule})`} submitLabel="Close" onSubmit={onClose} onClose={onClose} wide info>
      {q.isLoading ? <Loading /> : q.error ? <Note tone="error">{errorText(q.error)}</Note> : !q.data?.guests.length ? <Empty>The job covers no guests right now.</Empty> : (
        <ul className="space-y-3">
          {q.data.guests.map((g) => (
            <li key={g.vmid}>
              <p className="text-sm font-semibold text-gray-900">{guestLabel(g)}</p>
              <ul className="mt-1 space-y-0.5">
                {g.volumes.map((v) => (
                  <li key={v.id} className="text-xs text-gray-600 flex flex-wrap gap-2">
                    <code>{v.id}</code>{v.name && <span>{v.name}</span>}
                    <Pill tone={v.included ? 'green' : 'gray'}>{v.included ? 'Included' : 'Excluded'}</Pill>
                    {v.reason && <span className="text-gray-500">{v.reason}</span>}
                  </li>
                ))}
              </ul>
            </li>
          ))}
        </ul>
      )}
    </FormDialog>
  );
};

export default BackupView;
