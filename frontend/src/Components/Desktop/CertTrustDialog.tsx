import { useEffect, useId, useRef, useState } from 'react';
import { ShieldAlert } from 'lucide-react';
import { desktopError, formatFingerprint, trustPin } from './desktopApi';

/*
 * The machine presented a different certificate than the pinned one (`cert_mismatch`, design §7 D5).
 * A native modal <dialog>: top layer, inert page, Esc, focus containment. Cancel has autofocus, so
 * Enter doesn't trust by accident. "Trust new certificate" posts the presented fingerprint (the
 * gateway only accepts one it saw in the last 10 minutes) and, on success, calls onTrusted.
 * Mount only while open.
 */

interface CertTrustDialogProps {
  name: string;
  targetKey: string;
  pinned: string | null;
  presented: string | null;
  onTrusted: () => void;
  onCancel: () => void;
}

const Fingerprint = ({ label, value }: { label: string; value: string | null }) => (
  <div className="lp-desktop-fprow">
    <dt>{label}</dt>
    <dd><code className="lp-desktop-fp-full">{value ? formatFingerprint(value) : 'unknown'}</code></dd>
  </div>
);

const CertTrustDialog = ({ name, targetKey, pinned, presented, onTrusted, onCancel }: CertTrustDialogProps) => {
  const ref = useRef<HTMLDialogElement>(null);
  const id = useId();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const handlers = useRef({ onCancel });
  handlers.current = { onCancel };

  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    const onClose = () => handlers.current.onCancel();
    // Esc while trusting: keep the dialog open until the request settles.
    const onCancelEvent = (e: Event) => { if (dialog.dataset.busy === 'true') e.preventDefault(); };
    dialog.addEventListener('close', onClose);
    dialog.addEventListener('cancel', onCancelEvent);
    if (!dialog.open) dialog.showModal();
    return () => {
      dialog.removeEventListener('close', onClose);
      dialog.removeEventListener('cancel', onCancelEvent);
    };
  }, []);

  const trust = async () => {
    if (!presented || busy) return;
    setBusy(true);
    setError(null);
    try {
      await trustPin(targetKey, presented);
      handlers.current.onCancel = () => {}; // closing after success isn't a cancel
      onTrusted();
    } catch (err) {
      setError(desktopError(err).message);
      setBusy(false);
    }
  };

  return (
    <dialog
      ref={ref}
      data-busy={busy}
      aria-labelledby={`${id}-title`}
      aria-describedby={`${id}-desc`}
      className="lp-desktop-dialog"
    >
      <div className="lp-desktop-card-head">
        <span className="lp-desktop-card-icon" data-tone="danger" aria-hidden="true"><ShieldAlert size={18} /></span>
        <h2 id={`${id}-title`}>The certificate of {name} has changed</h2>
      </div>
      <p id={`${id}-desc`} className="lp-desktop-dialog-text">
        The machine presented a different certificate than the one remembered for it, so nothing was sent.
        This happens after Windows is reinstalled or its Remote Desktop certificate is renewed, but it can also mean
        that something is pretending to be the machine. Trust the new certificate only if you expect the change.
      </p>
      <dl className="lp-desktop-fplist">
        <Fingerprint label="Remembered (SHA-256)" value={pinned} />
        <Fingerprint label="Presented now (SHA-256)" value={presented} />
      </dl>
      {error && <p role="alert" className="lp-desktop-error">{error}</p>}
      <form method="dialog" className="lp-desktop-card-actions">
        <button value="cancel" autoFocus className="lp-desktop-btn" data-tone="neutral" disabled={busy}>Cancel</button>
        <button
          type="button"
          className="lp-desktop-btn"
          data-tone="warning"
          disabled={!presented || busy}
          aria-busy={busy || undefined}
          onClick={trust}
        >
          Trust new certificate
        </button>
      </form>
    </dialog>
  );
};

export default CertTrustDialog;
