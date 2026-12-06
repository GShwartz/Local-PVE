import { useId, useState } from 'react';
import { Check, Field, FormDialog, Note, fmtBytes, inputCls } from '../../ui';
import type { CreateOnDeviceBody, CreateZfsBody, Disk } from './disksApi';
import { COMPRESSION, RAID_LABELS, RAID_LEVELS, RAID_MIN, ashiftProblem, isDraid, nameProblem, raidProblem } from './disksForm';
import { ErrorText, NoFreeDisks, TaskWait, useValidity } from './dialogs';

/*
 * Create dialogs: a volume group / thin pool / directory on one unused disk, and a ZFS pool on several. Only the
 * disks the backend reports as free are offered; with none, the dialog says so instead of showing a form.
 */

const diskLabel = (d: Disk) =>
  `${d.devpath} · ${fmtBytes(d.size)}${d.model ? ` · ${d.model}` : ''}${d.serial && d.serial !== 'unknown' ? ` (${d.serial})` : ''}`;

const KIND_TEXT = {
  lvm: { title: 'Create: Volume Group', what: 'A volume group', hint: 'Becomes an LVM storage for VM and container disks.' },
  lvmthin: { title: 'Create: Thin Pool', what: 'A thin pool or volume group', hint: 'A volume group and a thin pool of the same name; thin-provisioned disks and snapshots.' },
  directory: { title: 'Create: Directory', what: 'A directory', hint: 'Formatted and mounted under /mnt/pve/<name>; holds ISO images, backups and disk files.' },
} as const;

export const CreateOnDeviceDialog = ({
  kind, freeDisks, taken, storageIds, busy, onSubmit, onClose,
}: {
  kind: 'lvm' | 'lvmthin' | 'directory';
  freeDisks: Disk[];
  /** Names already used by this kind (volume groups, thin pools, directories). */
  taken: string[];
  /** Storage ids in the datacenter (a new storage can't reuse one). */
  storageIds: string[];
  busy?: boolean;
  onSubmit: (body: CreateOnDeviceBody) => void | Promise<void>;
  onClose: () => void;
}) => {
  const t = KIND_TEXT[kind];
  const id = useId();
  const [device, setDevice] = useState(freeDisks.length === 1 ? freeDisks[0].devpath : '');
  const [name, setName] = useState('');
  const [fs, setFs] = useState<'ext4' | 'xfs'>('ext4');
  const [addStorage, setAddStorage] = useState(true);

  const devMsg = device ? '' : 'Pick an unused disk.';
  let nameMsg = nameProblem(name, { taken, what: t.what });
  if (!nameMsg && addStorage && storageIds.some((s) => s.toLowerCase() === name.trim().toLowerCase())) {
    nameMsg = `A storage named '${name.trim()}' already exists: untick "Add storage" or pick another name.`;
  }
  const devRef = useValidity<HTMLSelectElement>(devMsg, `${id}-dev-err`);
  const nameRef = useValidity<HTMLInputElement>(nameMsg, `${id}-name-err`);

  if (!freeDisks.length) return <NoFreeDisks title={t.title} onClose={onClose} />;
  return (
    <FormDialog title={t.title} submitLabel="Create" busy={busy} onClose={onClose}
                onSubmit={() => onSubmit({ device, name: name.trim(), add_storage: addStorage, ...(kind === 'directory' ? { filesystem: fs } : {}) })}>
      <p className="text-sm text-gray-600">{t.hint}</p>
      <div className="lp-pa-form">
        <Field label="Disk" hint="Only unused disks are listed.">
          <select ref={devRef} className={inputCls} value={device} onChange={(e) => setDevice(e.target.value)} required>
            <option value="">Pick a disk…</option>
            {freeDisks.map((d) => <option key={d.devpath} value={d.devpath}>{diskLabel(d)}</option>)}
          </select>
          <ErrorText id={`${id}-dev-err`}>{devMsg}</ErrorText>
        </Field>
        <Field label="Name" hint="Letters, digits, - _ . (also the storage id).">
          <input ref={nameRef} className={inputCls} value={name} onChange={(e) => setName(e.target.value)} required
                 autoComplete="off" spellCheck={false} autoCapitalize="off" maxLength={64} />
          <ErrorText id={`${id}-name-err`}>{nameMsg}</ErrorText>
        </Field>
        {kind === 'directory' && (
          <Field label="Filesystem">
            <select className={inputCls} value={fs} onChange={(e) => setFs(e.target.value as 'ext4' | 'xfs')}>
              <option value="ext4">ext4</option>
              <option value="xfs">xfs</option>
            </select>
          </Field>
        )}
        <div className="lp-pa-field-wide">
          <Check label="Add storage" checked={addStorage} onChange={setAddStorage}
                 hint="Also add it to the datacenter's storage list, usable on this node." />
        </div>
      </div>
      <Note tone="warn"><p>Everything on the disk you pick is erased.</p></Note>
      <TaskWait busy={busy} what="Creating" />
    </FormDialog>
  );
};

