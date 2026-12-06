import { useEffect, useState } from 'react';
import { BadgeCheck, KeyRound, Pencil, Plus, ShieldCheck, Trash2, X } from 'lucide-react';
import api from '../../../api';
import { useAccess } from '../../../access';
import type { AdminView } from '../adminNav';
import { enc, errorText, usePveAction, usePveQuery, type AddAlert } from '../pveAdminApi';
import {
  AdminPage, Btn, Check, DataTable, Empty, Field, FormDialog, LoadError, Loading, Note, Pill, RefreshButton, Section,
  fmtTime, inputCls, useConfirm,
} from '../ui';

/*
 * Datacenter Management → ACME: ACME accounts (Let's Encrypt or any ACME directory, e.g. the dev step-ca),
 * challenge plugins (standalone HTTP or a DNS API), and each node's certificate domains + order/renew.
 * Plugin credentials are write-only: the page lists only their key names.
 */
interface Account { name: string; directory?: string; tos?: string; contact: string[]; status?: string; created?: string }
interface Plugin { id: string; type: string; api?: string; data_keys: string[]; disable: boolean; nodes: string[]; validation_delay?: number; alias?: string; digest?: string }
interface NodeAcme {
  account: string; domains: { domain: string; plugin: string }[]; readable: boolean; digest?: string;
  certificates: { filename: string; subject?: string; issuer?: string; notbefore?: number; notafter?: number; san: string[]; fingerprint?: string }[];
}
interface AcmeData {
  accounts: Account[]; plugins: Plugin[]; directories: { name: string; url: string }[];
  dns_apis: { id: string; name: string; fields: string[] }[]; nodes: Record<string, NodeAcme>;
}

const KEY = ['dc-acme'];

