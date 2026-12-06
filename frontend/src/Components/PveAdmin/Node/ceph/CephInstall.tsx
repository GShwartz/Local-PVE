import { useEffect, useId, useState } from 'react';
import { Download, ExternalLink, Settings2 } from 'lucide-react';
import api from '../../../../api';
import { useAccess } from '../../../../access';
import { usePveAction, usePveQuery, upidOf, waitForTask, type AddAlert } from '../../pveAdminApi';
import { Btn, Check, Field, KeyValues, LoadError, Loading, Note, Section, inputCls } from '../../ui';
import NodeTerminalDialog from '../updates/NodeTerminalDialog';
import { CEPH_DOCS, cephPath, type CephDaemon, type CephInstallOptions } from './cephApi';

/*
 * The two steps before Ceph can be managed: install the packages (Proxmox's `pveceph install`, which only runs in
 * a terminal on the node, as root@pam) and write the first configuration (POST /ceph/init, then the first monitor
 * and, if Proxmox didn't add one with it, a manager).
 */

export const CephInstallCard = ({ node, message, onInstalled }: { node: string; message?: string | null; onInstalled: () => void }) => {
  const { isAdmin } = useAccess();
  const uid = useId();
  const [release, setRelease] = useState<string>('');
  const [repository, setRepository] = useState('no-subscription');
  const [terminal, setTerminal] = useState(false);
  const opts = usePveQuery<CephInstallOptions>(['ceph', node, 'install-options', release, repository], cephPath(node, '/install-options'),
    { params: { ...(release ? { release } : {}), repository }, staleTime: 60_000 });
  const data = opts.data;
  useEffect(() => { if (data && !release) setRelease(data.default_release); }, [data, release]);
  const chosen = data?.releases.find((r) => r.release === release);

  return (
    <Section
      title={`Ceph isn't installed on ${node}`}
      description={message ? <>Proxmox says: <code>{message}</code></> : undefined}
    >
      <div className="lp-pceph-install">
        <div className="space-y-3 text-sm text-gray-700">
          <p>
            Ceph is storage spread over the cluster's nodes: VM and container disks (RBD) and a shared file system
            (CephFS) that stay available when a node or a disk fails. Real redundancy needs <strong>three or more
            nodes</strong>, each with an empty disk for Ceph; on one node it's only for trying it out.
          </p>
          <ol className="lp-pceph-steps">
            <li><strong>Install</strong> the Ceph packages: a terminal on {node} runs <code>pveceph install</code> and shows apt's output. Answer its questions there.</li>
            <li><strong>Configure</strong>: choose Ceph's network; the first monitor and manager are created on {node}.</li>
            <li><strong>Add disks</strong> as OSDs, then create a pool for VM disks.</li>
          </ol>
          <p>
            <a className="lp-pceph-link" href={CEPH_DOCS} target="_blank" rel="noreferrer noopener">
              Proxmox's Ceph guide<ExternalLink size={12} aria-hidden="true" /><span className="sr-only"> (opens in a new tab)</span>
            </a>
          </p>
        </div>

        <form className="lp-pceph-install-form" aria-labelledby={`${uid}-h`} onSubmit={(e) => { e.preventDefault(); if (isAdmin && chosen?.available) setTerminal(true); }}>
          <h4 id={`${uid}-h`} className="text-sm font-semibold text-gray-900">Install options</h4>
          {opts.isLoading ? <Loading what="Loading the Ceph releases…" /> : opts.isError ? (
            <LoadError error={opts.error} what="the Ceph releases" />
          ) : data ? (
            <>
              <Field label="Ceph release" hint={data.releases_source === 'default'
                ? `The release Proxmox VE ${data.pve_version ?? ''} installs by default.` : 'The releases this node offers.'}>
                <select className={inputCls} value={release} onChange={(e) => setRelease(e.target.value)} disabled={!isAdmin}>
                  {data.releases.map((r) => (
                    <option key={r.release} value={r.release} disabled={!r.available}>
                      {r.release[0].toUpperCase() + r.release.slice(1)} ({r.version}){r.default ? ' – default' : ''}{r.unsupported ? ' – preview' : ''}{!r.available ? ' – not available' : ''}
                    </option>
                  ))}
                </select>
              </Field>
              <fieldset className="lp-pceph-repos" disabled={!isAdmin}>
                <legend className="lp-pa-field-label">Repository</legend>
                {data.repositories.map((r) => (
                  <div key={r.id} className="lp-pa-check">
                    <input type="radio" id={`${uid}-repo-${r.id}`} name={`${uid}-repo`} value={r.id} checked={repository === r.id}
                           aria-describedby={`${uid}-repo-${r.id}-hint`} onChange={() => setRepository(r.id)} />
                    <span>
                      <label htmlFor={`${uid}-repo-${r.id}`}>{r.label}</label>
                      <span id={`${uid}-repo-${r.id}-hint`} className="lp-pa-field-hint block">{r.hint}</span>
                    </span>
                  </div>
                ))}
              </fieldset>
              <KeyValues items={[['Command', (
                <code key="c" className="lp-pceph-cmd">
                  {data.command.preview.split(' ').map((w, i) => <span key={i}>{i ? ' ' : ''}<span className="whitespace-nowrap">{w}</span></span>)}
                </code>
              )]]} />
              <Note tone="warn">
                <p>Proxmox runs the installer only for <strong>root@pam</strong>. Sign in to Local-PVE as <code>root</code> to install.</p>
              </Note>
              <div>
                <Btn type="submit" tone="primary" icon={Download} disabled={!isAdmin || !chosen?.available}
                     title={isAdmin ? `Opens a terminal on ${node} that runs pveceph install` : 'Only an administrator can install Ceph'}>
                  Install Ceph…
                </Btn>
              </div>
            </>
          ) : null}
        </form>
      </div>
      {terminal && (
        <NodeTerminalDialog
          node={node}
          cmd="ceph_install"
          opts={{ version: release, repository }}
          title={`Install Ceph on ${node}`}
          onClose={() => { setTerminal(false); onInstalled(); }}
          onExit={onInstalled}
        />
      )}
    </Section>
  );
};

