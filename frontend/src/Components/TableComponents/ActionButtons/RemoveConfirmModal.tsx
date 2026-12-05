import { useState, useEffect, useRef } from 'react';
import { createPortal } from 'react-dom';
import { FiCheck, FiCopy } from 'react-icons/fi';

interface RemoveConfirmModalProps {
  vmName: string;
  onConfirm: () => void;
  onCancel: () => void;
  /** Defaults: "Remove Virtual Machine" / "Remove VM" (containers pass their own). */
  heading?: string;
  confirmLabel?: string;
}

const RemoveConfirmModal = ({ vmName, onConfirm, onCancel, heading = 'Remove Virtual Machine', confirmLabel = 'Remove VM' }: RemoveConfirmModalProps) => {
  const [inputValue, setInputValue] = useState('');
  const inputRef = useRef<HTMLInputElement>(null);
  const matches = inputValue === vmName;
  const [copyState, setCopyState] = useState<'idle' | 'copied' | 'failed'>('idle');
  const copyTimer = useRef<number>();

  useEffect(() => {
    inputRef.current?.focus();
    return () => window.clearTimeout(copyTimer.current);
  }, []);

  // Copy the VM name, then put focus back in the field so Ctrl+V pastes it straight in.
  const copyName = async () => {
    window.clearTimeout(copyTimer.current);
    try {
      await navigator.clipboard.writeText(vmName);
      setCopyState('copied');
      inputRef.current?.focus();
    } catch {
      setCopyState('failed'); // clipboard access can be denied
    }
    copyTimer.current = window.setTimeout(() => setCopyState('idle'), 2000);
  };

  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === 'Escape') onCancel();
    if (e.key === 'Enter' && matches) onConfirm();
  };

  // Portal to <body>: the table sits inside transformed ancestors, which would make this
  // fixed overlay cover only the content area instead of the viewport.
  return createPortal(
    <div
      className="fixed inset-0 z-[9999] flex items-center justify-center bg-black/40 backdrop-blur-sm"
      onClick={onCancel}
    >
      <div
        className="bg-white rounded-xl shadow-2xl border border-gray-300 w-full max-w-sm mx-4 p-6"
        onClick={e => e.stopPropagation()}
      >
        {/* Icon + title */}
        <div className="flex items-center gap-3 mb-4">
          <div className="w-9 h-9 rounded-full bg-red-100 flex items-center justify-center flex-shrink-0">
            <svg className="w-5 h-5 text-red-600" fill="none" viewBox="0 0 24 24" stroke="currentColor">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2}
                d="M19 7l-.867 12.142A2 2 0 0116.138 21H7.862a2 2 0 01-1.995-1.858L5 7m5 4v6m4-6v6m1-10V4a1 1 0 00-1-1h-4a1 1 0 00-1 1v3M4 7h16" />
            </svg>
          </div>
          <div>
            <h3 className="text-sm font-semibold text-gray-900">{heading}</h3>
            <p className="text-xs text-gray-500 mt-0.5">This action is permanent and cannot be undone.</p>
          </div>
        </div>

        {/* Instruction */}
        <p className="text-sm text-gray-700 mb-3">
          Type{' '}
          <span className="inline-flex items-center gap-0.5 align-middle">
            <span className="font-mono font-semibold text-red-600 bg-red-50 px-1 rounded">{vmName}</span>
            <span className="relative inline-flex">
              <button
                type="button"
                onClick={copyName}
                aria-label={`Copy the name ${vmName}`}
                title="Copy name"
                className={`inline-flex items-center justify-center min-w-6 min-h-6 rounded-md transition-colors hover:bg-gray-100
                  focus:outline-none focus-visible:ring-2 focus-visible:ring-blue-500
                  ${copyState === 'copied' ? 'text-green-600' : copyState === 'failed' ? 'text-red-600' : 'text-gray-500 hover:text-gray-800'}`}
              >
                {copyState === 'copied'
                  ? <FiCheck className="w-3.5 h-3.5" aria-hidden="true" />
                  : <FiCopy className="w-3.5 h-3.5" aria-hidden="true" />}
              </button>
              {/* The bubble is the live region, outside the button so it is announced. Shown with
                  opacity (not display) so it stays in the accessibility tree. */}
              <span
                role="status"
                className={`pointer-events-none absolute left-1/2 -translate-x-1/2 bottom-full mb-1 whitespace-nowrap
                  rounded px-1.5 py-0.5 text-[11px] font-medium bg-gray-900 text-gray-50 shadow transition-opacity
                  ${copyState === 'idle' ? 'opacity-0' : 'opacity-100'}`}
              >
                {copyState === 'copied' ? 'Copied' : copyState === 'failed' ? 'Copy failed' : ''}
              </span>
            </span>
          </span>{' '}
          to confirm removal.
        </p>

        {/* Input */}
        <input
          ref={inputRef}
          type="text"
          value={inputValue}
          onChange={e => setInputValue(e.target.value)}
          onKeyDown={handleKeyDown}
          placeholder={vmName}
          className={`w-full px-3 py-2 text-sm border rounded-lg bg-white transition-colors focus:outline-none focus:ring-2
            ${matches
              ? 'border-red-400 focus:ring-red-400/30 focus:border-red-500'
              : 'border-gray-300 focus:ring-blue-500/20 focus:border-blue-400'
            }`}
        />

        {/* Actions */}
        <div className="flex gap-2 mt-4">
          <button
            onClick={onCancel}
            className="flex-1 px-4 py-2 border border-gray-300 rounded-lg text-sm font-medium text-gray-700 hover:bg-gray-50 transition-colors"
          >
            Cancel
          </button>
          <button
            onClick={onConfirm}
            disabled={!matches}
            className="flex-1 px-4 py-2 bg-red-600 hover:bg-red-700 disabled:opacity-40 disabled:cursor-not-allowed text-white rounded-lg text-sm font-semibold transition-colors"
          >
            {confirmLabel}
          </button>
        </div>
      </div>
    </div>,
    document.body,
  );
};

export default RemoveConfirmModal;