const AcmeView = ({ addAlert }: { view: AdminView; addAlert: AddAlert }) => {
  const { isAdmin } = useAccess();
  const q = usePveQuery<AcmeData>(KEY, '/pve/datacenter/acme');
  const { run, busy } = usePveAction(addAlert);
  const [dialog, confirm] = useConfirm();
  const [register, setRegister] = useState(false);
  const [editAcct, setEditAcct] = useState<Account | null>(null);
  const [plugin, setPlugin] = useState<Plugin | 'new' | null>(null);

  const deactivate = async (a: Account) => {
    if (!(await confirm({ title: `Deactivate account ${a.name}?`, confirmLabel: 'Deactivate',
      message: <>The account is deactivated at the CA and removed here. Certificates it issued stay valid until they expire; renewals need another account.</> }))) return;
    await run(`acct:${a.name}`, () => api.delete(`/pve/datacenter/acme/accounts/${enc(a.name)}`).then((r) => r.data), {
      node: undefined, success: `Account ${a.name} deactivated`, failure: 'Deactivate failed', invalidate: [KEY],
    });
  };
  const removePlugin = async (p: Plugin) => {
    if (!(await confirm({ title: `Remove plugin ${p.id}?`, confirmLabel: 'Remove',
      message: <>Domains that use it can't be validated until they use another plugin.</> }))) return;
    await run(`pl:${p.id}`, () => api.delete(`/pve/datacenter/acme/plugins/${enc(p.id)}`), {
      success: `Plugin ${p.id} removed`, failure: 'Remove failed', invalidate: [KEY],
    });
  };

  return (
    <AdminPage
      title="ACME"
      crumb="Datacenter"
      icon={BadgeCheck}
      subtitle="Automatic certificates for the nodes' web interface: accounts, challenge plugins and domains."
      actions={<RefreshButton onClick={() => void q.refetch()} busy={q.isFetching && !q.isLoading} />}
    >
      {dialog}
      {q.error ? <LoadError error={q.error} what="the ACME settings" privilege="Sys.Audit" path="/" />
        : q.isLoading ? <Loading /> : (
        <>
          <Section title="Accounts" description="An account at an ACME certificate authority. Registering contacts the CA."
                   actions={isAdmin ? <Btn size="sm" icon={Plus} onClick={() => setRegister(true)}>Register account</Btn> : undefined} flush>
            <DataTable<Account>
              caption="ACME accounts"
              rows={q.data!.accounts}
              rowKey={(a) => a.name}
              empty="No ACME account yet. Register one to order certificates."
              columns={[
                { key: 'name', label: 'Name' },
                { key: 'contact', label: 'Contact', render: (a) => a.contact.join(', ') || '—' },
                { key: 'directory', label: 'Directory', render: (a) => <span className="break-all">{dirName(q.data!, a.directory)}</span> },
                { key: 'status', label: 'Status', render: (a) => <Pill tone={a.status === 'valid' ? 'green' : 'amber'}>{a.status ?? 'unknown'}</Pill> },
                { key: 'created', label: 'Created', render: (a) => a.created ? new Date(a.created).toLocaleDateString() : '—' },
              ]}
              actions={isAdmin ? (a) => <>
                <Btn size="sm" tone="ghost" icon={Pencil} onClick={() => setEditAcct(a)} aria-label={`Edit ${a.name}`}>Edit</Btn>
                <Btn size="sm" tone="ghost" icon={Trash2} busy={busy(`acct:${a.name}`)} onClick={() => void deactivate(a)} aria-label={`Deactivate ${a.name}`}>Deactivate</Btn>
              </> : undefined}
            />
          </Section>

          <Section title="Challenge plugins" description="How the CA checks you own a domain: standalone (HTTP on port 80 of the node) or a DNS provider's API."
                   actions={isAdmin ? <Btn size="sm" icon={Plus} onClick={() => setPlugin('new')}>Add plugin</Btn> : undefined} flush>
            <DataTable<Plugin>
              caption="ACME challenge plugins"
              rows={q.data!.plugins}
              rowKey={(p) => p.id}
              columns={[
                { key: 'id', label: 'Plugin' },
                { key: 'type', label: 'Type', render: (p) => p.type === 'dns' ? `DNS · ${apiName(q.data!, p.api)}` : 'Standalone HTTP' },
                { key: 'data', label: 'Credentials', render: (p) => p.data_keys.length ? <code className="text-xs">{p.data_keys.join(', ')}</code> : '—' },
                { key: 'disable', label: 'Status', render: (p) => <Pill tone={p.disable ? 'gray' : 'green'}>{p.disable ? 'Disabled' : 'Enabled'}</Pill> },
              ]}
              actions={isAdmin ? (p) => p.id === 'standalone' ? null : <>
                <Btn size="sm" tone="ghost" icon={Pencil} onClick={() => setPlugin(p)} aria-label={`Edit ${p.id}`}>Edit</Btn>
                <Btn size="sm" tone="ghost" icon={Trash2} busy={busy(`pl:${p.id}`)} onClick={() => void removePlugin(p)} aria-label={`Remove ${p.id}`}>Remove</Btn>
              </> : undefined}
            />
          </Section>

          {Object.entries(q.data!.nodes).map(([node, info]) => (
            <NodeCertificates key={node} node={node} info={info} data={q.data!} addAlert={addAlert} />
          ))}
        </>
      )}
      {register && q.data && <RegisterDialog data={q.data} addAlert={addAlert} onClose={() => setRegister(false)} />}
      {editAcct && <EditAccountDialog acct={editAcct} addAlert={addAlert} onClose={() => setEditAcct(null)} />}
      {plugin && q.data && <PluginDialog plugin={plugin === 'new' ? null : plugin} data={q.data} addAlert={addAlert} onClose={() => setPlugin(null)} />}
    </AdminPage>
  );
};

const dirName = (d: AcmeData, url?: string) => d.directories.find((x) => x.url === url)?.name ?? url ?? '—';
const apiName = (d: AcmeData, id?: string) => d.dns_apis.find((x) => x.id === id)?.name ?? id ?? '?';

const NodeCertificates = ({ node, info, data, addAlert }: { node: string; info: NodeAcme; data: AcmeData; addAlert: AddAlert }) => {
  const { isAdmin } = useAccess();
  const [account, setAccount] = useState(info.account);
  const [domains, setDomains] = useState(info.domains.map(({ domain, plugin }) => ({ domain, plugin })));
  const { run, busy } = usePveAction(addAlert);
  const [dialog, confirm] = useConfirm();
  useEffect(() => { setAccount(info.account); setDomains(info.domains.map(({ domain, plugin }) => ({ domain, plugin }))); }, [info]);
  const dirty = account !== info.account || JSON.stringify(domains) !== JSON.stringify(info.domains.map(({ domain, plugin }) => ({ domain, plugin })));

  const save = () => run(`dom:${node}`, () => api.put(`/pve/datacenter/acme/nodes/${enc(node)}/domains`, { account, domains }), {
    success: `Certificate domains of ${node} saved`, failure: 'Save failed', invalidate: [KEY],
  });
  const order = async () => {
    if (!(await confirm({ title: `Order a certificate for ${node}?`, confirmLabel: 'Order', tone: 'warning',
      message: <>The CA validates {domains.map((d) => d.domain).join(', ')}; on success the node's web interface (port 8006) restarts with the new certificate, so open consoles reconnect.</> }))) return;
    await run(`order:${node}`, () => api.post(`/pve/datacenter/acme/nodes/${enc(node)}/order`), {
      node, success: `Certificate for ${node} ordered and installed`, failure: 'Order failed', invalidate: [KEY],
    });
  };

  return (
    <Section title={<span className="flex items-center gap-2"><ShieldCheck size={15} aria-hidden="true" />Node {node}: certificate</span>}
             description="The domains this node's certificate covers (at most 6) and how each one is validated.">
      {dialog}
      {!info.readable ? <Note tone="warn">Your account can't read this node's configuration (Sys.Audit on /nodes/{node}).</Note> : (
        <div className="space-y-4">
          <div className="lp-pa-form">
            <Field label="Account">
              <select className={inputCls} value={account} disabled={!isAdmin} onChange={(e) => setAccount(e.target.value)}>
                {[...new Set([account, ...data.accounts.map((a) => a.name)])].map((a) => <option key={a} value={a}>{a}</option>)}
              </select>
            </Field>
          </div>
          {domains.length ? (
            <ul className="space-y-2">
              {domains.map((d, i) => (
                <li key={i} className="flex flex-wrap items-end gap-2">
                  <Field label={`Domain ${i + 1}`}>
                    <input className={inputCls} value={d.domain} disabled={!isAdmin} required pattern="(\*\.)?([A-Za-z0-9\-]+\.)+[A-Za-z]{2,}"
                           onChange={(e) => setDomains(domains.map((x, j) => j === i ? { ...x, domain: e.target.value } : x))} />
                  </Field>
                  <Field label="Plugin">
                    <select className={inputCls} value={d.plugin} disabled={!isAdmin}
                            onChange={(e) => setDomains(domains.map((x, j) => j === i ? { ...x, plugin: e.target.value } : x))}>
                      {data.plugins.map((p) => <option key={p.id} value={p.id}>{p.id}</option>)}
                    </select>
                  </Field>
                  {isAdmin && <Btn size="sm" tone="ghost" icon={X} onClick={() => setDomains(domains.filter((_, j) => j !== i))} aria-label={`Remove ${d.domain || 'domain'}`}>Remove</Btn>}
                </li>
              ))}
            </ul>
          ) : <Empty>No domains. Add the node's DNS name (e.g. {node}.home.lab).</Empty>}
          {isAdmin && (
            <div className="flex flex-wrap gap-2">
              <Btn size="sm" icon={Plus} disabled={domains.length >= 6} onClick={() => setDomains([...domains, { domain: '', plugin: 'standalone' }])}>Add domain</Btn>
              <Btn size="sm" tone="primary" disabled={!dirty} busy={busy(`dom:${node}`)} onClick={() => void save()}>Save domains</Btn>
              <Btn size="sm" icon={KeyRound} disabled={dirty || !domains.length || !data.accounts.length} busy={busy(`order:${node}`)} onClick={() => void order()}
                   title={dirty ? 'Save the domains first' : !data.accounts.length ? 'Register an account first' : 'Order or renew the certificate now'}>Order certificate</Btn>
            </div>
          )}
          <DataTable
            caption={`Certificates of ${node}`}
            rows={info.certificates}
            rowKey={(c) => c.filename}
            empty="No certificate information."
            columns={[
              { key: 'filename', label: 'File' },
              { key: 'subject', label: 'Subject', render: (c) => <span className="break-all">{c.subject ?? '—'}</span> },
              { key: 'issuer', label: 'Issuer', render: (c) => <span className="break-all">{c.issuer ?? '—'}</span> },
              { key: 'notafter', label: 'Expires', render: (c) => {
                const soon = c.notafter && c.notafter * 1000 - Date.now() < 30 * 86400_000;
                return <span className={soon ? 'text-red-600 font-semibold' : ''}>{fmtTime(c.notafter)}</span>;
              } },
              { key: 'san', label: 'Names', render: (c) => <span className="break-all">{c.san.join(', ') || '—'}</span> },
            ]}
          />
        </div>
      )}
    </Section>
  );
};

const RegisterDialog = ({ data, addAlert, onClose }: { data: AcmeData; addAlert: AddAlert; onClose: () => void }) => {
  const [name, setName] = useState(data.accounts.some((a) => a.name === 'default') ? '' : 'default');
  const [contact, setContact] = useState('');
  const [dirChoice, setDirChoice] = useState(data.directories[0]?.url ?? 'custom');
  const [custom, setCustom] = useState('');
  const [tos, setTos] = useState<string | null>(null);
  const [tosErr, setTosErr] = useState('');
  const [agree, setAgree] = useState(false);
  const [eab, setEab] = useState({ kid: '', key: '' });
  const { run, busy } = usePveAction(addAlert);
  const directory = dirChoice === 'custom' ? custom : dirChoice;

  useEffect(() => {
    setTos(null); setTosErr(''); setAgree(false);
    if (!directory.startsWith('https://')) return;
    const t = setTimeout(() => {
      api.get<{ tos?: string }>('/pve/datacenter/acme/tos', { params: { directory } })
        .then((r) => setTos(r.data.tos ?? '')).catch((e) => setTosErr(errorText(e)));
    }, 400);
    return () => clearTimeout(t);
  }, [directory]);

  const save = async () => {
    if (tos && !agree) { addAlert('Accept the terms of service first', 'error'); return; }
    const ok = await run('reg', () => api.post('/pve/datacenter/acme/accounts', {
      name, contact, directory, tos_url: tos || undefined, eab_kid: eab.kid || undefined, eab_hmac_key: eab.key || undefined,
    }).then((r) => r.data), { node: undefined, success: `Account ${name} registered`, failure: 'Registration failed', invalidate: [KEY] });
    if (ok) onClose();
  };

  return (
    <FormDialog title="Register an ACME account" submitLabel="Register" onClose={onClose} onSubmit={save} busy={busy('reg')}>
      <Field label="Account name"><input className={inputCls} required pattern="[A-Za-z][A-Za-z0-9_\-]*[A-Za-z0-9]" value={name} onChange={(e) => setName(e.target.value)} /></Field>
      <Field label="Email" hint="The CA sends expiry warnings here."><input className={inputCls} type="email" required value={contact} onChange={(e) => setContact(e.target.value)} /></Field>
      <Field label="Directory">
        <select className={inputCls} value={dirChoice} onChange={(e) => setDirChoice(e.target.value)}>
          {data.directories.map((d) => <option key={d.url} value={d.url}>{d.name}</option>)}
          <option value="custom">Custom (e.g. a private CA)</option>
        </select>
      </Field>
      {dirChoice === 'custom' && (
        <Field label="Directory URL" hint="https://…/directory"><input className={inputCls} type="url" required pattern="https://.*" value={custom} onChange={(e) => setCustom(e.target.value)} /></Field>
      )}
      {tosErr && <Note tone="error">Couldn't read the directory: {tosErr}</Note>}
      {tos && <Check label="I accept the terms of service" checked={agree} onChange={setAgree} hint={<a href={tos} target="_blank" rel="noreferrer noopener" className="underline break-all">{tos}</a>} />}
      <details className="text-sm">
        <summary className="cursor-pointer text-gray-600">External account binding (some CAs need it)</summary>
        <div className="mt-2 grid gap-3">
          <Field label="EAB key ID"><input className={inputCls} autoComplete="off" value={eab.kid} onChange={(e) => setEab({ ...eab, kid: e.target.value })} /></Field>
          <Field label="EAB HMAC key"><input className={inputCls} type="password" autoComplete="off" value={eab.key} onChange={(e) => setEab({ ...eab, key: e.target.value })} /></Field>
        </div>
      </details>
    </FormDialog>
  );
};

const EditAccountDialog = ({ acct, addAlert, onClose }: { acct: Account; addAlert: AddAlert; onClose: () => void }) => {
  const [contact, setContact] = useState(acct.contact[0] ?? '');
  const { run, busy } = usePveAction(addAlert);
  return (
    <FormDialog title={`Edit account ${acct.name}`} onClose={onClose} busy={busy('save')}
                onSubmit={async () => { if (await run('save', () => api.put(`/pve/datacenter/acme/accounts/${enc(acct.name)}`, { contact }).then((r) => r.data),
                  { success: 'Contact changed', failure: 'Change failed', invalidate: [KEY] })) onClose(); }}>
      <Field label="Email"><input className={inputCls} type="email" required value={contact} onChange={(e) => setContact(e.target.value)} /></Field>
    </FormDialog>
  );
};

const PluginDialog = ({ plugin, data, addAlert, onClose }: { plugin: Plugin | null; data: AcmeData; addAlert: AddAlert; onClose: () => void }) => {
  const [id, setId] = useState(plugin?.id ?? '');
  const [apiId, setApiId] = useState(plugin?.api ?? data.dns_apis[0]?.id ?? '');
  const [creds, setCreds] = useState('');
  const [delay, setDelay] = useState(plugin?.validation_delay != null ? String(plugin.validation_delay) : '30');
  const [enabled, setEnabled] = useState(!(plugin?.disable ?? false));
  const { run, busy } = usePveAction(addAlert);
  const fields = data.dns_apis.find((a) => a.id === apiId)?.fields ?? [];

  const save = async () => {
    const body = { id, type: 'dns', api: apiId, data: creds || undefined, validation_delay: delay, disable: !enabled, digest: plugin?.digest };
    const ok = await run('save', () => plugin ? api.put(`/pve/datacenter/acme/plugins/${enc(plugin.id)}`, body) : api.post('/pve/datacenter/acme/plugins', body), {
      success: plugin ? `Plugin ${id} saved` : `Plugin ${id} added`, failure: 'Save failed', invalidate: [KEY],
    });
    if (ok) onClose();
  };

  return (
    <FormDialog title={plugin ? `Edit plugin ${plugin.id}` : 'Add a DNS challenge plugin'} onClose={onClose} onSubmit={save} busy={busy('save')} submitLabel={plugin ? 'Save' : 'Add'}>
      {!plugin && <Field label="Plugin ID"><input className={inputCls} required pattern="[A-Za-z][A-Za-z0-9_\-]*[A-Za-z0-9]" value={id} onChange={(e) => setId(e.target.value)} placeholder="cloudflare" /></Field>}
      <Field label="DNS API">
        <select className={inputCls} value={apiId} onChange={(e) => setApiId(e.target.value)} required>
          {data.dns_apis.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
        </select>
      </Field>
      <Field label="API credentials" hint={<>One <code>KEY=value</code> per line{fields.length ? <>: {fields.map((f) => <code key={f} className="mr-1">{f}</code>)}</> : null}.{plugin ? ' Leave empty to keep the saved ones.' : ''}</>}>
        <textarea className={inputCls} required={!plugin} value={creds} onChange={(e) => setCreds(e.target.value)} spellCheck={false} autoComplete="off"
                  placeholder={fields.length ? fields.map((f) => `${f}=`).join('\n') : 'KEY=value'} />
      </Field>
      <Field label="Validation delay (seconds)" hint="Wait this long for DNS to spread before the CA checks.">
        <input className={inputCls} type="number" min={0} max={172800} value={delay} onChange={(e) => setDelay(e.target.value)} />
      </Field>
      <Check label="Enabled" checked={enabled} onChange={setEnabled} />
    </FormDialog>
  );
};

export default AcmeView;
