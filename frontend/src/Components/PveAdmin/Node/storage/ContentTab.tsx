import { useEffect, useId, useMemo, useState } from 'react';
import { CloudDownload, Lock, LockOpen, NotebookPen, PackageOpen, RotateCcw, Search, Trash2, Upload } from 'lucide-react';
import { useAccess } from '../../../../access';
import { useOverview, usePveAction, type AddAlert } from '../../pveAdminApi';
import { Btn, Check, DataTable, Field, FormDialog, LoadError, Loading, Note, Pill, Section, fmtBytes, fmtTime, inputCls, useConfirm, type Column } from '../../ui';
import {
  api, key, useContent, volPath, base, type ContentType, type StorageSummary, type UploadContent, type Volume,
} from './storageApi';
import UploadDialog from './UploadDialog';
import DownloadUrlDialog from './DownloadUrlDialog';
import CatalogDialog from './CatalogDialog';

/*
 * One content tab (Backups, VM Disks, CT Volumes, ISO Images, CT Templates, Import, Snippets): a table of the
 * storage's volumes of that type plus the admin actions that fit it. Long Proxmox tasks (delete, upload, restore)
 * keep their control busy until the task ends (usePveAction waits for the UPID), then the list reloads.
 */
const META: Record<ContentType, { title: string; description: string; empty: string; upload?: UploadContent }> = {
  backup: { title: 'Backups', description: 'vzdump backups of VMs and containers on this storage.', empty: 'No backups on this storage.' },
  images: { title: 'VM Disks', description: 'VM disk images. A disk a guest still uses (attached, detached as unusedN, or in a snapshot) can’t be deleted here.', empty: 'No VM disks on this storage.' },
  rootdir: { title: 'CT Volumes', description: 'Container root and mount-point volumes. A volume a container still uses can’t be deleted here.', empty: 'No container volumes on this storage.' },
  iso: { title: 'ISO Images', description: 'Installer and live images for VM CD/DVD drives.', empty: 'No ISO images yet.', upload: 'iso' },
  vztmpl: { title: 'CT Templates', description: 'Container templates for creating LXC containers.', empty: 'No container templates yet.', upload: 'vztmpl' },
  import: { title: 'Import', description: 'Disk images and OVA appliances to import into new VMs.', empty: 'Nothing to import yet.', upload: 'import' },
  snippets: { title: 'Snippets', description: 'Cloud-Init and hook-script files.', empty: 'No snippets on this storage.' },
};

const STATE_PILL: Record<string, { label: string; tone: 'gray' | 'green' | 'red' | 'amber' | 'blue' }> = {
  'in-use': { label: 'In use', tone: 'blue' },
  unused: { label: 'Detached', tone: 'amber' },
  snapshot: { label: 'In a snapshot', tone: 'amber' },
  base: { label: 'Clone base', tone: 'blue' },
  unknown: { label: 'Unknown', tone: 'gray' },
  stray: { label: 'Not used', tone: 'green' },
  orphan: { label: 'Orphaned', tone: 'green' },
};

const guestLabel = (type?: string | null, vmid?: number | null) => (vmid == null ? '—' : `${type === 'lxc' ? 'CT' : 'VM'} ${vmid}`);

