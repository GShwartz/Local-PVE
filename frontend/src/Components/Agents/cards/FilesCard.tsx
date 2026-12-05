import { useEffect, useRef, useState } from 'react';
import { ArrowUp, Download, File as FileIcon, Folder, FolderOpen, RefreshCw, Upload } from 'lucide-react';
import {
  downloadAgentFile, runActionResult, uploadAgentFile, type FsEntry, type TransferMeta,
} from '../agentsApi';
import { useAgentRunner } from '../useAgentJob';
import { useAgentDefaults } from '../agentSettingsApi';
import {
  CardButton, CardHead, ErrorNote, HelpList, HelpP, OfflineNote, Spinner, type AgentCardProps,
} from './common';

interface FsListResult { path: string; entries: FsEntry[]; truncated?: boolean }

const sep = (os: string) => (os === 'windows' ? '\\' : '/');

const join = (dir: string, name: string, os: string) => {
  const s = sep(os);
  return dir.endsWith(s) ? dir + name : dir + s + name;
};

const parent = (dir: string, os: string): string | null => {
  const s = sep(os);
  const trimmed = dir.replace(new RegExp(`\\${s}+$`), '');
  const i = trimmed.lastIndexOf(s);
  if (i < 0) return null;
  if (os === 'windows' && i <= 2) return trimmed.slice(0, 3); // keep "C:\"
  return trimmed.slice(0, i) || s;
};

const fmtSize = (n: number) => {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  if (n < 1024 * 1024 * 1024) return `${(n / (1024 * 1024)).toFixed(1)} MB`;
  return `${(n / (1024 * 1024 * 1024)).toFixed(1)} GB`;
};

/*
 * Files: browse a directory on the agent (fs.list), download a file (fs.read -> the browser), and upload a file
 * into the current directory (uploadAgentFile -> fs.write). Transfers go through the backend. Admin only.
 */
