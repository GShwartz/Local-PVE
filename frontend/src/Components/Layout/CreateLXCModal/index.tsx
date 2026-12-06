import { useEffect, useId, useMemo, useRef, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { Box, Cpu, Eye, EyeOff, HardDrive, Globe, KeyRound, Loader2, Settings2, ShieldCheck, X } from 'lucide-react';
import '../../../CSS/create-lxc.css';
import { useUserInvalidAria } from '../../Settings/AgentsSettings';
import { buildNodeOptions } from '../CreateVMModal/useVMFormState';
import TemplatePicker from './TemplatePicker';
import LxcNetworkCard from './LxcNetworkCard';
import DockerCard from './DockerCard';
import { ErrorText, Switch, ValidatedInput, useValidity } from './fields';
import { createContainer, errorText, useLxcStorages, waitForDeploy, waitForTask } from './lxcApi';
import {
  LIMITS, effectiveSecurity, formatBytes, hasProblems, hostnames, initialLxcState, lxcProblems, toBodies,
  type DockerState, type LxcFormState,
} from './lxcForm';

/*
 * Create LXC Container (sidebar → VM Management). A native modal <dialog> (top layer, inert page, Esc, focus back
 * on the sidebar button), mounted only while open, so the password never outlives it.
 *
 * Left: identity, template (+ the Proxmox catalog), network. Right: resources and root disk, security, login,
 * options, and an optional Dockerfile to deploy (DockerCard). One POST /lxc/{node} per container; the dialog closes once Proxmox has accepted them, and each task is
 * then followed in the background (navbar alerts) and the dashboard's Containers list is refreshed. The backend
 * checks everything again and needs `ct.create`.
 */

const CPU_PRESETS = [1, 2, 4, 8];
const MEM_PRESETS = [512, 1024, 2048, 4096];
const SWAP_PRESETS = [0, 512, 1024, 2048];
const mib = (m: number) => (m >= 1024 ? `${m / 1024} GiB` : `${m} MiB`);

interface Props {
  node: string;
  onClose: () => void;
  addAlert: (message: string, type: string) => void;
}

const NumberWithPresets = ({ id, label, unit, value, min, max, presets, format, onChange }: {
  id: string; label: string; unit: string; value: number; min: number; max: number; presets: number[];
  format: (n: number) => string; onChange: (n: number) => void;
}) => (
  <div className="lp-lxc-field">
    <div className="flex items-end justify-between gap-2">
      <label className="lp-lxc-label" htmlFor={id}>{label}</label>
      <span className="lp-lxc-unit">
        <input id={id} type="number" min={min} max={max} step={1} required className="lp-lxc-input lp-lxc-num"
          value={Number.isFinite(value) ? value : ''} data-error={`${id}-err`}
          onChange={(e) => onChange(e.target.value === '' ? NaN : Number(e.target.value))} />
        <span aria-hidden="true">{unit}</span>
      </span>
    </div>
    <div className="lp-lxc-presets" role="group" aria-label={`${label} presets`}>
      {presets.map((p) => (
        <button key={p} type="button" aria-pressed={value === p} onClick={() => onChange(p)}>{format(p)}</button>
      ))}
    </div>
    <ErrorText id={`${id}-err`} message={`From ${min.toLocaleString()} to ${max.toLocaleString()} ${unit}.`} />
  </div>
);

const CreateLXCModal = ({ node, onClose, addAlert }: Props) => {
  const uid = useId();
  const qc = useQueryClient();
  const ref = useRef<HTMLDialogElement>(null);
  const announcer = useRef<HTMLDivElement>(null);
  const [s, setS] = useState<LxcFormState>(() => initialLxcState(node));
  const set = (patch: Partial<LxcFormState>) => setS((old) => ({ ...old, ...patch }));
  const setDocker = (patch: Partial<DockerState>) => setS((old) => ({ ...old, docker: { ...old.docker, ...patch } }));
  const [busy, setBusy] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  const [showPw, setShowPw] = useState(false);
  const busyRef = useRef(false);
  busyRef.current = busy;
  const handlers = useRef({ onClose });
  handlers.current = { onClose };

  const nodeOptions = useMemo(() => buildNodeOptions(node), [node]);
  const sq = useLxcStorages(s.node);
  const storages = sq.data ?? [];
  const problems = lxcProblems(s);
  const pwRef = useValidity<HTMLInputElement>(problems.password);
  const keysRef = useValidity<HTMLTextAreaElement>(problems.sshKeys);
  const storageRef = useValidity<HTMLSelectElement>(problems.storage);
  const hostRef = useValidity<HTMLInputElement>(problems.hostname);
  const countRef = useValidity<HTMLInputElement>(problems.count);
  const names = hostnames(s);
  const eff = effectiveSecurity(s);
  const dockerOn = s.docker.enabled;

  useUserInvalidAria(ref as unknown as React.RefObject<HTMLFormElement>, announcer);

  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    const onCloseEvt = () => handlers.current.onClose();
    const onCancel = (e: Event) => { if (busyRef.current) e.preventDefault(); };  // not while requests are out
    dialog.addEventListener('close', onCloseEvt);
    dialog.addEventListener('cancel', onCancel);
    if (!dialog.open) {
      dialog.showModal();
      // React 18 doesn't render `autofocus` as an attribute (it focuses on mount, before showModal), so focus here.
      hostRef.current?.focus();
    }
    return () => {
      dialog.removeEventListener('close', onCloseEvt);
      dialog.removeEventListener('cancel', onCancel);
    };
  }, []);

  // Pick a root disk storage once the node's list arrives (local-lvm when it's there), and again after a node change.
  useEffect(() => {
    if (!storages.length || storages.some((x) => x.storage === s.storage)) return;
    set({ storage: (storages.find((x) => x.storage === 'local-lvm') ?? storages[0]).storage });
  }, [storages, s.storage]);
  // Templates and storages are per node: a choice from another node no longer counts.
  const lastNode = useRef(s.node);
  useEffect(() => {
    if (lastNode.current === s.node) return;
    lastNode.current = s.node;
    set({ template: '', storage: '' });
  }, [s.node]);

  const picked = storages.find((x) => x.storage === s.storage);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (busy) return;
    if (problems.template) {
      setFormError('Pick a template, or download one from the catalog.');
      return;
    }
    if (hasProblems(problems)) return;  // the browser has already pointed at the field
    setFormError(null);
    setBusy(true);
    const target = s.node;
    const bodies = toBodies(s);
    const started: { hostname: string; upid: string; vmid: number; deploy_id?: string }[] = [];
    for (const [i, body] of bodies.entries()) {
      try {
        const r = await createContainer(target, body);
        started.push({ hostname: body.hostname, ...r });
      } catch (err) {
        if (!started.length) {
          setFormError(`Proxmox didn't create ${body.hostname}: ${errorText(err)}`);
          setBusy(false);
          return;   // nothing created: keep the form so it can be fixed
        }
        addAlert(`Container ${body.hostname} wasn't created: ${errorText(err)}`, 'error');
      }
      if (i < bodies.length - 1) await new Promise((r) => setTimeout(r, 400));
    }
    const startsNow = eff.start;
    const app = dockerOn ? `${s.docker.name} (${s.docker.runtime === 'podman' ? 'Podman' : 'Docker CE'})` : '';
    // The dashboard's Containers table (src/Components/Containers): show the new rows now and again when ready.
    const refreshList = () => qc.invalidateQueries({ queryKey: ['lxc', 'list', target] });
    refreshList();
    addAlert(`Creating ${started.length} container${started.length === 1 ? '' : 's'} on ${target}…`, 'info');
    busyRef.current = false;
    ref.current?.close();
    for (const c of started) {
      waitForTask(target, c.upid, 2000)
        .then(() => addAlert(`Container ${c.hostname} (CT ${c.vmid}) is ready${startsNow ? ' and running' : ''}.`, 'success'))
        .catch((err) => addAlert(`Container ${c.hostname} (CT ${c.vmid}) failed: ${errorText(err)}`, 'error'))
        .finally(refreshList);
      if (c.deploy_id) {
        // Takes minutes (runtime install + build); the log is on the container's "Docker app" card.
        waitForDeploy(target, c.vmid)
          .then((d) => {
            if (d.status === 'ok') {
              const first = d.ports.find((p) => p.endsWith('/tcp'));
              const where = first && d.ip ? ` at http://${d.ip}:${first.split(':')[0]}` : '';
              addAlert(`App ${app} is running on ${c.hostname}${where}.`, 'success');
            } else {
              addAlert(`Dockerfile deploy on ${c.hostname} failed: ${d.error ?? d.status}. The log is on its Docker app card.`, 'error');
            }
          })
          .catch((err) => addAlert(`Dockerfile deploy on ${c.hostname}: ${errorText(err)}`, 'error'))
          .finally(refreshList);
      }
    }
  };

  return (
    <dialog ref={ref} aria-labelledby={`${uid}-title`} className="lp-lxc-dialog">
      <div className="lp-lxc-head">
        <div className="flex items-center gap-3 min-w-0">
          <div className="lp-lxc-badge"><Box size={20} aria-hidden="true" /></div>
          <div className="min-w-0">
            <h1 id={`${uid}-title`} className="text-lg font-bold text-gray-900">Create LXC Container</h1>
            <p className="text-xs text-gray-500 font-medium">A lightweight Linux system container on Proxmox</p>
          </div>
        </div>
        <button type="button" className="lp-lxc-x" aria-label="Close" onClick={() => ref.current?.close()} disabled={busy}>
          <X size={18} aria-hidden="true" />
        </button>
      </div>
      <div ref={announcer} aria-live="polite" className="sr-only" />

      <form onSubmit={submit} aria-labelledby={`${uid}-title`}>
        <div className="lp-lxc-body">
          <div className="lp-lxc-col lp-lxc-main">
            {/* Identity */}
            <div className="lp-lxc-card">
              <p className="lp-lxc-title"><Globe size={12} aria-hidden="true" /> Identity</p>
              <div className="lp-lxc-grid lp-lxc-grid-identity">
                <div className="lp-lxc-field">
                  <label className="lp-lxc-label" htmlFor={`${uid}-host`}>Hostname</label>
                  <span id={`${uid}-host-hint`} className="lp-lxc-hint">
                    {s.count > 1 && !problems.hostname ? `Creates ${names[0]} to ${names[names.length - 1]}.` : 'Letters, digits and -.'}
                  </span>
                  <input ref={hostRef} id={`${uid}-host`} className="lp-lxc-input" value={s.hostname} required
                    placeholder="e.g. web-01" spellCheck={false} autoCapitalize="off" autoComplete="off"
                    aria-describedby={`${uid}-host-hint`} data-error={`${uid}-host-err`}
                    onChange={(e) => set({ hostname: e.target.value.trim() })} />
                  <ErrorText id={`${uid}-host-err`} message={problems.hostname} />
                </div>
                <div className="lp-lxc-field">
                  <label className="lp-lxc-label" htmlFor={`${uid}-count`}>Qty</label>
                  <span className="lp-lxc-hint">1 to {LIMITS.count[1]}</span>
                  <input ref={countRef} id={`${uid}-count`} type="number" min={LIMITS.count[0]} max={LIMITS.count[1]} required
                    className="lp-lxc-input" value={Number.isFinite(s.count) ? s.count : ''} data-error={`${uid}-count-err`}
                    onChange={(e) => set({ count: e.target.value === '' ? NaN : Number(e.target.value) })} />
                  <ErrorText id={`${uid}-count-err`} message={problems.count} />
                </div>
                <div className="lp-lxc-field">
                  <label className="lp-lxc-label" htmlFor={`${uid}-node`}>Node</label>
                  <span className="lp-lxc-hint">Where it runs</span>
                  <select id={`${uid}-node`} className="lp-lxc-input" value={s.node} onChange={(e) => set({ node: e.target.value })}>
                    {nodeOptions.map((o) => <option key={o.id} value={o.id}>{o.label}</option>)}
                  </select>
                </div>
              </div>
            </div>

            <TemplatePicker node={s.node} value={s.template} onChange={(v) => set({ template: v })}
              error={problems.template} addAlert={addAlert} />

            <LxcNetworkCard node={s.node} nics={s.nics} setNics={(nics) => set({ nics })} problems={problems.nics} />

            <DockerCard docker={s.docker} setDocker={setDocker} problems={problems.docker} count={s.count} />
          </div>

          <div className="lp-lxc-col">
            {/* Resources + root disk */}
            <div className="lp-lxc-card">
              <p className="lp-lxc-title"><Cpu size={12} aria-hidden="true" /> Resources</p>
              <NumberWithPresets id={`${uid}-cores`} label="CPU cores" unit="cores" value={s.cores} min={LIMITS.cores[0]}
                max={LIMITS.cores[1]} presets={CPU_PRESETS} format={String} onChange={(n) => set({ cores: n })} />
              <NumberWithPresets id={`${uid}-mem`} label="Memory" unit="MiB" value={s.memory} min={LIMITS.memory[0]}
                max={LIMITS.memory[1]} presets={MEM_PRESETS} format={mib} onChange={(n) => set({ memory: n })} />
              <NumberWithPresets id={`${uid}-swap`} label="Swap" unit="MiB" value={s.swap} min={LIMITS.swap[0]}
                max={LIMITS.swap[1]} presets={SWAP_PRESETS} format={(n) => (n ? mib(n) : 'None')} onChange={(n) => set({ swap: n })} />

              <p className="lp-lxc-title lp-lxc-subtitle"><HardDrive size={12} aria-hidden="true" /> Root disk</p>
              <div className="lp-lxc-grid">
                <div className="lp-lxc-field">
                  <label className="lp-lxc-label" htmlFor={`${uid}-st`}>Storage</label>
                  <select ref={storageRef} id={`${uid}-st`} className="lp-lxc-input" value={s.storage} required
                    data-error={`${uid}-st-err`} onChange={(e) => set({ storage: e.target.value })}>
                    {!s.storage && <option value="">{sq.isLoading ? 'Loading…' : 'Pick a storage'}</option>}
                    {storages.map((x) => (
                      <option key={x.storage} value={x.storage}>{x.storage}{x.type ? ` (${x.type})` : ''}</option>
                    ))}
                  </select>
                  <ErrorText id={`${uid}-st-err`} message={sq.isError ? `Couldn't list the storages: ${errorText(sq.error)}` : problems.storage} />
                </div>
                <div className="lp-lxc-field">
                  <label className="lp-lxc-label" htmlFor={`${uid}-disk`}>Size</label>
                  <span className="lp-lxc-unit">
                    <input id={`${uid}-disk`} type="number" min={LIMITS.diskSize[0]} max={LIMITS.diskSize[1]} required
                      className="lp-lxc-input lp-lxc-num" value={Number.isFinite(s.diskSize) ? s.diskSize : ''} data-error={`${uid}-disk-err`}
                      onChange={(e) => set({ diskSize: e.target.value === '' ? NaN : Number(e.target.value) })} />
                    <span aria-hidden="true">GB</span>
                  </span>
                  <ErrorText id={`${uid}-disk-err`} message={`From ${LIMITS.diskSize[0]} to ${LIMITS.diskSize[1].toLocaleString()} GB.`} />
                </div>
              </div>
              {sq.isError && <p className="lp-lxc-alert" role="alert">Couldn't list the storages: {errorText(sq.error)}</p>}
              {sq.isSuccess && !storages.length && (
                <p className="lp-lxc-alert">No storage on {s.node} takes container disks. Allow “Container” content on one in Proxmox.</p>
              )}
              {picked?.avail !== undefined && (
                <p className="lp-lxc-hint">{formatBytes(picked.avail)} free on {picked.storage}{picked.type === 'lvmthin' || picked.type === 'zfspool' ? ' (thin: only used space counts)' : ''}.</p>
              )}
            </div>

            {/* Security */}
            <div className="lp-lxc-card">
              <p className="lp-lxc-title"><ShieldCheck size={12} aria-hidden="true" /> Security</p>
              <Switch id={`${uid}-unpriv`} label="Unprivileged" checked={s.unprivileged}
                hint="Recommended: root in the container isn't root on the node."
                onChange={(on) => set({ unprivileged: on, keyctl: on ? s.keyctl : false })} />
              <Switch id={`${uid}-nest`} label="Nesting" checked={eff.nesting} disabled={dockerOn}
                hint={dockerOn ? 'On: the Dockerfile deploy needs it.' : 'Needed by systemd in newer distributions and to run Docker inside.'}
                onChange={(on) => set({ nesting: on })} />
              <Switch id={`${uid}-keyctl`} label="keyctl" checked={eff.keyctl} disabled={!s.unprivileged} error={problems.keyctl}
                hint={s.unprivileged ? 'Real kernel keyrings inside. Proxmox lets only root@pam set it; Docker runs without it.'
                  : 'Unprivileged containers only.'}
                onChange={(on) => set({ keyctl: on })} />
              {!s.unprivileged && (
                <p className="lp-lxc-warn">A privileged container's root is root on the node. Use it only for software you trust.</p>
              )}
            </div>

            {/* Login */}
            <div className="lp-lxc-card">
              <p className="lp-lxc-title"><KeyRound size={12} aria-hidden="true" /> Login</p>
              <p className="lp-lxc-hint">For the <code>root</code> user: a password, an SSH key, or both. Never stored by Local-PVE.</p>
              <div className="lp-lxc-field">
                <label className="lp-lxc-label" htmlFor={`${uid}-pw`}>Root password</label>
                <span id={`${uid}-pw-hint`} className="lp-lxc-hint">{LIMITS.password[0]}+ characters.</span>
                <span className="lp-lxc-secret">
                  <input ref={pwRef} id={`${uid}-pw`} type={showPw ? 'text' : 'password'} className="lp-lxc-input"
                    value={s.password} autoComplete="new-password" spellCheck={false} autoCapitalize="off"
                    aria-describedby={`${uid}-pw-hint`} data-error={`${uid}-pw-err`}
                    onChange={(e) => set({ password: e.target.value })} />
                  <button type="button" className="lp-lxc-show" aria-pressed={showPw} aria-controls={`${uid}-pw`}
                    title={showPw ? 'Hide' : 'Show'} onClick={() => setShowPw((v) => !v)}>
                    {showPw ? <EyeOff size={14} aria-hidden="true" /> : <Eye size={14} aria-hidden="true" />}
                    <span className="sr-only">Show password</span>
                  </button>
                </span>
                <ErrorText id={`${uid}-pw-err`} message={problems.password} />
              </div>
              <div className="lp-lxc-field">
                <label className="lp-lxc-label" htmlFor={`${uid}-keys`}>SSH public keys<span className="lp-lxc-opt"> (optional)</span></label>
                <span id={`${uid}-keys-hint`} className="lp-lxc-hint">One per line, such as ~/.ssh/id_ed25519.pub.</span>
                <textarea ref={keysRef} id={`${uid}-keys`} rows={3} className="lp-lxc-input lp-lxc-textarea" value={s.sshKeys}
                  placeholder="ssh-ed25519 AAAA… you@host" spellCheck={false} autoCapitalize="off"
                  aria-describedby={`${uid}-keys-hint`} data-error={`${uid}-keys-err`}
                  onChange={(e) => set({ sshKeys: e.target.value })} />
                <ErrorText id={`${uid}-keys-err`} message={problems.sshKeys} />
              </div>
            </div>

            {/* Options */}
            <div className="lp-lxc-card">
              <p className="lp-lxc-title"><Settings2 size={12} aria-hidden="true" /> Options</p>
              <Switch id={`${uid}-start`} label="Start after creating" checked={eff.start} disabled={dockerOn}
                hint={dockerOn ? 'On: the Dockerfile is deployed right after the first start.' : 'Boot it as soon as it exists.'}
                onChange={(on) => set({ start: on })} />
              <Switch id={`${uid}-onboot`} label="Start at boot" hint="Start it when the node boots."
                checked={s.onboot} onChange={(on) => set({ onboot: on })} />
              <ValidatedInput id={`${uid}-dns`} label="DNS servers" optional hint="Up to 3, separated by spaces. Empty = the node's."
                error={problems.nameserver} value={s.nameserver} onChange={(v) => set({ nameserver: v })} placeholder="10.0.0.101 1.1.1.1" />
              <ValidatedInput id={`${uid}-search`} label="Search domain" optional hint="Empty = the node's."
                error={problems.searchdomain} value={s.searchdomain} onChange={(v) => set({ searchdomain: v })} placeholder="home.lab" />
            </div>
          </div>
        </div>

        <div className="lp-lxc-foot">
          {formError && <p className="lp-lxc-alert lp-lxc-foot-msg" role="alert">{formError}</p>}
          <button type="button" className="lp-lxc-cancel" onClick={() => ref.current?.close()} disabled={busy}>Cancel</button>
          <button type="submit" className="lp-lxc-submit" disabled={busy} aria-busy={busy || undefined}>
            {busy ? <><Loader2 size={15} className="animate-spin" aria-hidden="true" /> Creating…</>
              : `Create ${s.count > 1 && Number.isFinite(s.count) ? `${s.count} containers` : 'container'}`}
          </button>
        </div>
      </form>
    </dialog>
  );
};

export default CreateLXCModal;
