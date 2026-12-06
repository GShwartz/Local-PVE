import { useState } from 'react';
import { Search } from 'lucide-react';
import { errorText, usePveAction, type AddAlert } from '../../pveAdminApi';
import { Btn, Check, Field, FormDialog, Note, fmtBytes, inputCls } from '../../ui';
import {
  CHECKSUM_LEN, CONTENT_NOUN, EXTENSIONS, api, base, checksumProblem, fileNameFromUrl, key, nameProblem, normalizeName, urlProblem,
  type UploadContent,
} from './storageApi';

/*
 * The node downloads a file from a URL straight into the storage (no detour through this computer).
 * "Query URL" asks the node for the file's name and size first. Proxmox runs it as a task; the dialog stays
 * busy until the task ends.
 */
const DownloadUrlDialog = ({ node, storage, content, addAlert, onClose }: {
  node: string; storage: string; content: UploadContent; addAlert: AddAlert; onClose: () => void;
}) => {
  const { run, busy } = usePveAction(addAlert);
  const [url, setUrl] = useState('');
  const [filename, setFilename] = useState('');
  const [alg, setAlg] = useState('');
  const [sum, setSum] = useState('');
  const [verify, setVerify] = useState(true);
  const [compression, setCompression] = useState('');
  const [meta, setMeta] = useState<{ size?: number | null; mimetype?: string | null } | null>(null);
  const [queryErr, setQueryErr] = useState('');
  const [querying, setQuerying] = useState(false);
  const urlErr = url ? urlProblem(url) : '';
  const nameErr = filename ? nameProblem(content, filename) : '';
  const sumErr = checksumProblem(alg, sum);

  const query = async () => {
    if (urlProblem(url)) return;
    setQuerying(true);
    setQueryErr('');
    try {
      const { data } = await api.post<{ filename: string; size?: number | null; mimetype?: string | null }>(
        `${base(node, storage)}/query-url`, { url: url.trim(), verify_certificates: verify });
      if (data.filename) setFilename(data.filename);
      setMeta({ size: data.size, mimetype: data.mimetype });
    } catch (err) {
      setQueryErr(errorText(err));
    } finally {
      setQuerying(false);
    }
  };

  return (
    <FormDialog
      title={`Download ${CONTENT_NOUN[content]} from a URL`}
      submitLabel="Download"
      busy={busy('dl')}
      wide
      onClose={() => { if (!busy('dl')) onClose(); }}
      onSubmit={async () => {
        if (urlProblem(url) || nameProblem(content, filename) || sumErr) return;
        const ok = await run('dl', () => api.post(`${base(node, storage)}/download-url`, {
          url: url.trim(), filename: normalizeName(filename), content, verify_certificates: verify,
          checksum_algorithm: alg || undefined, checksum: alg ? sum.trim() : undefined, compression: compression || undefined,
        }), { node, success: `${normalizeName(filename)} downloaded to ${storage}`, failure: 'Download failed',
              invalidate: [key(node, storage), ['overview']] });
        if (ok) onClose();
      }}
    >
      <div className="lp-pst-urlrow">
        <Field label="URL" hint="http:// or https:// only." wide>
          <input className={inputCls} type="url" required value={url} placeholder="https://…" spellCheck={false}
                 onChange={(e) => { setUrl(e.target.value); setMeta(null); if (!filename) setFilename(fileNameFromUrl(e.target.value)); }}
                 onBlur={() => { if (!filename) setFilename(fileNameFromUrl(url)); }} />
        </Field>
        <Btn icon={Search} busy={querying} disabled={!url || !!urlErr} onClick={() => void query()} title="Ask the node for the file's name and size">
          Query URL
        </Btn>
      </div>
      {urlErr && <p className="text-xs text-red-700" role="alert">{urlErr}</p>}
      {queryErr && <Note tone="warn">Couldn’t query the URL: {queryErr}</Note>}
      {meta && <p className="text-xs text-gray-600" role="status">Size {fmtBytes(meta.size)}{meta.mimetype ? ` · ${meta.mimetype}` : ''}</p>}
      <div className="lp-pa-form">
        <Field label="File name" hint={`Ends in ${EXTENSIONS[content].join(', ')}.`}>
          <input className={inputCls} required value={filename} spellCheck={false} onChange={(e) => setFilename(e.target.value)} />
        </Field>
        {content === 'iso' && (
          <Field label="Decompress" hint="When the URL serves a compressed image.">
            <select className={inputCls} value={compression} onChange={(e) => setCompression(e.target.value)}>
              <option value="">No</option>
              {['gz', 'lzo', 'zst', 'bz2'].map((c) => <option key={c} value={c}>{c}</option>)}
            </select>
          </Field>
        )}
        <Field label="Checksum algorithm" hint="Optional.">
          <select className={inputCls} value={alg} onChange={(e) => setAlg(e.target.value)}>
            <option value="">None</option>
            {Object.keys(CHECKSUM_LEN).map((a) => <option key={a} value={a}>{a.toUpperCase()}</option>)}
          </select>
        </Field>
        <Field label="Checksum" hint={alg ? `${CHECKSUM_LEN[alg]} hex characters` : undefined}>
          <input className={`${inputCls} font-mono`} value={sum} disabled={!alg} required={!!alg} spellCheck={false}
                 pattern={alg ? `[0-9a-fA-F]{${CHECKSUM_LEN[alg]}}` : undefined} onChange={(e) => setSum(e.target.value)} />
        </Field>
      </div>
      {filename && nameErr && <p className="text-xs text-red-700" role="alert">{nameErr}</p>}
      {filename && !nameErr && normalizeName(filename) !== filename && (
        <p className="text-xs text-gray-600">Saved as <code>{normalizeName(filename)}</code></p>
      )}
      <Check label="Verify the server's TLS certificate" checked={verify} onChange={setVerify}
             hint="Turn off only for a server you trust with a self-signed certificate." />
    </FormDialog>
  );
};

export default DownloadUrlDialog;
