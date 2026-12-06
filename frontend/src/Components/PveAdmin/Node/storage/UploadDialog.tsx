import { useEffect, useId, useRef, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { Square } from 'lucide-react';
import { errorText, waitForTask, type AddAlert } from '../../pveAdminApi';
import { Btn, Field, FormDialog, Note, fmtBytes, inputCls } from '../../ui';
import {
  CHECKSUM_LEN, CONTENT_NOUN, EXTENSIONS, api, base, checksumProblem, key, nameProblem, normalizeName, type UploadContent,
} from './storageApi';

/*
 * Upload a file from this computer (ISO image, container template or import file). Three steps, each shown:
 * 1. the browser sends it to the backend (a determinate <progress>; "Stop upload" aborts this step);
 * 2. the backend streams it on to Proxmox (indeterminate: the file is already off this computer);
 * 3. Proxmox moves it into place (its task; waited for with waitForTask).
 * The dialog can't be closed while it runs, so a stray Esc never throws a multi-GB upload away.
 */
type Phase = { step: 'idle' } | { step: 'send'; loaded: number; total: number } | { step: 'proxmox' } | { step: 'task' };

const ACCEPT: Record<UploadContent, string> = {
  iso: '.iso,.img',
  vztmpl: '.gz,.xz,.zst,.bz2',
  import: '.ova,.qcow2,.raw,.vmdk',
};

const UploadDialog = ({ node, storage, content, addAlert, onClose }: {
  node: string; storage: string; content: UploadContent; addAlert: AddAlert; onClose: () => void;
}) => {
  const qc = useQueryClient();
  const [file, setFile] = useState<File | null>(null);
  const [alg, setAlg] = useState('');
  const [sum, setSum] = useState('');
  const [phase, setPhase] = useState<Phase>({ step: 'idle' });
  const [error, setError] = useState('');
  const abort = useRef<AbortController | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const progId = useId();
  const running = phase.step !== 'idle';
  const name = file ? normalizeName(file.name) : '';
  const nameErr = file ? nameProblem(content, file.name) : '';
  const sumErr = checksumProblem(alg, sum);

  // The browser's own validity message on the file input, so :user-invalid marks it and Submit stops there.
  useEffect(() => { fileRef.current?.setCustomValidity(nameErr); }, [nameErr]);

  const submit = async () => {
    if (!file || nameErr || sumErr) return;
    setError('');
    const form = new FormData();
    form.append('content', content);
    if (alg) { form.append('checksum_algorithm', alg); form.append('checksum', sum.trim()); }
    form.append('file', file, file.name);
    const ctl = new AbortController();
    abort.current = ctl;
    setPhase({ step: 'send', loaded: 0, total: file.size });
    try {
      const { data } = await api.post<{ upid?: string | null; filename: string }>(`${base(node, storage)}/upload`, form, {
        signal: ctl.signal,
        onUploadProgress: (e) => {
          const total = e.total ?? file.size;
          if (e.loaded >= total) setPhase({ step: 'proxmox' });
          else setPhase({ step: 'send', loaded: e.loaded, total });
        },
      });
      abort.current = null;
      if (data?.upid) {
        setPhase({ step: 'task' });
        await waitForTask(node, data.upid);
      }
      await qc.invalidateQueries({ queryKey: ['pve-admin', ...key(node, storage)] });
      await qc.invalidateQueries({ queryKey: ['pve-admin', 'overview'] });
      addAlert(`${data?.filename ?? name} uploaded to ${storage}`, 'success');
      onClose();
    } catch (err) {
      abort.current = null;
      const stopped = (err as { name?: string })?.name === 'CanceledError' || ctl.signal.aborted;
      setError(stopped ? 'Upload stopped.' : errorText(err));
      if (!stopped) addAlert(`Upload of ${name} failed: ${errorText(err)}`, 'error');
      setPhase({ step: 'idle' });
    }
  };

  const pct = phase.step === 'send' && phase.total ? Math.round((phase.loaded / phase.total) * 100) : null;
  const statusText = phase.step === 'send' ? `Sending to the server: ${pct ?? 0}% (${fmtBytes(phase.loaded)} of ${fmtBytes(phase.total)})`
    : phase.step === 'proxmox' ? 'Sending it on to Proxmox…'
      : phase.step === 'task' ? 'Proxmox is moving the file into place…' : '';

  return (
    <FormDialog
      title={`Upload ${CONTENT_NOUN[content]} to ${storage}`}
      submitLabel="Upload"
      busy={running}
      onClose={() => { if (!running) onClose(); }}
      onSubmit={submit}
    >
      <Field label="File" hint={`Ends in ${EXTENSIONS[content].join(', ')}.`} wide>
        <input ref={fileRef} type="file" required className={inputCls} accept={ACCEPT[content]} disabled={running}
               onChange={(e) => { setFile(e.target.files?.[0] ?? null); setError(''); }} />
      </Field>
      {file && !nameErr && (
        <p className="text-xs text-gray-600">
          {fmtBytes(file.size)}{name !== file.name ? <> · saved as <code>{name}</code></> : null}
        </p>
      )}
      {file && nameErr && <p className="text-xs text-red-700" role="alert">{nameErr}</p>}
      <div className="lp-pa-form">
        <Field label="Checksum algorithm" hint="Optional: Proxmox checks the file after the upload.">
          <select className={inputCls} value={alg} disabled={running} onChange={(e) => setAlg(e.target.value)}>
            <option value="">None</option>
            {Object.keys(CHECKSUM_LEN).map((a) => <option key={a} value={a}>{a.toUpperCase()}</option>)}
          </select>
        </Field>
        <Field label="Checksum" hint={alg ? `${CHECKSUM_LEN[alg]} hex characters` : undefined}>
          <input className={`${inputCls} font-mono`} value={sum} disabled={running || !alg} spellCheck={false} autoComplete="off"
                 required={!!alg} pattern={alg ? `[0-9a-fA-F]{${CHECKSUM_LEN[alg]}}` : undefined}
                 onChange={(e) => setSum(e.target.value)} />
        </Field>
      </div>
      {running && (
        <div className="lp-pst-progress">
          <label htmlFor={progId} className="text-xs font-semibold text-gray-700">Progress</label>
          {pct != null ? <progress id={progId} max={100} value={pct} /> : <progress id={progId} />}
          <p role="status" className="text-xs text-gray-600">{statusText}</p>
          {phase.step === 'send' ? (
            <Btn size="sm" tone="danger" icon={Square} onClick={() => abort.current?.abort()}>Stop upload</Btn>
          ) : (
            <p className="text-xs text-gray-500">The file has left this computer; it can’t be stopped now.</p>
          )}
        </div>
      )}
      {error && <Note tone={error === 'Upload stopped.' ? 'warn' : 'error'}>{error}</Note>}
    </FormDialog>
  );
};

export default UploadDialog;