export const CreateZfsDialog = ({
  freeDisks, taken, storageIds, busy, onSubmit, onClose,
}: {
  freeDisks: Disk[];
  taken: string[];
  storageIds: string[];
  busy?: boolean;
  onSubmit: (body: CreateZfsBody) => void | Promise<void>;
  onClose: () => void;
}) => {
  const id = useId();
  const [name, setName] = useState('');
  const [level, setLevel] = useState<string>(freeDisks.length >= 2 ? 'mirror' : 'single');
  const [compression, setCompression] = useState('on');
  const [ashift, setAshift] = useState('12');
  const [addStorage, setAddStorage] = useState(true);
  const [devices, setDevices] = useState<string[]>(freeDisks.length === 1 ? [freeDisks[0].devpath] : []);
  const [draidData, setDraidData] = useState('');
  const [draidSpares, setDraidSpares] = useState('');

  const draid = isDraid(level);
  const dData = draid && draidData.trim() !== '' ? Number(draidData) : null;
  const dSpares = draid && draidSpares.trim() !== '' ? Number(draidSpares) : null;
  let nameMsg = nameProblem(name, { zfs: true, taken, what: 'A ZFS pool' });
  if (!nameMsg && addStorage && storageIds.some((s) => s.toLowerCase() === name.trim().toLowerCase())) {
    nameMsg = `A storage named '${name.trim()}' already exists: untick "Add storage" or pick another name.`;
  }
  const raidMsg = raidProblem(level, devices.length, dData, dSpares);
  const ashiftMsg = ashiftProblem(ashift);
  const nameRef = useValidity<HTMLInputElement>(nameMsg, `${id}-name-err`);
  const levelRef = useValidity<HTMLSelectElement>(raidMsg, `${id}-raid-err`);
  const ashiftRef = useValidity<HTMLInputElement>(ashiftMsg, `${id}-ashift-err`);

  if (!freeDisks.length) return <NoFreeDisks title="Create: ZFS" onClose={onClose} />;
  const toggle = (dev: string, on: boolean) => setDevices((ds) => (on ? [...ds, dev] : ds.filter((d) => d !== dev)));
  return (
    <FormDialog title="Create: ZFS" submitLabel="Create" busy={busy} onClose={onClose} wide
                onSubmit={() => onSubmit({
                  name: name.trim(), raidlevel: level, devices, ashift: Number(ashift), compression, add_storage: addStorage,
                  ...(draid && dData != null ? { draid_data: dData } : {}),
                  ...(draid && dSpares != null ? { draid_spares: dSpares } : {}),
                })}>
      <div className="lp-pa-form">
        <Field label="Name">
          <input ref={nameRef} className={inputCls} value={name} onChange={(e) => setName(e.target.value)} required
                 autoComplete="off" spellCheck={false} autoCapitalize="off" maxLength={64} />
          <ErrorText id={`${id}-name-err`}>{nameMsg}</ErrorText>
        </Field>
        <Field label="RAID level" hint={`Needs at least ${RAID_MIN[level as keyof typeof RAID_MIN] ?? 1} disk(s).`}>
          <select ref={levelRef} className={inputCls} value={level} onChange={(e) => setLevel(e.target.value)}>
            {RAID_LEVELS.map((l) => <option key={l} value={l}>{RAID_LABELS[l]}</option>)}
          </select>
          <ErrorText id={`${id}-raid-err`}>{raidMsg}</ErrorText>
        </Field>
        <Field label="Compression">
          <select className={inputCls} value={compression} onChange={(e) => setCompression(e.target.value)}>
            {COMPRESSION.map((c) => <option key={c} value={c}>{c}</option>)}
          </select>
        </Field>
        <Field label="ashift" hint="Sector size exponent: 12 = 4 KiB (most disks), 9 = 512 B.">
          <input ref={ashiftRef} className={inputCls} type="number" inputMode="numeric" min={9} max={16} step={1}
                 value={ashift} onChange={(e) => setAshift(e.target.value)} required />
          <ErrorText id={`${id}-ashift-err`}>{ashiftMsg}</ErrorText>
        </Field>
        {draid && (
          <>
            <Field label="dRAID data devices" hint="Per redundancy group (optional).">
              <input className={inputCls} type="number" inputMode="numeric" min={1} step={1} value={draidData}
                     onChange={(e) => setDraidData(e.target.value)} />
            </Field>
            <Field label="dRAID spares" hint="Distributed spares (optional).">
              <input className={inputCls} type="number" inputMode="numeric" min={0} step={1} value={draidSpares}
                     onChange={(e) => setDraidSpares(e.target.value)} />
            </Field>
          </>
        )}
        <div className="lp-pa-field-wide">
          <Check label="Add storage" checked={addStorage} onChange={setAddStorage}
                 hint="Also add the pool to the datacenter's storage list." />
        </div>
      </div>
      <fieldset className="lp-pdk-devices">
        <legend className="lp-pa-field-label">Disks <span className="lp-pa-field-hint">(only unused disks are listed)</span></legend>
        {freeDisks.map((d) => (
          <Check key={d.devpath} label={diskLabel(d)} checked={devices.includes(d.devpath)} onChange={(on) => toggle(d.devpath, on)} />
        ))}
        <p className="lp-pa-field-hint" aria-live="polite">
          {devices.length} selected{raidMsg ? ` · ${raidMsg}` : ''}
        </p>
      </fieldset>
      <Note tone="warn"><p>Everything on the disks you pick is erased.</p></Note>
      <TaskWait busy={busy} what="Creating" />
    </FormDialog>
  );
};