const ContentTab = ({ node, storage, content, summary, addAlert }: {
  node: string; storage: string; content: ContentType; summary: StorageSummary; addAlert: AddAlert;
}) => {
  const meta = META[content];
  const { isAdmin } = useAccess();
  const q = useContent(node, storage, content);
  const { run, busy } = usePveAction(addAlert);
  const [dialog, confirm] = useConfirm();
  const [filter, setFilter] = useState('');
  const [open, setOpen] = useState<null | 'upload' | 'download' | 'catalog'>(null);
  const [notesFor, setNotesFor] = useState<Volume | null>(null);
  const [restoreFor, setRestoreFor] = useState<Volume | null>(null);
  const searchId = useId();
  const inv = [key(node, storage), ['overview']];
  const adminTitle = isAdmin ? undefined : 'Only an administrator can change this';

  const rows = useMemo(() => {
    const f = filter.trim().toLowerCase();
    const all = q.data ?? [];
    return f ? all.filter((r) => `${r.name} ${r.notes ?? ''} ${r.vmid ?? ''} ${r.usage?.owner?.name ?? ''}`.toLowerCase().includes(f)) : all;
  }, [q.data, filter]);
  const totalSize = (q.data ?? []).reduce((n, r) => n + (r.size ?? 0), 0);

  const remove = async (v: Volume) => {
    const extra = content === 'backup'
      ? <>The backup of {guestLabel(v.guest_type, v.vmid)} from {fmtTime(v.ctime)} is gone for good.</>
      : content === 'images' || content === 'rootdir'
        ? <>{v.usage?.reason} The data on it is gone for good.</>
        : <>The file is removed from {storage}. VMs that still point a CD drive at it won’t start until you change the drive.</>;
    if (!(await confirm({ title: `Delete ${v.name}?`, confirmLabel: 'Delete', message: <><p className="font-mono text-xs break-all mb-2">{v.volid}</p>{extra}</> }))) return;
    await run(`rm:${v.volid}`, () => api.delete(volPath(node, storage, v.volid)),
      { node, success: `${v.name} deleted`, failure: `Couldn't delete ${v.name}`, invalidate: inv });
  };

  const toggleProtect = (v: Volume) =>
    run(`prot:${v.volid}`, () => api.put(volPath(node, storage, v.volid), { protected: !v.protected }),
      { success: v.protected ? `${v.name} is no longer protected` : `${v.name} is protected`, failure: 'Change failed', invalidate: inv });

  const columns: Column<Volume>[] = [{
    key: 'name', label: 'Name',
    render: (v) => (
      <span className="lp-pst-name">
        <span className="lp-pst-file" title={v.volid}>{v.name}</span>
        {v.notes && <span className="lp-pst-notes">{v.notes}</span>}
      </span>
    ),
  }];
  if (content === 'backup') {
    columns.push(
      { key: 'guest', label: 'Guest', className: 'whitespace-nowrap', render: (v) => guestLabel(v.guest_type, v.vmid) },
      { key: 'ctime', label: 'Date', render: (v) => fmtTime(v.ctime) },
      { key: 'size', label: 'Size', numeric: true, className: 'whitespace-nowrap', render: (v) => `${v.approximate ? '≈ ' : ''}${fmtBytes(v.size)}` },
      { key: 'format', label: 'Format' },
      {
        key: 'flags', label: 'State',
        render: (v) => (
          <span className="lp-pst-pills">
            {v.protected ? <Pill tone="blue"><Lock size={11} aria-hidden="true" />Protected</Pill> : <Pill>Not protected</Pill>}
            {v.encrypted && <Pill tone="green">Encrypted</Pill>}
            {v.verification && <Pill tone={v.verification === 'ok' ? 'green' : 'red'}>Verify: {v.verification}</Pill>}
          </span>
        ),
      },
    );
  } else if (content === 'images' || content === 'rootdir') {
    columns.push(
      {
        key: 'owner', label: 'Owner',
        render: (v) => v.usage?.owner
          ? <span>{guestLabel(v.usage.owner.type, v.vmid)}{v.usage.owner.name ? <span className="text-gray-500"> · {v.usage.owner.name}</span> : null}</span>
          : v.vmid != null ? <span className="text-gray-500">{`ID ${v.vmid} (no guest)`}</span> : '—',
      },
      { key: 'size', label: 'Size', numeric: true, className: 'whitespace-nowrap', render: (v) => fmtBytes(v.size) },
      { key: 'format', label: 'Format' },
      {
        key: 'usage', label: 'Usage',
        render: (v) => {
          const p = STATE_PILL[v.usage?.state ?? 'unknown'] ?? STATE_PILL.unknown;
          return (
            <span className="lp-pst-usage-cell">
              <Pill tone={p.tone}>{p.label}</Pill>
              <span className="lp-pst-reason">{v.usage?.reason}</span>
            </span>
          );
        },
      },
    );
  } else {
    columns.push(
      { key: 'size', label: 'Size', numeric: true, className: 'whitespace-nowrap', render: (v) => fmtBytes(v.size) },
      { key: 'format', label: 'Format' },
      { key: 'ctime', label: 'Date', render: (v) => fmtTime(v.ctime) },
    );
  }

  const actions = (v: Volume) => {
    const canDelete = content === 'backup' ? !v.protected : content === 'images' || content === 'rootdir' ? !!v.usage?.deletable : true;
    const why = !isAdmin ? adminTitle
      : content === 'backup' && v.protected ? 'Protected: remove the protection first'
        : (content === 'images' || content === 'rootdir') && !v.usage?.deletable ? v.usage?.reason : `Delete ${v.name}`;
    return (
      <>
        {content === 'backup' && (
          <>
            <Btn size="sm" tone="ghost" icon={NotebookPen} disabled={!isAdmin} title={adminTitle ?? 'Edit the notes'}
                 aria-label={`Notes of ${v.name}`} onClick={() => setNotesFor(v)}>Notes</Btn>
            <Btn size="sm" tone="ghost" icon={v.protected ? LockOpen : Lock} disabled={!isAdmin} busy={busy(`prot:${v.volid}`)}
                 title={adminTitle ?? (v.protected ? 'Allow deleting and pruning it again' : 'Keep it from being deleted or pruned')}
                 aria-label={`${v.protected ? 'Unprotect' : 'Protect'} ${v.name}`} onClick={() => void toggleProtect(v)}>
              {v.protected ? 'Unprotect' : 'Protect'}
            </Btn>
            <Btn size="sm" tone="ghost" icon={RotateCcw} disabled={!isAdmin || !v.guest_type}
                 title={adminTitle ?? (v.guest_type ? 'Restore it as a new guest' : "Can't tell whether it is a VM or a container")}
                 aria-label={`Restore ${v.name}`} onClick={() => setRestoreFor(v)}>Restore</Btn>
          </>
        )}
        <Btn size="sm" tone="ghost" icon={Trash2} disabled={!isAdmin || !canDelete} busy={busy(`rm:${v.volid}`)}
             title={why} aria-label={`Delete ${v.name}`} onClick={() => void remove(v)}>Delete</Btn>
      </>
    );
  };

  const canUpload = meta.upload && summary.content.includes(meta.upload);
  return (
    <>
      <Section
        title={meta.title}
        description={meta.description}
        flush
        actions={(
          <>
            {canUpload && (
              <>
                <Btn icon={Upload} size="sm" disabled={!isAdmin} title={adminTitle ?? `Upload a file from this computer`} onClick={() => setOpen('upload')}>Upload</Btn>
                <Btn icon={CloudDownload} size="sm" disabled={!isAdmin} title={adminTitle ?? 'The node downloads it from a URL'} onClick={() => setOpen('download')}>Download from URL</Btn>
              </>
            )}
            {content === 'vztmpl' && (
              <Btn icon={PackageOpen} size="sm" disabled={!isAdmin} title={adminTitle ?? 'Download from the Proxmox template catalog'} onClick={() => setOpen('catalog')}>Templates</Btn>
            )}
          </>
        )}
      >
        {(q.data?.length ?? 0) > 6 && (
          <div className="lp-pst-toolbar">
            <label htmlFor={searchId} className="sr-only">Filter {meta.title.toLowerCase()}</label>
            <Search size={14} aria-hidden="true" className="text-gray-400" />
            <input id={searchId} type="search" className={inputCls} placeholder="Filter by name, notes or ID" value={filter}
                   onChange={(e) => setFilter(e.target.value)} />
            <span className="lp-pst-count" role="status">{rows.length} of {q.data?.length}</span>
          </div>
        )}
        {q.error ? <div className="lp-pa-section-body"><LoadError error={q.error} what={`the ${meta.title.toLowerCase()} of ${storage}`} privilege="Datastore.Audit" path={`/storage/${storage}`} /></div>
          : q.isLoading ? <div className="lp-pa-section-body"><Loading /></div> : (
            <DataTable caption={`${meta.title} on ${storage}`} columns={columns} rows={rows} rowKey={(v) => v.volid}
                       empty={filter ? 'Nothing matches the filter.' : meta.empty} actions={actions} />
          )}
        {!!q.data?.length && (
          <p className="lp-pst-foot">{q.data.length} item{q.data.length === 1 ? '' : 's'} · {fmtBytes(totalSize)}</p>
        )}
      </Section>
      {dialog}
      {open === 'upload' && meta.upload && (
        <UploadDialog node={node} storage={storage} content={meta.upload} addAlert={addAlert} onClose={() => setOpen(null)} />
      )}
      {open === 'download' && meta.upload && (
        <DownloadUrlDialog node={node} storage={storage} content={meta.upload} addAlert={addAlert} onClose={() => setOpen(null)} />
      )}
      {open === 'catalog' && <CatalogDialog node={node} storage={storage} addAlert={addAlert} onClose={() => setOpen(null)} />}
      {notesFor && <NotesDialog node={node} storage={storage} volume={notesFor} addAlert={addAlert} onClose={() => setNotesFor(null)} />}
      {restoreFor && <RestoreDialog node={node} storage={storage} volume={restoreFor} addAlert={addAlert} onClose={() => setRestoreFor(null)} />}
    </>
  );
};

