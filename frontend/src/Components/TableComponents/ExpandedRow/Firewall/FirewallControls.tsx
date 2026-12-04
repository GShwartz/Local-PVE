import type { IconType } from 'react-icons';

export const Spinner = ({ className = 'h-3.5 w-3.5' }: { className?: string }) => (
  <svg className={`animate-spin ${className}`} fill="none" viewBox="0 0 24 24" aria-hidden="true">
    <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="4" />
    <path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z" />
  </svg>
);

/*
 * On/off switch: a real checkbox (keyboard, form semantics) with role="switch" so screen readers
 * announce on/off, and the `switch` attribute for browsers that render a native switch. The
 * visual track is the same peer-styled one NetworkingModal uses; the knob stays white (bg-[#fff])
 * in both themes.
 */
export const Switch = ({
  checked, onChange, label, disabled, busy, blocked, hideLabel,
}: {
  checked: boolean;
  onChange: (next: boolean) => void;
  label: string;
  disabled?: boolean;
  /** Its own write is running: spinner, and changes are ignored. */
  busy?: boolean;
  /** Another write is running: changes are ignored (no spinner). */
  blocked?: boolean;
  hideLabel?: boolean;
}) => {
  const held = !!(busy || blocked);
  return (
  <label className={`inline-flex items-center gap-2 ${disabled || held ? 'cursor-not-allowed opacity-60' : 'cursor-pointer'}`}>
    <span className={hideLabel ? 'sr-only' : 'text-sm text-gray-700'}>{label}</span>
    <span className="relative inline-flex items-center">
      <input
        type="checkbox"
        role="switch"
        {...({ switch: '' } as Record<string, string>)}
        className="sr-only peer"
        checked={checked}
        disabled={disabled}
        // Busy: aria-disabled rather than disabled, so a focused switch keeps focus while its
        // write runs. The input is controlled, so an ignored click snaps back.
        aria-disabled={held || undefined}
        aria-busy={busy || undefined}
        onChange={(e) => { if (!held) onChange(e.target.checked); }}
      />
      <span
        aria-hidden="true"
        className="w-9 h-5 bg-gray-300 rounded-full transition-colors peer-checked:bg-emerald-600
                   peer-focus-visible:ring-2 peer-focus-visible:ring-blue-500 peer-focus-visible:ring-offset-2
                   after:content-[''] after:absolute after:top-[2px] after:left-[2px] after:bg-[#fff] after:rounded-full
                   after:h-4 after:w-4 after:transition-all peer-checked:after:translate-x-4"
      />
      {busy && <Spinner className="absolute -right-5 h-3.5 w-3.5 text-gray-500" />}
    </span>
  </label>
  );
};

/** Icon-only button with the name as tooltip and accessible name (the app's row-action style). */
export const IconButton = ({
  icon: Icon, label, onClick, disabled, blocked, tone = 'gray',
}: {
  icon: IconType;
  label: string;
  onClick: () => void;
  disabled?: boolean;
  /** Unavailable for now (a write is running, or the rule is already first/last): aria-disabled, so the button keeps focus. */
  blocked?: boolean;
  tone?: 'gray' | 'red' | 'blue';
}) => {
  const hover = { gray: 'hover:bg-gray-200 hover:text-gray-900', red: 'hover:bg-red-50 hover:text-red-600', blue: 'hover:bg-blue-50 hover:text-blue-600' }[tone];
  return (
    <button
      type="button"
      title={label}
      aria-label={label}
      onClick={() => { if (!blocked) onClick(); }}
      disabled={disabled}
      aria-disabled={blocked || undefined}
      className={`p-1.5 rounded-md text-gray-500 transition-colors ${blocked ? 'opacity-30 cursor-not-allowed' : hover} disabled:opacity-30 disabled:cursor-not-allowed disabled:hover:bg-transparent`}
    >
      <Icon className="w-3.5 h-3.5" aria-hidden="true" />
    </button>
  );
};