const FilesCard = ({ agent, isAdmin, addAlert }: AgentCardProps) => {
  // Start folder: Settings → Agents (per-agent override, else global); the first listing waits for it.
  const { defaults, ready } = useAgentDefaults(agent.id, isAdmin);
  // A Mac gets the Linux setting (Settings → Agents has no macOS field); /home is an empty autofs mount there, so a
  // Mac starts in /Users unless the setting was changed.
  const setting = defaults?.files[agent.os === 'windows' ? 'windows_start_path' : 'linux_start_path'];
  const home = agent.os === 'macos'
    ? (setting && setting !== '/home' ? setting : '/Users')
    : setting ?? (agent.os === 'windows' ? 'C:\\Users' : '/home');
  const [path, setPath] = useState(home);
  const [input, setInput] = useState(home);
  const [entries, setEntries] = useState<FsEntry[] | null>(null);
  const [listErr, setListErr] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const { busy, run } = useAgentRunner(addAlert);
  const fileRef = useRef<HTMLInputElement>(null);
  const titleId = `ag-files-${agent.id}`;
  const can = isAdmin && agent.online;

  const list = async (dir: string) => {
    setLoading(true);
    setListErr(null);
    try {
      const res = await runActionResult<FsListResult>(agent.id, 'fs.list', { path: dir }, { waitS: 15 });
      setPath(res.path);
      setInput(res.path);
      setEntries(res.entries);
    } catch (err) {
      setListErr((err as Error)?.message || 'Could not list the directory.');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => { if (entries === null) { setPath(home); setInput(home); } }, [home]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (can && ready && entries === null) void list(home); /* initial */ }, [can, ready]); // eslint-disable-line react-hooks/exhaustive-deps

  const download = (entry: FsEntry) =>
    run(`dl:${entry.name}`, async () => {
      const meta = await runActionResult<TransferMeta>(agent.id, 'fs.read', { path: join(path, entry.name, agent.os) }, { waitS: 25 });
      await downloadAgentFile(agent.id, meta.transfer_id, entry.name);
    }, { success: `Downloaded ${entry.name}` });

  const onUpload = (file: File) =>
    run('upload', async () => {
      const up = await uploadAgentFile(agent.id, file);
      await runActionResult(agent.id, 'fs.write',
        // overwrite: left out, so Settings → Agents decides (files.upload_overwrite, on by default)
        { path: join(path, file.name, agent.os), url: up.url, sha256: up.sha256 }, { waitS: 25 });
      await list(path);
    }, { success: `Uploaded ${file.name}` });

  const up = parent(path, agent.os);

  return (
    <section aria-labelledby={titleId} className="w-full text-left">
      <CardHead id={titleId} title="Files"
        help={<>
          <HelpP>Browse folders on this machine, download files from it and upload files to it.</HelpP>
          <HelpList items={[
            <>Runs with the agent's rights ({agent.os === 'windows' ? 'SYSTEM' : 'root'}), so it can read and write almost any file, system files included.</>,
            <>Listing is <code>fs.list</code>. Download (<code>fs.read</code>) and upload (<code>fs.write</code>) pass through the Local-PVE server, up to 200 MB a file, and are checked by SHA-256.</>,
            'Upload puts the file in the folder shown. A file with the same name is replaced unless Settings → Agents says otherwise.',
          ]} />
          <HelpP>Start folder: Settings → Agents.</HelpP>
        </>}>
        <input ref={fileRef} type="file" className="sr-only"
          onChange={(e) => { const f = e.target.files?.[0]; if (f) void onUpload(f); e.target.value = ''; }} />
        <CardButton tone="gray" onClick={() => fileRef.current?.click()} disabled={!can || busy.has('upload')} busy={busy.has('upload')} title="Upload a file from this computer into the folder shown (same name: replaced)">
          <Upload size={13} aria-hidden="true" /> Upload here
        </CardButton>
      </CardHead>

      {!agent.online && <div className="mb-3"><OfflineNote what="File browsing" /></div>}

      <form onSubmit={(e) => { e.preventDefault(); void list(input.trim()); }} className="flex items-center gap-2 mb-2">
        <button type="button" onClick={() => up && void list(up)} disabled={!can || !up || loading}
          title="Go up to the parent folder" aria-label="Parent directory"
          className="p-2 rounded-lg text-gray-500 hover:bg-gray-200 disabled:opacity-40">
          <ArrowUp size={15} aria-hidden="true" />
        </button>
        <input value={input} onChange={(e) => setInput(e.target.value)} disabled={!can} spellCheck={false} autoCapitalize="off"
          aria-label="Folder path" title="A folder on the machine; Enter lists it"
          className="flex-1 min-w-0 px-3 py-1.5 font-mono text-sm border border-gray-300 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-500/30 focus:border-blue-500" />
        <button type="submit" disabled={!can || loading} title="List this folder again" aria-label="List"
          className="p-2 rounded-lg text-gray-500 hover:bg-gray-200 disabled:opacity-40">
          <RefreshCw size={15} className={loading ? 'animate-spin' : ''} aria-hidden="true" />
        </button>
      </form>

      {listErr && <ErrorNote>{listErr}</ErrorNote>}

      {entries && !listErr && (
        <div className="border border-gray-200 rounded-lg overflow-hidden">
          <ul className="max-h-72 overflow-y-auto divide-y divide-gray-100 text-sm" aria-label={`Contents of ${path}`}>
            {entries.length === 0 && <li className="px-3 py-2 text-gray-500">Empty directory.</li>}
            {entries.map((e) => (
              <li key={e.name} className="flex items-center gap-2 px-3 py-1.5 hover:bg-gray-50">
                {e.is_dir
                  ? <button type="button" onClick={() => void list(join(path, e.name, agent.os))}
                      className="flex items-center gap-2 min-w-0 flex-1 text-left text-blue-700 hover:underline">
                      <Folder size={15} className="shrink-0" aria-hidden="true" />
                      <span className="truncate">{e.name}</span>
                    </button>
                  : <span className="flex items-center gap-2 min-w-0 flex-1">
                      <FileIcon size={15} className="shrink-0 text-gray-400" aria-hidden="true" />
                      <span className="truncate">{e.name}</span>
                      <span className="text-xs text-gray-400 shrink-0">{fmtSize(e.size)}</span>
                    </span>}
                {!e.is_dir && (
                  <button type="button" onClick={() => void download(e)} disabled={!can || busy.has(`dl:${e.name}`)}
                    title={`Download ${e.name} to this computer`} aria-label={`Download ${e.name}`}
                    className="p-1.5 rounded-md text-gray-500 hover:bg-gray-200 disabled:opacity-40 shrink-0">
                    {busy.has(`dl:${e.name}`) ? <Spinner /> : <Download size={14} aria-hidden="true" />}
                  </button>
                )}
              </li>
            ))}
          </ul>
          <div className="flex items-center gap-1.5 px-3 py-1.5 bg-gray-50 border-t border-gray-100 text-xs text-gray-500">
            <FolderOpen size={13} aria-hidden="true" />
            {entries.length} item{entries.length === 1 ? '' : 's'}{entries.filter((e) => e.is_dir).length > 0 && `, ${entries.filter((e) => e.is_dir).length} folder(s)`}
            {' '}· <span className="font-mono truncate" title={path}>{path}</span>
          </div>
        </div>
      )}
    </section>
  );
};

export default FilesCard;
