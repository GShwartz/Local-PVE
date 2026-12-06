import { useEffect, useId, useRef, useState, type FormEvent } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { Camera, History, Loader2, Trash2 } from 'lucide-react';
import { FiRotateCcw, FiTrash2 } from 'react-icons/fi';
import ExpandedCards, { type ExpandedCard } from '../TableComponents/ExpandedRow/Cards/ExpandedCards';
import ConfirmActionDialog from '../TableComponents/ActionButtons/ConfirmActionDialog';
import { CardButton, CardHead, ErrorNote, HelpList, HelpP, InfoLine, Loading, ReloadButton } from '../Agents/cards/common';
import { useAccess } from '../../access';
import {
  containersKey, createSnapshot, deleteSnapshot, errorText, formatBytes, formatUptime, revertSnapshot,
  snapshotsKey, useContainerDetails, useContainerSnapshots, useDockerDeploy, waitForTask, type Container, type ContainerNet,
  type DockerDeployState,
} from './containersApi';

export const CT_CARD_ORDER_KEY = 'ct-card-order';

type Alert = (msg: string, type: string) => void;
interface CardProps { ct: Container; node: string; addAlert: Alert }

const mib = (n: number) => formatBytes(n * 1024 * 1024);

/** Summary: resources, root disk + mount points, security, options (GET /lxc/{node}/{vmid}/config). */
const SummaryCard = ({ ct, node }: CardProps) => {
  const titleId = useId();
  const q = useContainerDetails(node, ct.vmid);
  const d = q.data;
  const feats = d ? Object.entries(d.features).filter(([, on]) => on).map(([k]) => k) : [];
  return (
    <section aria-labelledby={titleId} className="w-full text-left">
      <CardHead id={titleId} title="Summary"
        help={<HelpP>The container's settings in Proxmox. Change them in the Proxmox web interface for now.</HelpP>}>
        <ReloadButton label="Reload the settings" onClick={() => q.refetch()} spinning={q.isFetching} />
      </CardHead>
      {q.isLoading && <Loading>Reading the settings…</Loading>}
      {q.error && <ErrorNote>{errorText(q.error)}</ErrorNote>}
      {d && (
        <dl className="lp-ag-info">
          <InfoLine label="OS">{d.os}{d.arch ? ` (${d.arch})` : ''}</InfoLine>
          <InfoLine label="CPU">{d.cores ? `${d.cores} core${d.cores === 1 ? '' : 's'}` : 'All of the node’s cores'}{d.cpulimit ? `, limit ${d.cpulimit}` : ''}</InfoLine>
          <InfoLine label="Memory">{mib(d.memory)}{d.swap ? ` + ${mib(d.swap)} swap` : ', no swap'}</InfoLine>
          {d.disks.map((disk) => (
            <InfoLine key={disk.key} label={disk.key === 'rootfs' ? 'Root disk' : `Mount ${disk.mountpoint || disk.key}`}>
              <span className="font-mono text-xs">{disk.volume}</span>{disk.size ? ` · ${formatBytes(disk.size)}` : ''}
            </InfoLine>
          ))}
          <InfoLine label="Security">{d.unprivileged ? 'Unprivileged' : 'Privileged'}{feats.length ? ` · ${feats.join(', ')}` : ''}</InfoLine>
          <InfoLine label="Start at boot">{d.onboot ? `Yes${d.startup ? ` (${d.startup})` : ''}` : 'No'}</InfoLine>
          {ct.status === 'running' && <InfoLine label="Uptime">{formatUptime(ct.uptime)}</InfoLine>}
          {(d.nameserver || d.searchdomain) && (
            <InfoLine label="DNS">{[d.nameserver, d.searchdomain].filter(Boolean).join(' · ')}</InfoLine>
          )}
          {d.tags.length > 0 && <InfoLine label="Tags">{d.tags.join(', ')}</InfoLine>}
          {d.description && <InfoLine label="Notes"><span className="whitespace-pre-wrap">{d.description}</span></InfoLine>}
        </dl>
      )}
    </section>
  );
};

const ipText = (mode: string, gw: string) => {
  if (!mode) return 'None';
  if (mode === 'dhcp') return 'DHCP';
  if (mode === 'auto') return 'SLAAC';
  if (mode === 'manual') return 'Manual (set inside)';
  return gw ? `${mode} via ${gw}` : mode;
};

/** Network: each interface's settings, plus the addresses it has now. */
const NetworkCard = ({ ct, node }: CardProps) => {
  const titleId = useId();
  const q = useContainerDetails(node, ct.vmid);
  const live = [...ct.ips, ...ct.ips6];
  return (
    <section aria-labelledby={titleId} className="w-full text-left">
      <CardHead id={titleId} title="Network"
        help={<HelpP>The interfaces Proxmox gives the container. "Now" shows the addresses the running container reports.</HelpP>} />
      {q.isLoading && <Loading>Reading the network…</Loading>}
      {q.error && <ErrorNote>{errorText(q.error)}</ErrorNote>}
      {q.data && q.data.nets.length === 0 && <p className="text-sm text-gray-500">No network interface.</p>}
      {q.data && q.data.nets.length > 0 && (
        <ul className="lp-ct-nets">
          {q.data.nets.map((n: ContainerNet) => (
            <li key={n.key}>
              <p className="lp-ct-net-name">{n.name || n.key} <span className="text-gray-500 font-normal">· {n.bridge || 'no bridge'}{n.tag ? ` · VLAN ${n.tag}` : ''}</span></p>
              <dl className="lp-ag-info">
                <InfoLine label="IPv4">{ipText(n.ip, n.gw)}</InfoLine>
                <InfoLine label="IPv6">{ipText(n.ip6, n.gw6)}</InfoLine>
                {n.hwaddr && <InfoLine label="MAC"><span className="font-mono text-xs">{n.hwaddr}</span></InfoLine>}
                <InfoLine label="Firewall">{n.firewall ? 'On' : 'Off'}</InfoLine>
              </dl>
            </li>
          ))}
        </ul>
      )}
      <p className="mt-3 text-xs text-gray-500">
        Now: {ct.status !== 'running' ? 'not running' : live.length ? <span className="font-mono">{live.join(', ')}</span> : 'no address reported yet'}
      </p>
    </section>
  );
};

type SnapBusy = { kind: 'create' | 'revert' | 'delete'; name: string };

/** Snapshots: list, take, revert, delete (ct.snapshots). Each control stays busy until its Proxmox task ends. */
const SnapshotsCard = ({ ct, node, addAlert }: CardProps) => {
  const titleId = useId();
  const uid = useId();
  const qc = useQueryClient();
  const canAct = useAccess().can('ct.snapshots');
  const q = useContainerSnapshots(node, ct.vmid);
  const [name, setName] = useState('');
  const [desc, setDesc] = useState('');
  const [busy, setBusy] = useState<SnapBusy | null>(null);
  const [ask, setAsk] = useState<{ kind: 'revert' | 'delete'; name: string } | null>(null);
  const formRef = useRef<HTMLFormElement>(null);

  const run = async (b: SnapBusy, start: () => Promise<string>, done: string) => {
    setAsk(null);
    setBusy(b);
    try {
      await waitForTask(node, await start(), 1000);
      addAlert(done, 'success');
      // reset() also clears :user-invalid, so the emptied (required) name isn't shown as an error.
      if (b.kind === 'create') { formRef.current?.reset(); setName(''); setDesc(''); }
    } catch (err) {
      addAlert(`Snapshot ${b.name} of ${ct.name}: ${errorText(err)}`, 'error');
    } finally {
      await Promise.all([
        qc.refetchQueries({ queryKey: snapshotsKey(node, ct.vmid) }),
        qc.invalidateQueries({ queryKey: containersKey(node) }),
      ]);
      setBusy(null);
    }
  };

  const onCreate = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    if (busy || !e.currentTarget.checkValidity()) return;
    const n = name.trim();
    run({ kind: 'create', name: n }, () => createSnapshot(node, ct.vmid, n, desc.trim()), `Snapshot ${n} of ${ct.name} taken.`);
  };

  const fmt = (t: number | null) => (t ? new Date(t * 1000).toLocaleString() : '—');

  return (
    <section aria-labelledby={titleId} className="w-full text-left">
      <CardHead id={titleId} title="Snapshots"
        help={<>
          <HelpP>A snapshot saves the container's disk and settings so you can go back to them later.</HelpP>
          <HelpList items={[
            'Reverting stops the container and throws away every change made since the snapshot.',
            'Snapshots need storage that supports them (LVM-thin, ZFS, Ceph); on a plain directory Proxmox refuses.',
          ]} />
        </>}>
        <ReloadButton label="Reload the snapshots" onClick={() => q.refetch()} spinning={q.isFetching} />
      </CardHead>

      {canAct && (
        <form ref={formRef} className="lp-ct-snapform" onSubmit={onCreate}>
          <div className="flex flex-col gap-1">
            <label htmlFor={`${uid}-n`} className="text-xs font-semibold text-gray-600">Name</label>
            <input id={`${uid}-n`} value={name} onChange={(e) => setName(e.target.value)} required
              pattern="[A-Za-z][A-Za-z0-9_\-]{1,39}" maxLength={40} placeholder="before-upgrade" autoComplete="off"
              aria-describedby={`${uid}-h`} disabled={!!busy}
              className="lp-ct-input" />
          </div>
          <div className="flex flex-col gap-1 flex-1 min-w-[10rem]">
            <label htmlFor={`${uid}-d`} className="text-xs font-semibold text-gray-600">Description <span className="font-normal text-gray-500">(optional)</span></label>
            <input id={`${uid}-d`} value={desc} onChange={(e) => setDesc(e.target.value)} maxLength={1000}
              disabled={!!busy} className="lp-ct-input" />
          </div>
          <CardButton type="submit" disabled={!!busy} busy={busy?.kind === 'create'}>
            {busy?.kind !== 'create' && <Camera size={13} aria-hidden="true" />} {busy?.kind === 'create' ? 'Taking…' : 'Take snapshot'}
          </CardButton>
          <p id={`${uid}-h`} className="basis-full text-xs text-gray-500">Starts with a letter; letters, digits, - and _; 2 to 40 characters.</p>
        </form>
      )}

      {q.isLoading && <Loading>Reading the snapshots…</Loading>}
      {q.error && <ErrorNote>{errorText(q.error)}</ErrorNote>}
      {q.data && q.data.length === 0 && <p className="text-sm text-gray-500">No snapshots yet.</p>}
      {q.data && q.data.length > 0 && (
        <ul className="lp-ct-snaps">
          {q.data.map((s) => {
            const mine = busy && busy.name === s.name && busy.kind !== 'create' ? busy.kind : null;
            return (
              <li key={s.name}>
                <div className="min-w-0">
                  <p className="font-semibold text-gray-900 truncate">{s.name}</p>
                  <p className="text-xs text-gray-500">{fmt(s.snaptime)}{s.description ? ` · ${s.description}` : ''}</p>
                  {mine && <p className="text-xs text-blue-700" role="status">{mine === 'revert' ? 'Reverting…' : 'Deleting…'}</p>}
                </div>
                {canAct && (
                  <div className="flex gap-1.5 shrink-0">
                    <CardButton tone="gray" disabled={!!busy} busy={mine === 'revert'} title={`Go back to ${s.name} (asks first)`}
                      onClick={() => setAsk({ kind: 'revert', name: s.name })}>
                      {mine !== 'revert' && <History size={13} aria-hidden="true" />} Revert
                    </CardButton>
                    <CardButton tone="gray" disabled={!!busy} busy={mine === 'delete'} title={`Delete ${s.name} (asks first)`}
                      onClick={() => setAsk({ kind: 'delete', name: s.name })}>
                      {mine !== 'delete' && <Trash2 size={13} aria-hidden="true" />}<span className="sr-only">Delete {s.name}</span>
                    </CardButton>
                  </div>
                )}
              </li>
            );
          })}
        </ul>
      )}
      {!canAct && <p className="mt-3 text-xs text-gray-500">You don't have the container Snapshots permission.</p>}

      {ask && (
        <ConfirmActionDialog
          title={ask.kind === 'revert' ? 'Revert to this snapshot?' : 'Delete this snapshot?'}
          message={ask.kind === 'revert'
            ? <><b>{ct.name}</b> goes back to <b>{ask.name}</b>. Every change made since then is lost.</>
            : <>The snapshot <b>{ask.name}</b> of <b>{ct.name}</b> is deleted. The container itself doesn't change.</>}
          confirmLabel={ask.kind === 'revert' ? 'Revert' : 'Delete snapshot'}
          icon={ask.kind === 'revert' ? FiRotateCcw : FiTrash2}
          tone={ask.kind === 'revert' ? 'warning' : 'danger'}
          onConfirm={() => {
            const a = ask;
            if (a.kind === 'revert') run({ kind: 'revert', name: a.name }, () => revertSnapshot(node, ct.vmid, a.name), `${ct.name} reverted to ${a.name}.`);
            else run({ kind: 'delete', name: a.name }, () => deleteSnapshot(node, ct.vmid, a.name), `Snapshot ${a.name} of ${ct.name} deleted.`);
          }}
          onCancel={() => setAsk(null)}
        />
      )}
    </section>
  );
};

/*
 * A container row's cards, through the shared ExpandedCards (drag / menu re-ordering, widths, first-line height)
 * with their own saved arrangement (CT_CARD_ORDER_KEY). Every role sees them; Snapshots acts with ct.snapshots.
 */
const DEPLOY_STATE: Record<string, { text: string; tone: string }> = {
  running: { text: 'Deploying', tone: 'busy' },
  ok: { text: 'Running', tone: 'ok' },
  failed: { text: 'Failed', tone: 'bad' },
  cancelled: { text: 'Cancelled', tone: 'bad' },
};

/** Docker app: the Dockerfile deploy started from Create LXC, with its log (read-only; shown only when there is one). */
const DockerAppCard = ({ state }: { state: DockerDeployState }) => {
  const titleId = useId();
  const logRef = useRef<HTMLPreElement>(null);
  const stick = useRef(true);
  const d = state.deploy;
  useEffect(() => {
    const el = logRef.current;
    if (el && stick.current) el.scrollTop = el.scrollHeight;
  }, [state.lines.length]);
  if (!d) return null;
  const st = DEPLOY_STATE[d.status] ?? { text: d.status, tone: '' };
  const started = new Date(d.started_at);
  return (
    <section aria-labelledby={titleId} className="w-full text-left">
      <CardHead id={titleId} title="Docker app"
        help={<HelpList items={[
          'The Dockerfile deployed when this container was created: Local-PVE signed in over SSH once, installed the runtime, built the image and started it.',
          'The backend keeps this for 6 hours, and not across its restarts. Manage the app inside the container afterwards (docker or podman).',
        ]} />} />
      <p className="lp-ct-deploy" data-tone={st.tone} role="status">
        {d.status === 'running' && <Loader2 size={14} className="animate-spin" aria-hidden="true" />}
        <strong>{st.text}</strong>
        {d.status === 'running' && <span>{d.step_label}…</span>}
      </p>
      {d.error && <ErrorNote>{d.error}</ErrorNote>}
      <dl className="lp-ag-info">
        <InfoLine label="Runtime">{d.runtime_label}</InfoLine>
        <InfoLine label="App">{d.name} <span className="font-mono text-xs">({d.image})</span></InfoLine>
        {d.ports.length > 0 && (
          <InfoLine label="Ports">
            <ul className="lp-ct-ports">
              {d.ports.map((p) => {
                const [host, rest] = p.split(':');
                const tcp = rest?.endsWith('/tcp');
                return (
                  <li key={p}>
                    {d.ip && tcp && d.status === 'ok'
                      ? <a href={`http://${d.ip}:${host}`} target="_blank" rel="noreferrer" className="text-blue-700 underline">{d.ip}:{host}</a>
                      : <span className="font-mono text-xs">{host}</span>}
                    {' → '}{rest}
                  </li>
                );
              })}
            </ul>
          </InfoLine>
        )}
        <InfoLine label="Restart">{d.restart}</InfoLine>
        <InfoLine label="Started">
          <time dateTime={d.started_at}>{started.toLocaleString()}</time>{d.requested_by ? ` by ${d.requested_by}` : ''}
        </InfoLine>
      </dl>
      {state.error && <ErrorNote>{state.error}</ErrorNote>}
      {state.lines.length > 0 && (
        <pre ref={logRef} className="lp-ct-log" tabIndex={0} aria-label="Deploy log"
          onScroll={(e) => {
            const el = e.currentTarget;
            stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 24;
          }}>
          {state.lines.map((l) => l.text).join('\n')}
        </pre>
      )}
    </section>
  );
};

const ContainerExpandedRow = ({ ct, node, addAlert, colSpan }: CardProps & { colSpan: number }) => {
  const p = { ct, node, addAlert };
  const deploy = useDockerDeploy(node, ct.vmid);
  const cards: ExpandedCard[] = [
    { id: 'summary', title: 'Summary', content: <SummaryCard {...p} /> },
    { id: 'network', title: 'Network', content: <NetworkCard {...p} /> },
    { id: 'snapshots', title: 'Snapshots', minWidth: 340, visible: !ct.template, content: <SnapshotsCard {...p} /> },
    { id: 'docker', title: 'Docker app', minWidth: 340, visible: !!deploy.deploy, content: <DockerAppCard state={deploy} /> },
  ];
  return (
    <tr className="lp-ctexp">
      <td colSpan={colSpan} className="px-2 py-2 align-top bg-gray-100 text-left">
        <ExpandedCards cards={cards} orderKey={CT_CARD_ORDER_KEY} label={`Details of container ${ct.name}`} />
      </td>
    </tr>
  );
};

export default ContainerExpandedRow;