// ── Backup notes ────────────────────────────────────────────────────────────
const NotesDialog = ({ node, storage, volume, addAlert, onClose }: {
  node: string; storage: string; volume: Volume; addAlert: AddAlert; onClose: () => void;
}) => {
  const { run, busy } = usePveAction(addAlert);
  const [notes, setNotes] = useState<string | null>(null);
  const [loadErr, setLoadErr] = useState<unknown>(null);
  const id = useId();
  useEffect(() => {
    let live = true;
    api.get<{ notes?: string }>(volPath(node, storage, volume.volid))
      .then((r) => { if (live) setNotes(r.data?.notes ?? ''); })
      .catch((e) => { if (live) { setLoadErr(e); setNotes(volume.notes ?? ''); } });
    return () => { live = false; };
  }, [node, storage, volume.volid, volume.notes]);
  return (
    <FormDialog
      title={`Notes of ${volume.name}`}
      busy={busy('notes')}
      onClose={onClose}
      onSubmit={async () => {
        if (await run('notes', () => api.put(volPath(node, storage, volume.volid), { notes: notes ?? '' }),
          { success: 'Notes saved', failure: "Couldn't save the notes", invalidate: [key(node, storage)] })) onClose();
      }}
    >
      {loadErr ? <Note tone="warn">Couldn’t load the full notes; only the first line is shown.</Note> : null}
      {notes == null ? <Loading /> : (
        <Field label="Notes" hint="Shown in the backup list (first line) and in Proxmox." wide>
          <textarea id={id} className={inputCls} rows={6} value={notes} maxLength={65536} onChange={(e) => setNotes(e.target.value)} />
        </Field>
      )}
    </FormDialog>
  );
};