export const CephInitForm = ({ node, version, addAlert, onDone }: { node: string; version?: string | null; addAlert: AddAlert; onDone: () => void }) => {
  const { isAdmin } = useAccess();
  const [network, setNetwork] = useState('');
  const [clusterNetwork, setClusterNetwork] = useState('');
  const [size, setSize] = useState('3');
  const [minSize, setMinSize] = useState('2');
  const [firstMon, setFirstMon] = useState(true);
  const [step, setStep] = useState('');
  const { run, busy } = usePveAction(addAlert);

  const submit = async () => {
    const ok = await run('init', async () => {
      setStep('Writing the configuration…');
      await api.post(cephPath(node, '/init'), {
        network: network.trim() || null, cluster_network: clusterNetwork.trim() || null,
        size: Number(size), min_size: Number(minSize),
      });
      if (!firstMon) return null;
      setStep(`Creating the monitor on ${node}…`);
      const mon = await api.post(cephPath(node, '/mon'), {});
      const u = upidOf(mon.data);
      if (u) await waitForTask(node, u);
      const mgrs = (await api.get<{ items: CephDaemon[] }>(cephPath(node, '/mgr'))).data.items;
      if (!mgrs.length) {
        setStep(`Creating the manager on ${node}…`);
        const mgr = await api.post(cephPath(node, '/mgr'), {});
        const u2 = upidOf(mgr.data);
        if (u2) await waitForTask(node, u2);
      }
      return null;
    }, { success: 'Ceph is configured', failure: "Couldn't configure Ceph", invalidate: [['ceph', node]] });
    setStep('');
    if (ok) onDone();
  };

  return (
    <Section
      title="Configure Ceph"
      description={<>The Ceph packages{version ? <> ({version})</> : null} are installed on {node}, but there is no configuration yet.</>}
    >
      <form className="lp-pa-form" onSubmit={(e) => { e.preventDefault(); if (isAdmin) void submit(); }}>
        <fieldset disabled={!isAdmin || busy('init')} className="contents">
          <Field label="Public network" hint="The network clients and monitors use, e.g. 10.0.0.0/24 (Proxmox picks the node's network when empty).">
            <input className={inputCls} value={network} onChange={(e) => setNetwork(e.target.value)} placeholder="10.0.0.0/24"
                   pattern="[0-9a-fA-F.:]+/[0-9]{1,3}" spellCheck={false} autoComplete="off" />
          </Field>
          <Field label="Cluster network (optional)" hint="A separate network for replication and recovery traffic.">
            <input className={inputCls} value={clusterNetwork} onChange={(e) => setClusterNetwork(e.target.value)} placeholder="10.10.0.0/24"
                   pattern="[0-9a-fA-F.:]+/[0-9]{1,3}" spellCheck={false} autoComplete="off" />
          </Field>
          <Field label="Copies (size)" hint="Default for new pools. 3 needs OSDs on three nodes.">
            <input className={inputCls} type="number" min={1} max={7} required value={size} onChange={(e) => setSize(e.target.value)} />
          </Field>
          <Field label="Min. copies (min_size)" hint="Below this many copies, writes stop.">
            <input className={inputCls} type="number" min={1} max={Number(size) || 7} required value={minSize} onChange={(e) => setMinSize(e.target.value)} />
          </Field>
          <div className="lp-pa-field-wide">
            <Check label={`Create the first monitor and manager on ${node}`} checked={firstMon} onChange={setFirstMon}
                   hint="Ceph needs at least one monitor before anything else works." />
          </div>
          <div className="lp-pa-field-wide flex items-center gap-3">
            <Btn type="submit" tone="primary" icon={Settings2} busy={busy('init')} disabled={!isAdmin}
                 title={isAdmin ? undefined : 'Only an administrator can configure Ceph'}>Configure Ceph</Btn>
            {step && <span role="status" className="text-sm text-gray-600">{step}</span>}
          </div>
        </fieldset>
      </form>
    </Section>
  );
};
