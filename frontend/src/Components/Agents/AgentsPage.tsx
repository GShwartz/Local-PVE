import { useId, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { FiSlash } from 'react-icons/fi';
import { Download, KeyRound, Pencil, Plus, Power, Terminal, Trash2, TriangleAlert } from 'lucide-react';
import ConfirmActionDialog from '../TableComponents/ActionButtons/ConfirmActionDialog';
import CopyButton from './CopyButton';
import {
  agentErrorText, agentsKey, createToken, fetchAgents, fetchInstallInfo, fetchTokens, installInfoKey, revokeToken, tokensKey,
  type CreatedEnrollmentToken, type EnrollmentToken, type InstallInfo,
} from './agentsApi';
import { agentLabel, formatDateTime, formatRelative, osLabel } from './agentUtils';
import { AgentStatus } from './AgentsTable';
import { useAgentAdmin } from './useAgentAdmin';
import { useAccess } from '../../access';
import ReadOnlyNote from '../common/ReadOnlyNote';
import { useAgentRunner } from './useAgentJob';
import { Spinner } from './cards/common';

const EXPIRY_CHOICES = [1, 24, 72, 168, 720];
const hoursLabel = (h: number) => (h < 24 ? `${h} hour${h > 1 ? 's' : ''}` : `${h / 24} day${h > 24 ? 's' : ''}`);

/** The install commands carry a token placeholder (`token_placeholder`, "<TOKEN>"); a fresh
 *  token on screen is filled in. */
const fillToken = (cmd: string, token: string | null, placeholder = '<TOKEN>') =>
  (token && placeholder ? cmd.split(placeholder).join(token) : cmd);

const tokenState = (t: EnrollmentToken, now: number) => {
  if (t.revoked) return { label: 'Revoked', cls: 'bg-gray-200 text-gray-700', active: false };
  if (t.expires_at && Date.parse(t.expires_at) <= now) return { label: 'Expired', cls: 'bg-gray-200 text-gray-700', active: false };
  if (t.uses >= t.max_uses) return { label: 'Used up', cls: 'bg-gray-200 text-gray-700', active: false };
  if (t.active === false) return { label: 'Inactive', cls: 'bg-gray-200 text-gray-700', active: false };
  return { label: 'Active', cls: 'bg-emerald-100 text-emerald-800', active: true };
};

const Panel = ({ title, icon, children, id, aside }: {
  title: string; icon: React.ReactNode; children: React.ReactNode; id: string; aside?: React.ReactNode;
}) => (
  <section aria-labelledby={id} className="rounded-xl border border-gray-200 bg-white shadow-sm">
    <div className="flex flex-wrap items-center justify-between gap-2 px-5 py-3 border-b border-gray-200">
      <h3 id={id} className="flex items-center gap-2 text-sm font-semibold text-gray-900">{icon}{title}</h3>
      {aside}
    </div>
    <div className="p-5">{children}</div>
  </section>
);

const CommandBlock = ({ id, label, command }: { id: string; label: string; command: string }) => (
  <div>
    <div className="flex items-center justify-between gap-2 mb-1">
      <span className="text-xs font-semibold text-gray-600">{label}</span>
      <CopyButton targetId={id} label={`Copy the ${label} command`} />
    </div>
    <pre className="lp-ag-term lp-ag-cmd"><code id={id}>{command}</code></pre>
  </div>
);

const formatMb = (bytes: number) => `${(bytes / (1024 * 1024)).toFixed(1)} MB`;

/** The single-exe agent for Windows (no Python needed): download link, one-liner, and the arguments to run it with. */
const ExeBlock = ({ uid, info, token }: { uid: string; info: InstallInfo; token: string | null }) => {
  if (!info.windows_exe_command) return null;
  const exe = info.windows_exe;
  return (
    <div className="space-y-3 rounded-lg border border-gray-200 p-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="text-sm font-semibold text-gray-700">Windows: lpve-agent.exe <span className="font-normal text-gray-500">(recommended, no Python needed)</span></span>
        {exe && info.windows_exe_url ? (
          <a href={info.windows_exe_url} download="lpve-agent.exe"
            className="inline-flex items-center gap-1.5 rounded-md bg-blue-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-blue-700 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600">
            <Download size={15} aria-hidden="true" /> Download v{exe.version} ({formatMb(exe.size)})
          </a>
        ) : (
          <span className="text-xs text-amber-700">Not built on this server yet: run <code>agent/build_exe.ps1</code>.</span>
        )}
      </div>
      {exe && (
        <>
          <p className="text-xs text-gray-600">
            Double-click the exe and enter the server and the token, or run it from an administrator prompt with these
            arguments. It installs itself to <code>C:\Program Files\LocalPVE-Agent</code> as the <code>LPVEAgent</code> service.
            The exe isn't signed, so Windows SmartScreen may ask you to confirm (More info → Run anyway).
          </p>
          {info.windows_exe_args && (
            <CommandBlock id={`${uid}-exe-args`} label="Arguments for the downloaded exe"
              command={`lpve-agent.exe ${fillToken(info.windows_exe_args, token, info.token_placeholder)}`} />
          )}
          <CommandBlock id={`${uid}-exe`} label="Or download and install in one go (PowerShell, as administrator)"
            command={fillToken(info.windows_exe_command, token, info.token_placeholder)} />
        </>
      )}
    </div>
  );
};

/*
 * Admin page: install commands, enrollment tokens (a new token is shown once, with a copy
 * button), and the enrolled agents (rename, enable/disable, remove).
 */
const AgentsPage = ({ addAlert }: { addAlert: (msg: string, type: string) => void }) => {
  const uid = useId();
  // Tokens, install commands and managing agents are admin-only (the backend refuses them for anyone else);
  // other roles see the enrolled agents only.
  const { isAdmin } = useAccess();
  const install = useQuery({ queryKey: installInfoKey, queryFn: fetchInstallInfo, staleTime: 5 * 60_000, enabled: isAdmin });
  const tokens = useQuery({ queryKey: tokensKey, queryFn: fetchTokens, enabled: isAdmin });
  const agents = useQuery({ queryKey: agentsKey, queryFn: fetchAgents, refetchInterval: 5000 });
  const admin = useAgentAdmin(addAlert);
  const { busy, run } = useAgentRunner(addAlert);

  const [note, setNote] = useState('');
  const [expires, setExpires] = useState(24);
  const [maxUses, setMaxUses] = useState(1);
  const [createError, setCreateError] = useState<string | null>(null);
  const [fresh, setFresh] = useState<CreatedEnrollmentToken | null>(null);
  const [revoke, setRevoke] = useState<EnrollmentToken | null>(null);
  const [showInactive, setShowInactive] = useState(false);
  const now = Date.now();

  const create = async (e: React.FormEvent) => {
    e.preventDefault();
    setCreateError(null);
    const created = await run('create-token', () => createToken({
      note: note.trim() || undefined, expires_hours: expires, max_uses: maxUses,
    }), { refetch: [tokensKey], onError: setCreateError });
    if (created) { setFresh(created); setNote(''); }
  };

  const doRevoke = (t: EnrollmentToken) =>
    run(`revoke-${t.id}`, () => revokeToken(t.id), {
      refetch: [tokensKey], success: `Token${t.note ? ` “${t.note}”` : ''} revoked`,
    }).then(() => { if (fresh?.id === t.id) setFresh(null); });

  const list = tokens.data ?? [];
  const shown = showInactive ? list : list.filter((t) => tokenState(t, now).active);
  const hiddenCount = list.length - list.filter((t) => tokenState(t, now).active).length;
  const freshToken = fresh?.token ?? null;

  return (
    <div className="animate-fade-in-up space-y-5 text-left">
      <div>
        <h2 className="text-xl font-bold text-gray-900">Agents</h2>
        <p className="text-sm text-gray-500 mt-0.5">
          Install the Local-PVE agent on Windows, Linux or macOS machines to manage them from the dashboard (Dashboard → Agents).
        </p>
      </div>

      {!isAdmin && <ReadOnlyNote>Read-only: only an administrator creates enrollment tokens, installs agents and manages them.</ReadOnlyNote>}

      {/* ── New token (shown once) ── */}
      {isAdmin && fresh && (
        <section aria-labelledby={`${uid}-fresh`} className="rounded-xl border-2 border-emerald-300 bg-emerald-50 p-5 space-y-3">
          <h3 id={`${uid}-fresh`} className="flex items-center gap-2 text-sm font-semibold text-emerald-900">
            <KeyRound size={16} aria-hidden="true" /> New enrollment token{fresh.note ? `: ${fresh.note}` : ''}
          </h3>
          <p className="flex items-start gap-2 text-sm text-amber-900">
            <TriangleAlert size={16} aria-hidden="true" className="shrink-0 mt-0.5" />
            Copy it now: it is shown only this once. It enrolls up to {fresh.max_uses} machine{fresh.max_uses > 1 ? 's' : ''}
            {fresh.expires_at ? ` until ${formatDateTime(fresh.expires_at)}` : ''}. Anyone who has it can add a machine, so treat it like a password.
          </p>
          <div className="flex items-center gap-2">
            <code id={`${uid}-token`} className="lp-ag-token">{fresh.token}</code>
            <CopyButton targetId={`${uid}-token`} label="Copy the enrollment token" />
          </div>
          <p className="text-xs text-emerald-900">The install commands further down now include this token.</p>
          <button type="button" onClick={() => setFresh(null)}
            className="px-3 py-1.5 rounded-lg border border-emerald-400 text-emerald-900 text-xs font-semibold hover:bg-emerald-100">
            Done, hide the token
          </button>
        </section>
      )}

      {isAdmin && <div className="grid gap-5">
        {/* ── Tokens ── */}
        <Panel id={`${uid}-tokens`} title="Enrollment tokens" icon={<KeyRound size={16} aria-hidden="true" />}
          aside={hiddenCount > 0 && (
            <label className="flex items-center gap-2 text-xs text-gray-600">
              <input type="checkbox" checked={showInactive} onChange={(e) => setShowInactive(e.target.checked)} />
              Show used, expired and revoked ({hiddenCount})
            </label>
          )}>
          <form onSubmit={create} className="lp-ag-tokenform" aria-describedby={createError ? `${uid}-cerr` : undefined}>
            <label>
              <span>Note</span>
              <input value={note} onChange={(e) => setNote(e.target.value)} maxLength={200} placeholder="e.g. office PCs"
                className="h-8 px-2 text-sm border border-gray-300 rounded-lg" />
            </label>
            <label>
              <span>Expires after</span>
              <select value={expires} onChange={(e) => setExpires(Number(e.target.value))}
                className="h-8 px-2 text-sm border border-gray-300 rounded-lg">
                {EXPIRY_CHOICES.map((h) => <option key={h} value={h}>{hoursLabel(h)}</option>)}
              </select>
            </label>
            <label>
              <span>Machines</span>
              <input type="number" min={1} max={100} required value={maxUses}
                onChange={(e) => setMaxUses(Math.max(1, Math.min(100, Number(e.target.value) || 1)))}
                className="h-8 w-20 px-2 text-sm border border-gray-300 rounded-lg" />
            </label>
            <button type="submit" disabled={busy.has('create-token')}
              className="inline-flex items-center gap-1.5 h-8 px-3 rounded-lg bg-blue-600 hover:bg-blue-700 text-white text-xs font-semibold disabled:opacity-50">
              {busy.has('create-token') ? <Spinner /> : <Plus size={14} aria-hidden="true" />} Create token
            </button>
          </form>
          {createError && <p id={`${uid}-cerr`} role="alert" className="mt-2 text-sm text-red-700">{createError}</p>}

          <div className="mt-4">
            {tokens.isLoading && <p className="flex items-center gap-2 text-sm text-gray-500"><Spinner /> Loading tokens…</p>}
            {tokens.error && <p className="text-sm text-red-700">Couldn't load tokens: {agentErrorText(tokens.error)}</p>}
            {tokens.data && shown.length === 0 && (
              <p className="p-4 text-sm text-gray-500 border border-dashed border-gray-300 rounded-lg text-center">
                No active tokens. Create one to enroll a machine.
              </p>
            )}
            {shown.length > 0 && (
              <div className="lp-fit-table rounded-lg border border-gray-200 overflow-hidden">
                <table className="w-full text-sm border-collapse [&_td]:text-left">
                  <caption className="sr-only">Enrollment tokens</caption>
                  <thead className="bg-gray-50 border-b border-gray-200">
                    <tr>
                      {['Note', 'Created', 'Expires', 'Used', 'Status'].map((h) => (
                        <th key={h} scope="col" className="px-3 py-2 text-left text-[11px] font-semibold text-gray-500 uppercase tracking-wider">{h}</th>
                      ))}
                      <th scope="col" className="px-3 py-2"><span className="sr-only">Revoke</span></th>
                    </tr>
                  </thead>
                  <tbody>
                    {shown.map((t) => {
                      const st = tokenState(t, now);
                      return (
                        <tr key={t.id} className="border-b border-gray-100 last:border-0">
                          <td data-label="Note" className="px-3 py-2">{t.note || <span className="text-gray-400 italic">No note</span>}</td>
                          <td data-label="Created" className="px-3 py-2 text-xs text-gray-600">
                            <span><span title={formatDateTime(t.created_at)}>{formatRelative(t.created_at)}</span>{t.created_by ? ` by ${t.created_by}` : ''}</span>
                          </td>
                          <td data-label="Expires" className="px-3 py-2 text-xs text-gray-600">
                            {t.expires_at ? <span title={formatDateTime(t.expires_at)}>{formatRelative(t.expires_at)}</span> : 'Never'}
                          </td>
                          <td data-label="Used" className="px-3 py-2 text-xs tabular-nums">{t.uses} / {t.max_uses}</td>
                          <td data-label="Status" className="px-3 py-2">
                            <span className={`px-2 py-0.5 rounded-full text-[11px] font-semibold ${st.cls}`}>{st.label}</span>
                          </td>
                          <td className="px-3 py-2 text-right">
                            {st.active && (
                              <button type="button" onClick={() => setRevoke(t)} disabled={busy.has(`revoke-${t.id}`)}
                                className="inline-flex items-center gap-1 px-2 py-1 rounded-md text-xs font-semibold text-red-700 hover:bg-red-50 disabled:opacity-50">
                                {busy.has(`revoke-${t.id}`) ? <Spinner /> : <FiSlash aria-hidden="true" />} Revoke
                              </button>
                            )}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </Panel>
        {/* ── Install ── */}
        <Panel id={`${uid}-install`} title="Install commands" icon={<Terminal size={16} aria-hidden="true" />}>
          {install.isLoading && <p className="flex items-center gap-2 text-sm text-gray-500"><Spinner /> Loading…</p>}
          {install.error && <p className="text-sm text-red-700">Couldn't load the install commands: {agentErrorText(install.error)}</p>}
          {install.data && (
            <div className="space-y-4">
              <p className="text-sm text-gray-600">
                Create a token, then run the command on the machine: Windows in an <strong>administrator</strong> PowerShell,
                Linux as <strong>root</strong>. The agent connects to <code className="text-xs">{install.data.server_url_hint}</code>; that address must be reachable from the machine.
              </p>
              <ExeBlock uid={uid} info={install.data} token={freshToken} />
              <CommandBlock id={`${uid}-win`} label="Windows with Python (PowerShell, as administrator)"
                command={fillToken(install.data.windows_command, freshToken, install.data.token_placeholder)} />
              <CommandBlock id={`${uid}-lin`} label="Linux (as root)"
                command={fillToken(install.data.linux_command, freshToken, install.data.token_placeholder)} />
              {install.data.macos_command && (
                <CommandBlock id={`${uid}-mac`} label="macOS (Terminal; asks for your password; needs Python 3.11+ from python.org or Homebrew)"
                  command={fillToken(install.data.macos_command, freshToken, install.data.token_placeholder)} />
              )}
              {!freshToken && (
                <p className="text-xs text-gray-500">
                  Replace <code>{install.data.token_placeholder ?? '<TOKEN>'}</code> with a token, or create one and the commands fill it in.
                </p>
              )}
            </div>
          )}
        </Panel>

      </div>}

      {/* ── Agents ── */}
      <Panel id={`${uid}-agents`} title="Enrolled agents" icon={<Power size={16} aria-hidden="true" />}
        aside={agents.data && <span className="text-xs text-gray-500">{agents.data.filter((a) => a.online).length} of {agents.data.length} online</span>}>
        {agents.isLoading && <p className="flex items-center gap-2 text-sm text-gray-500"><Spinner /> Loading agents…</p>}
        {agents.error && <p className="text-sm text-red-700">Couldn't load agents: {agentErrorText(agents.error)}</p>}
        {agents.data && agents.data.length === 0 && (
          <p className="p-4 text-sm text-gray-500 border border-dashed border-gray-300 rounded-lg text-center">No agents enrolled yet.</p>
        )}
        {agents.data && agents.data.length > 0 && (
          <div className="lp-fit-table rounded-lg border border-gray-200 overflow-hidden">
            <table className="w-full text-sm border-collapse [&_td]:text-left">
              <caption className="sr-only">Enrolled agents</caption>
              <thead className="bg-gray-50 border-b border-gray-200">
                <tr>
                  {['Name', 'Status', 'OS', 'Version', 'Last seen'].map((h) => (
                    <th key={h} scope="col" className="px-3 py-2 text-left text-[11px] font-semibold text-gray-500 uppercase tracking-wider">{h}</th>
                  ))}
                  {isAdmin && <th scope="col" className="px-3 py-2 text-right text-[11px] font-semibold text-gray-500 uppercase tracking-wider">Manage</th>}
                </tr>
              </thead>
              <tbody>
                {agents.data.map((a) => {
                  const name = agentLabel(a);
                  return (
                    <tr key={a.id} className="border-b border-gray-100 last:border-0">
                      <td data-label="Name" className="px-3 py-2">
                        <span className="font-medium text-gray-900">{name}</span>
                        {a.hostname && a.hostname !== name && <span className="block text-xs text-gray-500">{a.hostname}</span>}
                      </td>
                      <td data-label="Status" className="px-3 py-2"><AgentStatus agent={a} /></td>
                      <td data-label="OS" className="px-3 py-2 text-gray-600">{osLabel(a)}</td>
                      <td data-label="Version" className="px-3 py-2 font-mono text-xs">{a.agent_version || '—'}</td>
                      <td data-label="Last seen" className="px-3 py-2 text-xs text-gray-600">
                        {a.online ? 'Now' : <span title={formatDateTime(a.last_seen)}>{formatRelative(a.last_seen)}</span>}
                      </td>
                      {isAdmin && <td className="px-3 py-2">
                        <div className="flex flex-wrap justify-end gap-1">
                          <button type="button" onClick={() => admin.openRename(a)} disabled={admin.busy.has(`rename-${a.id}`)}
                            className="inline-flex items-center gap-1 px-2 py-1 rounded-md text-xs font-semibold text-gray-700 hover:bg-gray-100 disabled:opacity-50">
                            {admin.busy.has(`rename-${a.id}`) ? <Spinner /> : <Pencil size={13} aria-hidden="true" />} Rename
                            <span className="sr-only"> {name}</span>
                          </button>
                          <button type="button" onClick={() => admin.toggleEnabled(a)} disabled={admin.busy.has(`enable-${a.id}`)}
                            className="inline-flex items-center gap-1 px-2 py-1 rounded-md text-xs font-semibold text-gray-700 hover:bg-gray-100 disabled:opacity-50">
                            {admin.busy.has(`enable-${a.id}`) ? <Spinner /> : <Power size={13} aria-hidden="true" />} {a.enabled ? 'Disable' : 'Enable'}
                            <span className="sr-only"> {name}</span>
                          </button>
                          <button type="button" onClick={() => admin.openRemove(a)} disabled={admin.busy.has(`remove-${a.id}`)}
                            className="inline-flex items-center gap-1 px-2 py-1 rounded-md text-xs font-semibold text-red-700 hover:bg-red-50 disabled:opacity-50">
                            {admin.busy.has(`remove-${a.id}`) ? <Spinner /> : <Trash2 size={13} aria-hidden="true" />} Remove
                            <span className="sr-only"> {name}</span>
                          </button>
                        </div>
                      </td>}
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </Panel>

      {revoke && (
        <ConfirmActionDialog
          title="Revoke this token?"
          message={`${revoke.note ? `“${revoke.note}”: ` : ''}machines can no longer enroll with it. Agents already enrolled with it keep working.`}
          confirmLabel="Revoke"
          icon={FiSlash}
          tone="danger"
          onConfirm={() => { const t = revoke; setRevoke(null); void doRevoke(t); }}
          onCancel={() => setRevoke(null)}
        />
      )}
      {admin.dialogs}
    </div>
  );
};

export default AgentsPage;
