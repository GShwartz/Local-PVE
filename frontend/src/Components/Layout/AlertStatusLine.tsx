import { FiAlertCircle, FiAlertTriangle, FiCheckCircle, FiInfo, FiX } from 'react-icons/fi';
import { Alert } from '../Alerts';

/*
 * The live alerts, as one line in the middle of the navbar. They used to pop up at the
 * top-right of the page, on top of the VM table's action buttons; the navbar is outside the
 * page content, so nothing is ever covered. Shows the newest alert, "+N" for the others still
 * showing, and ✕ to dismiss it (revealing the previous one). Every alert is also in the bell
 * history, so a click on the message opens that.
 */

interface AlertStatusLineProps {
  alerts: Alert[];
  onDismiss: (id: string) => void;
  onOpenHistory: () => void;
}

const LOOK: Record<string, { cls: string; Icon: typeof FiInfo; label: string }> = {
  success: { cls: 'bg-green-50 border-green-200 text-green-800', Icon: FiCheckCircle, label: 'Success' },
  error: { cls: 'bg-red-50 border-red-200 text-red-800', Icon: FiAlertCircle, label: 'Error' },
  warning: { cls: 'bg-amber-50 border-amber-200 text-amber-800', Icon: FiAlertTriangle, label: 'Warning' },
  info: { cls: 'bg-blue-50 border-blue-200 text-blue-800', Icon: FiInfo, label: 'Info' },
};

const AlertStatusLine = ({ alerts, onDismiss, onOpenHistory }: AlertStatusLineProps) => {
  const visible = alerts.filter((a) => !a.message.toLowerCase().includes('initializing'));
  const current = visible[visible.length - 1];
  const others = visible.length - 1;
  const look = current ? LOOK[current.type] ?? LOOK.info : null;

  return (
    <div className="flex-1 min-w-0 flex justify-center px-1 sm:px-3">
      {/* Always rendered, so screen readers announce each new message. */}
      <div role="status" aria-live="polite" className="min-w-0 max-w-full sm:max-w-xl">
        {current && look && (
          <div
            key={current.id}
            className={`flex items-center gap-2 h-8 pl-3 pr-1 rounded-full border text-sm shadow-sm min-w-0 animate-in fade-in slide-in-from-top-1 ${look.cls}`}
          >
            <look.Icon className="shrink-0 w-4 h-4" aria-hidden="true" />
            <span className="sr-only">{look.label}:</span>
            <button
              type="button"
              onClick={onOpenHistory}
              title={`${current.message}\n(click for all notifications)`}
              className="min-w-0 truncate font-medium text-left hover:underline underline-offset-2"
            >
              {current.message}
            </button>
            {others > 0 && (
              <span
                className="shrink-0 text-xs font-semibold px-1.5 rounded-full bg-gray-900/10 max-sm:hidden"
                title={`${others} more`}
              >
                +{others}
              </span>
            )}
            <button
              type="button"
              onClick={() => onDismiss(current.id)}
              className="shrink-0 p-1 rounded-full hover:bg-gray-900/10"
              aria-label="Dismiss"
              title="Dismiss"
            >
              <FiX className="w-3.5 h-3.5" aria-hidden="true" />
            </button>
          </div>
        )}
      </div>
    </div>
  );
};

export default AlertStatusLine;
