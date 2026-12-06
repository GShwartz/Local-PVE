import { useState } from 'react';
import { ArrowUpCircle, FileText, PackageCheck, Plus, RefreshCw } from 'lucide-react';
import api from '../../../api';
import { useAccess } from '../../../access';
import type { AdminView } from '../adminNav';
import { enc, usePveAction, usePveQuery, type AddAlert } from '../pveAdminApi';
import {
  AdminPage, Btn, DataTable, Empty, FormDialog, Field, KeyValues, LoadError, Loading, Note, Pill, Section, fmtTime,
  inputCls, useConfirm,
} from '../ui';
import NodeTerminalDialog from './updates/NodeTerminalDialog';

/*
 * PVE Management → Updates: what apt would upgrade on the node, Refresh (apt-get update as a task), Upgrade
 * (Proxmox's own way: `apt dist-upgrade` in a node terminal, root@pam only), changelogs, the key package
 * versions and the APT repositories (enable/disable, add a standard one).
 */
interface Pkg { package: string; title?: string; old?: string; new?: string; origin?: string; section?: string; priority?: string; description?: string }
interface UpdatesData {
  packages: Pkg[];
  versions: { package: string; version?: string; running?: string }[];
  last_refresh: { time?: number; status?: string; upid?: string } | null;
  subscription: { status?: string; level?: string; message?: string } | null;
}
interface RepoEntry { index: number; enabled: boolean; types: string[]; uris: string[]; suites: string[]; components: string[]; comment?: string; origin?: string; notes: string[] }
interface ReposData {
  files: { path: string; type?: string; entries: RepoEntry[] }[];
  errors: { path: string; error: string }[];
  standard: { handle: string; name: string; status?: number | null; description?: string }[];
  digest?: string;
}

const signedInAs = () => (localStorage.getItem('ticket') ?? '').split(':')[1] ?? '';

