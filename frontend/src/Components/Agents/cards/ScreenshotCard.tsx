import { useEffect, useMemo, useRef, useState } from 'react';
import { Camera, Download, Maximize2, X } from 'lucide-react';
import type { ScreenshotResult } from '../agentsApi';
import { jobStateError, useAgentJob } from '../useAgentJob';
import {
  CardButton, CardHead, ErrorNote, HelpList, HelpP, OfflineNote, Spinner, type AgentCardProps,
} from './common';

const b64ToBlob = (b64: string, mime: string) => {
  const bin = atob(b64);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i += 1) bytes[i] = bin.charCodeAt(i);
  return new Blob([bytes], { type: mime });
};

/*
 * Screenshot of the signed-in user's desktop (`screenshot`). Shown in the card; "View" opens it
 * full size in a modal dialog; "Download" saves the PNG. The busy state follows the job.
 */
const ScreenshotCard = ({ agent, canAct }: AgentCardProps) => {
  // macOS (agent 2.7.0) adds `warning` when Screen Recording permission looks missing (the image may be wallpaper only).
  const job = useAgentJob<ScreenshotResult & { warning?: string }>(agent.id);
  const { state, running } = job;
  const [shot, setShot] = useState<{ url: string; width: number; height: number; at: Date; mime: string; warning?: string } | null>(null);
  const [viewing, setViewing] = useState(false);
  const dialogRef = useRef<HTMLDialogElement>(null);
  const titleId = `ag-shot-${agent.id}`;
  const can = canAct && agent.online;

  // A new result → a new object URL; the previous one is released once replaced (the old picture
  // stays on screen while the next one is captured), and the last one on unmount.
  const urlRef = useRef<string | null>(null);
  useEffect(() => {
    const r = state.phase === 'ok' ? state.result : undefined;
    if (!r?.data_b64) return;
    const url = URL.createObjectURL(b64ToBlob(r.data_b64, r.mime || 'image/png'));
    if (urlRef.current) URL.revokeObjectURL(urlRef.current);
    urlRef.current = url;
    setShot({ url, width: r.width, height: r.height, at: new Date(), mime: r.mime || 'image/png', warning: r.warning });
  }, [state.phase, state.result]);
  useEffect(() => () => { if (urlRef.current) URL.revokeObjectURL(urlRef.current); }, []);

  useEffect(() => {
    const d = dialogRef.current;
    if (viewing && d && !d.open) d.showModal();
  }, [viewing]);

  const fileName = useMemo(() => {
    if (!shot) return '';
    const t = shot.at;
    const p = (n: number) => String(n).padStart(2, '0');
    return `${(agent.name || agent.hostname).replace(/[^\w.-]+/g, '_')}-${t.getFullYear()}${p(t.getMonth() + 1)}${p(t.getDate())}-${p(t.getHours())}${p(t.getMinutes())}${p(t.getSeconds())}.png`;
  }, [shot, agent.name, agent.hostname]);

  const err = jobStateError(state);
  const alt = `Screenshot of ${agent.name || agent.hostname}`;

  return (
    <section aria-labelledby={titleId} className="w-full text-left">
      <CardHead id={titleId} title="Screenshot"
        help={<>
          <HelpP>Takes a picture of what is on the machine's screen right now (the agent's <code>screenshot</code> action). The user isn't told.</HelpP>
          <HelpList items={agent.os === 'windows' ? [
            'Captures the active user session, including a Remote Desktop session, through a helper started in that session.',
            'With nobody signed in, or at the lock, sign-in or UAC screen, it captures that screen as SYSTEM instead.',
            'The picture comes through the server to your browser only. Download saves the PNG on your computer.',
          ] : agent.os === 'macos' ? [
            'Captures the screen of the user signed in at the Mac (screencapture in their session). At the login window, with nobody signed in, it answers that nobody is signed in.',
            <>macOS needs the <strong>Screen Recording</strong> permission for the agent's Python (System Settings → Privacy &amp; Security → Screen Recording; the installer prints the path). Without it the picture may show only the wallpaper, and a warning appears here.</>,
            'The picture comes through the server to your browser only. Download saves the PNG on your computer.',
          ] : [
            'Works only when the machine has a graphical display; a headless server answers "not supported".',
            'The picture comes through the server to your browser only. Download saves the PNG on your computer.',
          ]} />
          <HelpP>Which monitor (primary or all): Settings → Agents.</HelpP>
        </>}>
        {canAct && (
          <CardButton onClick={() => void job.start('screenshot', { format: 'png' } /* monitor: Settings → Agents */, { waitS: 25, streamOutput: false })}
            disabled={!can || running} busy={running} title="Capture the machine's screen now">
            {!running && <Camera size={13} aria-hidden="true" />} {running ? 'Capturing…' : shot ? 'Take another' : 'Take screenshot'}
          </CardButton>
        )}
      </CardHead>

      {!agent.online && <OfflineNote what="Screenshots" />}
      {err && <ErrorNote>{err}</ErrorNote>}
      {shot?.warning && (
        <p className="mb-2 text-sm text-amber-800 bg-amber-50 border border-amber-200 rounded-lg px-3 py-2" role="note">{shot.warning}</p>
      )}
      <p role="status" className="sr-only">{running ? 'Capturing the screen…' : shot && state.phase === 'ok' ? 'Screenshot taken.' : ''}</p>

      {shot ? (
        <figure className="mt-1">
          <button type="button" onClick={() => setViewing(true)} className="lp-ag-shot" aria-label={`View ${alt.toLowerCase()} full size`}>
            <img src={shot.url} alt={alt} width={shot.width} height={shot.height} />
            {running && <span className="lp-ag-shot-busy"><Spinner className="h-6 w-6" /></span>}
          </button>
          <figcaption className="flex flex-wrap items-center justify-between gap-2 mt-2 text-xs text-gray-500">
            <span>{shot.width} × {shot.height} · {shot.at.toLocaleTimeString()}</span>
            <span className="flex gap-2">
              <CardButton tone="gray" onClick={() => setViewing(true)} title="Open the screenshot full size (Esc closes)"><Maximize2 size={13} aria-hidden="true" /> View</CardButton>
              <a href={shot.url} download={fileName} title={`Save ${fileName} on this computer`}
                className="inline-flex items-center gap-1.5 h-8 px-3 rounded-lg text-xs font-semibold border border-gray-300 text-gray-700 hover:bg-gray-100">
                <Download size={13} aria-hidden="true" /> Download
              </a>
            </span>
          </figcaption>
        </figure>
      ) : (
        !running && agent.online && (
          <p className="p-6 text-sm text-gray-500 border border-dashed border-gray-300 rounded-lg text-center">
            {canAct ? "Captures what's on the signed-in user's screen." : "You don't have the Screenshots permission."}
          </p>
        )
      )}
      {running && !shot && <p className="flex items-center gap-2 text-sm text-gray-500"><Spinner /> Capturing the screen…</p>}

      {viewing && shot && (
        <dialog
          ref={dialogRef}
          {...({ closedby: 'any' } as Record<string, string>)}
          aria-label={alt}
          onClose={() => setViewing(false)}
          className="lp-confirm lp-ag-shot-dialog"
        >
          <form method="dialog" className="lp-ag-shot-close">
            <button type="submit" aria-label="Close" title="Close (Esc)" autoFocus><X size={18} aria-hidden="true" /></button>
          </form>
          <img src={shot.url} alt={alt} width={shot.width} height={shot.height} />
        </dialog>
      )}
    </section>
  );
};

export default ScreenshotCard;