// ── Restore to a new guest ──────────────────────────────────────────────────
const RestoreDialog = ({ node, storage, volume, addAlert, onClose }: {
  node: string; storage: string; volume: Volume; addAlert: AddAlert; onClose: () => void;
}) => {
  const { run, busy } = usePveAction(addAlert);
  const overview = useOverview();
  const want = volume.guest_type === 'lxc' ? 'rootdir' : 'images';
  const targets = (overview.data?.storages?.[node] ?? []).filter((s) => s.content.includes(want) && s.active);
  const [vmid, setVmid] = useState('');
  const [target, setTarget] = useState('');
  const [unique, setUnique] = useState(true);
  const [start, setStart] = useState(false);
  const kind = volume.guest_type === 'lxc' ? 'container' : 'VM';
  return (
    <FormDialog
      title={`Restore ${volume.name}`}
      submitLabel={`Restore as a new ${kind}`}
      busy={busy('restore')}
      onClose={onClose}
      onSubmit={async () => {
        let newId: number | undefined;
        const ok = await run('restore', async () => {
          const r = await api.post<{ upid: string; vmid: number }>(`${base(node, storage)}/restore`, {
            volid: volume.volid, vmid: vmid ? Number(vmid) : undefined, target_storage: target || undefined, unique, start,
          });
          newId = r.data.vmid;
          return r;
        }, { node, success: `Restored as ${kind} ${vmid || 'with the next free ID'}`, failure: 'Restore failed',
             invalidate: [['overview']] });
        if (ok) {
          if (newId) addAlert(`${volume.name} is now ${kind} ${newId}`, 'info');
          onClose();
        }
      }}
    >
      <Note>
        This creates a <strong>new</strong> {kind} from the backup of {guestLabel(volume.guest_type, volume.vmid)}. An existing
        guest is never overwritten: an ID that is taken is refused.
      </Note>
      <div className="lp-pa-form">
        <Field label="New ID" hint="Empty = the next free ID.">
          <input className={inputCls} type="number" min={100} max={999999999} step={1} value={vmid} onChange={(e) => setVmid(e.target.value)}
                 placeholder="Next free" inputMode="numeric" />
        </Field>
        <Field label="Target storage" hint={`Where the ${kind}'s disks go.`}>
          <select className={inputCls} value={target} onChange={(e) => setTarget(e.target.value)}>
            <option value="">As in the backup</option>
            {targets.map((s) => <option key={s.storage} value={s.storage}>{s.storage}</option>)}
          </select>
        </Field>
      </div>
      <Check label="Unique (new MAC addresses and IDs)" checked={unique} onChange={setUnique}
             hint="Keep it on when the original guest still exists, so the two don't clash on the network." />
      <Check label={`Start the ${kind} when the restore is done`} checked={start} onChange={setStart} />
    </FormDialog>
  );
};

export default ContentTab;