const UpdatesView = ({ view, addAlert }: { view: AdminView; addAlert: AddAlert }) => {
  const node = view.node!;
  const { isAdmin } = useAccess();
  const base = `/pve/nodes/${enc(node)}/updates`;
  const updates = usePveQuery<UpdatesData>(['updates', node], base);
  const repos = usePveQuery<ReposData>(['repos', node], `${base}/repositories`);
  const { run, busy } = usePveAction(addAlert);
  const [dialog, confirm] = useConfirm();
  const [changelog, setChangelog] = useState<Pkg | null>(null);
  const [upgrade, setUpgrade] = useState(false);
  const [addRepo, setAddRepo] = useState(false);
  const isRoot = signedInAs() === 'root@pam';

  const refresh = () => run('refresh', () => api.post(`${base}/refresh`), {
    node, success: `Package lists on ${node} refreshed`, failure: 'Refresh failed', invalidate: [['updates', node]],
  });

  const toggleRepo = async (path: string, e: RepoEntry) => {
    if (e.enabled && !(await confirm({
      title: 'Disable this repository?', confirmLabel: 'Disable', tone: 'warning',
      message: <>apt stops installing updates from <code>{e.uris.join(' ')}</code> ({e.suites.join(' ')} {e.components.join(' ')}).</>,
    }))) return;
    await run(`repo:${path}:${e.index}`, () => api.put(`${base}/repositories`, { path, index: e.index, enabled: !e.enabled, digest: repos.data?.digest }), {
      success: `Repository ${e.enabled ? 'disabled' : 'enabled'}`, failure: 'Change failed', invalidate: [['repos', node]],
    });
  };

  const pkgs = updates.data?.packages ?? [];
  const pveCount = pkgs.filter((p) => p.origin === 'Proxmox').length;
  const sub = updates.data?.subscription;
  const enterpriseOn = repos.data?.files.some((f) => f.entries.some((e) => e.enabled && e.uris.some((u) => u.includes('enterprise.proxmox.com'))));
  const noSubscription = sub && sub.status && sub.status.toLowerCase() !== 'active';

  return (
    <AdminPage
      title="Updates"
      crumb={`Node ${node}`}
      icon={PackageCheck}
      subtitle="Package updates, versions and APT repositories of this node."
      actions={
        <>
          <Btn icon={RefreshCw} size="sm" onClick={() => { void updates.refetch(); void repos.refetch(); }} busy={updates.isFetching && !updates.isLoading}>Reload</Btn>
          <Btn icon={RefreshCw} size="sm" onClick={refresh} busy={busy('refresh')} disabled={!isAdmin}
               title={isAdmin ? 'apt-get update: fetch the latest package lists' : 'Only an administrator can refresh'}>Refresh</Btn>
          <Btn icon={ArrowUpCircle} size="sm" tone="primary" onClick={() => setUpgrade(true)} disabled={!isAdmin || !isRoot || !pkgs.length}
               title={!isAdmin ? 'Only an administrator can upgrade'
                 : !isRoot ? 'Proxmox runs the upgrade only for root@pam: sign in as root to upgrade'
                 : !pkgs.length ? 'Nothing to upgrade' : 'Open a terminal on the node running apt dist-upgrade'}>
            Upgrade
          </Btn>
        </>
      }
    >
      {dialog}
      {updates.error ? <LoadError error={updates.error} what="the node's updates" privilege="Sys.Audit" path={`/nodes/${node}`} />
        : updates.isLoading ? <Loading /> : (
        <>
          <Section title="Status">
            <KeyValues items={[
              ['Updates available', pkgs.length ? <>{pkgs.length} package{pkgs.length === 1 ? '' : 's'}{pveCount ? <> ({pveCount} from Proxmox)</> : null}</> : 'Up to date'],
              ['Last refresh', updates.data?.last_refresh?.time
                ? <>{fmtTime(updates.data.last_refresh.time)} {updates.data.last_refresh.status && updates.data.last_refresh.status !== 'OK'
                    ? <Pill tone="red">{updates.data.last_refresh.status}</Pill> : null}</>
                : 'Never (in the task history)'],
              ['Subscription', sub ? <>{sub.status ?? 'unknown'}{sub.level ? ` (${sub.level})` : ''}</> : '—'],
            ]} />
            {isAdmin && !isRoot && pkgs.length > 0 && (
              <div className="mt-3"><Note>Proxmox installs upgrades only for <code>root@pam</code>. Sign in as root to use Upgrade; Refresh works for any administrator.</Note></div>
            )}
            {enterpriseOn && noSubscription && (
              <div className="mt-3"><Note tone="warn">The enterprise repository is enabled but this node has no active subscription, so Refresh fails with 401 for it. Disable it below and add the no-subscription repository.</Note></div>
            )}
          </Section>

          <Section title="Available updates" description="Proxmox packages first." flush>
            <DataTable<Pkg>
              caption="Available package updates"
              rows={pkgs}
              rowKey={(p) => p.package}
              empty="No updates. Refresh to check again."
              columns={[
                { key: 'package', label: 'Package', render: (p) => <span title={p.title}>{p.package}</span> },
                { key: 'origin', label: 'Origin', render: (p) => <Pill tone={p.origin === 'Proxmox' ? 'blue' : 'gray'}>{p.origin ?? '—'}</Pill> },
                { key: 'old', label: 'Installed', render: (p) => <code className="text-xs">{p.old}</code> },
                { key: 'new', label: 'New', render: (p) => <code className="text-xs">{p.new}</code> },
                { key: 'section', label: 'Section' },
              ]}
              actions={(p) => <Btn size="sm" tone="ghost" icon={FileText} onClick={() => setChangelog(p)} aria-label={`Changelog of ${p.package}`}>Changelog</Btn>}
            />
          </Section>

          {!!updates.data?.versions.length && (
            <Section title="Package versions" description="Installed versions of the main Proxmox VE packages." flush>
              <DataTable
                caption="Installed versions"
                rows={updates.data.versions}
                rowKey={(v) => v.package}
                columns={[
                  { key: 'package', label: 'Package' },
                  { key: 'version', label: 'Version', render: (v) => <code className="text-xs">{v.version ?? '—'}</code> },
                  { key: 'running', label: 'Running', render: (v) => v.running ? <code className="text-xs">{v.running}</code> : '—' },
                ]}
              />
            </Section>
          )}
        </>
      )}

      <Section
        title="Repositories"
        description="APT sources of this node. Changes take effect at the next Refresh."
        actions={isAdmin && repos.data ? <Btn size="sm" icon={Plus} onClick={() => setAddRepo(true)}>Add</Btn> : undefined}
        flush
      >
        {repos.error ? <div className="lp-pa-section-body"><LoadError error={repos.error} what="the repositories" privilege="Sys.Audit" path={`/nodes/${node}`} /></div>
          : repos.isLoading ? <div className="lp-pa-section-body"><Loading /></div> : (
          <>
            {repos.data?.errors.map((e) => (
              <div key={e.path} className="lp-pa-section-body"><Note tone="error">{e.path}: {e.error}</Note></div>
            ))}
            <DataTable<{ path: string; e: RepoEntry }>
              caption="APT repositories"
              rows={(repos.data?.files ?? []).flatMap((f) => f.entries.map((e) => ({ path: f.path, e })))}
              rowKey={(r) => `${r.path}#${r.e.index}`}
              empty="No repositories configured."
              columns={[
                { key: 'uri', label: 'Repository', render: (r) => (
                  <span className="block min-w-0">
                    <span className="block break-all">{r.e.uris.join(' ')}</span>
                    <span className="block text-xs font-normal text-gray-500">{r.e.suites.join(' ')} · {r.e.components.join(' ')}</span>
                  </span>
                ) },
                { key: 'origin', label: 'Origin', render: (r) => r.e.origin ?? '—' },
                { key: 'file', label: 'File', render: (r) => <code className="text-xs break-all">{r.path.replace('/etc/apt/', '')}</code> },
                { key: 'enabled', label: 'Status', render: (r) => (
                  <span className="inline-flex flex-wrap gap-1">
                    <Pill tone={r.e.enabled ? 'green' : 'gray'}>{r.e.enabled ? 'Enabled' : 'Disabled'}</Pill>
                    {r.e.notes.map((n) => <Pill key={n} tone="amber">{n}</Pill>)}
                  </span>
                ) },
              ]}
              actions={isAdmin ? (r) => (
                <Btn size="sm" busy={busy(`repo:${r.path}:${r.e.index}`)} onClick={() => void toggleRepo(r.path, r.e)}>
                  {r.e.enabled ? 'Disable' : 'Enable'}
                </Btn>
              ) : undefined}
            />
          </>
        )}
      </Section>

      {changelog && <ChangelogDialog node={node} pkg={changelog} onClose={() => setChangelog(null)} />}
      {addRepo && repos.data && (
        <AddRepoDialog node={node} repos={repos.data} addAlert={addAlert} onClose={() => setAddRepo(false)} />
      )}
      {upgrade && (
        <NodeTerminalDialog node={node} cmd="upgrade" title={`Upgrade ${node}`}
                            onClose={() => setUpgrade(false)} onExit={() => { void updates.refetch(); }} />
      )}
    </AdminPage>
  );
};

