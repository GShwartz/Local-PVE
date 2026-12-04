// IsoFolderScan.tsx — pick a folder on this computer, list the .iso files in it, and choose one.
// Nothing is uploaded here: a chosen file is uploaded at deploy time (or, if the node already has an
// ISO with the same name, that one is used instead).
import React, { useRef, useState } from 'react';
import { FolderSearch, AlertTriangle, CheckCircle2, Loader2 } from 'lucide-react';
import { NodeIso } from '../../../types';

interface FoundIso {
  file: File;
  /** Path relative to the scanned folder, e.g. "linux/debian-12.iso". */
  path: string;
}

interface IsoFolderScanProps {
  /** ISOs already on the node, to flag files that need no upload. */
  nodeIsos?: NodeIso[];
  selectedFile: File | null;
  onPickFile: (file: File) => void;
  onPickNodeIso: (volid: string) => void;
  addAlert: (message: string, type: string) => void;
}

/** Same rule as the backend upload route: no spaces, commas, semicolons, '=' or path characters. */
const VALID_NAME = /^[^,;=\s/\\:]+\.iso$/i;
const MAX_DEPTH = 4;
const isIso = (name: string) => name.toLowerCase().endsWith('.iso');

/** Walk a directory handle (File System Access API) and collect .iso files, a few levels deep. */
const collectFromHandle = async (dir: any, prefix = '', depth = 0, out: FoundIso[] = []): Promise<FoundIso[]> => {
  for await (const entry of dir.values()) {
    if (entry.kind === 'file' && isIso(entry.name)) {
      out.push({ file: await entry.getFile(), path: prefix + entry.name });
    } else if (entry.kind === 'directory' && depth < MAX_DEPTH) {
      await collectFromHandle(entry, `${prefix}${entry.name}/`, depth + 1, out);
    }
  }
  return out;
};

const formatSize = (bytes: number) =>
  bytes >= 1024 ** 3 ? `${(bytes / 1024 ** 3).toFixed(1)} GB` : `${Math.max(1, Math.round(bytes / 1024 ** 2))} MB`;

const IsoFolderScan = ({ nodeIsos, selectedFile, onPickFile, onPickNodeIso, addAlert }: IsoFolderScanProps) => {
  const [found, setFound] = useState<FoundIso[] | null>(null);
  const [folderName, setFolderName] = useState('');
  const [scanning, setScanning] = useState(false);
  const dirInputRef = useRef<HTMLInputElement>(null);

  const showResults = (name: string, items: FoundIso[]) => {
    setFolderName(name);
    setFound(items.sort((a, b) => a.path.localeCompare(b.path)));
  };

  const scan = async () => {
    // Chromium: the File System Access picker lists the folder without the "upload N files?" prompt.
    const picker = (window as any).showDirectoryPicker;
    if (typeof picker !== 'function') {
      dirInputRef.current?.click(); // Firefox / Safari fallback
      return;
    }
    try {
      const dir = await picker.call(window, { id: 'lpve-iso-folder', mode: 'read' });
      setScanning(true);
      showResults(dir.name, await collectFromHandle(dir));
    } catch (err: any) {
      if (err?.name !== 'AbortError') addAlert(`Could not scan the folder: ${err?.message ?? err}`, 'error');
    } finally {
      setScanning(false);
    }
  };

  const handleDirInput = (e: React.ChangeEvent<HTMLInputElement>) => {
    const files = Array.from(e.target.files ?? []);
    e.target.value = ''; // allow scanning the same folder again
    if (!files.length) return;
    const root = files[0].webkitRelativePath.split('/')[0] ?? '';
    const items = files
      .filter(f => isIso(f.name))
      .map(f => ({ file: f, path: f.webkitRelativePath.split('/').slice(1).join('/') || f.name }));
    showResults(root, items);
  };

  const onNode = (name: string) => nodeIsos?.find(i => i.name === name);

  return (
    <div className="space-y-2">
      <button
        type="button"
        onClick={scan}
        disabled={scanning}
        className="w-full flex items-center justify-center gap-2 border border-gray-200 rounded-xl px-4 py-2 text-xs font-bold text-gray-700 bg-white hover:bg-gray-50 hover:border-gray-300 transition-all shadow-sm disabled:opacity-60"
      >
        {scanning ? <Loader2 size={14} className="animate-spin" /> : <FolderSearch size={14} className="text-blue-600" />}
        {scanning ? 'Scanning…' : found ? 'Scan another folder' : 'Scan a folder for ISO files'}
      </button>

      {/* Fallback picker for browsers without showDirectoryPicker. */}
      <input
        ref={dirInputRef}
        type="file"
        className="hidden"
        onChange={handleDirInput}
        {...({ webkitdirectory: '', directory: '' } as any)}
      />

      {found && (
        <div className="border border-gray-200 rounded-xl overflow-hidden">
          <p className="px-3 py-2 text-[10px] font-bold text-gray-500 uppercase tracking-wider bg-gray-50 border-b border-gray-100">
            {found.length ? `${found.length} ISO file${found.length > 1 ? 's' : ''} in "${folderName}"` : `No .iso files in "${folderName}"`}
          </p>
          {found.length > 0 && (
            <ul className="max-h-44 overflow-y-auto divide-y divide-gray-50" role="listbox" aria-label="ISO files found">
              {found.map(({ file, path }) => {
                const existing = onNode(file.name);
                const validName = VALID_NAME.test(file.name);
                const selected = selectedFile === file;
                return (
                  <li key={path} role="option" aria-selected={selected}>
                    <button
                      type="button"
                      disabled={!validName && !existing}
                      title={!validName && !existing ? 'Rename the file first: no spaces, commas, semicolons or "=" are allowed.' : undefined}
                      onClick={() => (existing ? onPickNodeIso(existing.volid) : onPickFile(file))}
                      className={`w-full flex items-center gap-2 px-3 py-2 text-left transition-colors disabled:opacity-50 disabled:cursor-not-allowed ${selected ? 'bg-blue-50' : 'hover:bg-gray-50'}`}
                    >
                      <div className="flex-1 min-w-0">
                        <p className={`text-xs font-bold truncate ${selected ? 'text-blue-900' : 'text-gray-800'}`}>{file.name}</p>
                        {path !== file.name && <p className="text-[10px] text-gray-400 truncate">{path}</p>}
                      </div>
                      <span className="text-[10px] text-gray-400 font-medium whitespace-nowrap">{formatSize(file.size)}</span>
                      {existing ? (
                        <span className="flex items-center gap-1 text-[10px] font-bold text-emerald-700 bg-emerald-50 border border-emerald-200 rounded-md px-1.5 py-0.5 whitespace-nowrap">
                          <CheckCircle2 size={10} /> On node
                        </span>
                      ) : !validName ? (
                        <span className="flex items-center gap-1 text-[10px] font-bold text-amber-700 bg-amber-50 border border-amber-200 rounded-md px-1.5 py-0.5 whitespace-nowrap">
                          <AlertTriangle size={10} /> Rename
                        </span>
                      ) : null}
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
        </div>
      )}
    </div>
  );
};

export default IsoFolderScan;