const ChangelogDialog = ({ node, pkg, onClose }: { node: string; pkg: Pkg; onClose: () => void }) => {
  const q = usePveQuery<{ changelog: string }>(['changelog', node, pkg.package],
    `/pve/nodes/${enc(node)}/updates/changelog`, { params: { name: pkg.package }, staleTime: 5 * 60_000 });
  return (
    <FormDialog title={`Changelog: ${pkg.package} ${pkg.new ?? ''}`} submitLabel="Close" onSubmit={onClose} onClose={onClose} wide info>
      {pkg.description && <p className="text-sm text-gray-600">{pkg.description}</p>}
      {q.isLoading ? <Loading /> : q.error ? <LoadError error={q.error} what="the changelog" />
        : q.data?.changelog ? <pre className="lp-pa-log">{q.data.changelog}</pre> : <Empty>No changelog.</Empty>}
    </FormDialog>
  );
};

const AddRepoDialog = ({ node, repos, addAlert, onClose }: { node: string; repos: ReposData; addAlert: AddAlert; onClose: () => void }) => {
  const options = repos.standard.filter((s) => s.status == null);
  const [handle, setHandle] = useState(options[0]?.handle ?? '');
  const { run, busy } = usePveAction(addAlert);
  const chosen = repos.standard.find((s) => s.handle === handle);
  return (
    <FormDialog
      title="Add a standard repository"
      submitLabel="Add"
      busy={busy('add')}
      onClose={onClose}
      onSubmit={async () => {
        if (await run('add', () => api.post(`/pve/nodes/${enc(node)}/updates/repositories`, { handle, digest: repos.digest }), {
          success: `${chosen?.name ?? handle} added`, failure: 'Adding the repository failed', invalidate: [['repos', node]],
        })) onClose();
      }}
    >
      {options.length ? (
        <>
          <Field label="Repository">
            <select className={inputCls} value={handle} onChange={(e) => setHandle(e.target.value)} required>
              {options.map((s) => <option key={s.handle} value={s.handle}>{s.name}</option>)}
            </select>
          </Field>
          {chosen?.description && <p className="text-xs text-gray-500">{chosen.description}</p>}
        </>
      ) : <Empty>Every standard repository is already configured.</Empty>}
    </FormDialog>
  );
};

export default UpdatesView;
