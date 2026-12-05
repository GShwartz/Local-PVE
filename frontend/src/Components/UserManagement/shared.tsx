// Pieces shared by the User Management page's sections (Proxmox users, local agent accounts).
import { useEffect, useId, useRef, type FormEvent, type ReactNode } from 'react';
import { ShieldCheck, Settings, Eye, Check, X, AlertCircle, type LucideIcon } from 'lucide-react';

export type Role = 'admin' | 'operator' | 'viewer';

export const roleConfig: Record<Role, { label: string; icon: LucideIcon; color: string; bg: string; pve: string }> = {
  admin:    { label: 'Admin',    icon: ShieldCheck, color: 'text-purple-700', bg: 'bg-purple-100', pve: 'Administrator: everything, including users, firewalls and host settings' },
  operator: { label: 'Operator', icon: Settings,    color: 'text-blue-700',   bg: 'bg-blue-100',   pve: 'LocalPVEOperator in Proxmox; in the app, only what an admin ticks under Permissions' },
  viewer:   { label: 'Viewer',   icon: Eye,         color: 'text-gray-600',   bg: 'bg-gray-100',   pve: 'PVEAuditor: read only' },
};

export const errText = (err: any, fallback: string) => err?.response?.data?.detail || err?.message || fallback;
export const fmtLogin = (v: string | null) =>
  v ? new Date(v).toLocaleString(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' }) : null;
export const inputCls = `w-full border border-gray-300 rounded-lg px-3 py-2 text-sm text-gray-800 bg-white
                  focus:outline-none focus:ring-2 focus:ring-blue-500/30 focus:border-blue-500 transition-colors`;
export const labelCls = 'block text-xs font-semibold text-gray-500 uppercase tracking-wider mb-1.5';

/*
 * A form in a native modal <dialog>: top layer, inert page, focus kept inside, Esc closes and
 * focus returns to the opener. No light dismiss (closedby="closerequest"), so a stray click
 * outside doesn't throw away what was typed. Mount it only while open.
 */
export const FormDialog = ({
  title, icon: Icon, onClose, onSubmit, busy, error, submitLabel, children, wide = false, extraAction,
}: {
  title: string;
  icon: LucideIcon;
  onClose: () => void;
  onSubmit: () => void;
  busy: boolean;
  error: string;
  submitLabel: string;
  children: ReactNode;
  /** A wider dialog (max-w-2xl) for longer forms. */
  wide?: boolean;
  /** A third button left of Cancel (e.g. "Reset to defaults"). */
  extraAction?: ReactNode;
}) => {
  const ref = useRef<HTMLDialogElement>(null);
  const id = useId();
  const close = useRef(onClose);
  close.current = onClose;
  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    const onCloseEvt = () => close.current();
    d.addEventListener('close', onCloseEvt);
    if (!d.open) d.showModal();
    return () => d.removeEventListener('close', onCloseEvt);
  }, []);

  return (
    <dialog
      ref={ref}
      {...({ closedby: 'closerequest' } as Record<string, string>)}
      aria-labelledby={`${id}-title`}
      className={`lp-confirm w-[calc(100%-2rem)] ${wide ? 'max-w-2xl' : 'max-w-md'} p-0 rounded-2xl border border-gray-300 bg-white text-gray-800 shadow-2xl animate-in fade-in zoom-in-95 text-left`}
    >
      <div className="flex items-center justify-between px-6 py-4 border-b border-gray-200">
        <div className="flex items-center gap-2">
          <Icon size={18} className="text-blue-600" aria-hidden="true" />
          <h2 id={`${id}-title`} className="text-base font-semibold text-gray-900">{title}</h2>
        </div>
        <button type="button" onClick={() => ref.current?.close()} aria-label="Close" className="text-gray-400 hover:text-gray-600 p-1 rounded-lg hover:bg-gray-100">
          <X size={18} />
        </button>
      </div>
      <form
        noValidate
        onSubmit={(e: FormEvent) => { e.preventDefault(); if (!busy) onSubmit(); }}
        className="px-6 py-5 space-y-4"
      >
        {error && (
          <div role="alert" className="flex items-center gap-2 p-3 bg-red-50 border border-red-200 rounded-lg text-red-600 text-sm">
            <AlertCircle size={15} className="flex-shrink-0" aria-hidden="true" />
            {error}
          </div>
        )}
        {children}
        <div className="flex flex-wrap gap-3 pt-1">
          {extraAction}
          <button type="button" onClick={() => ref.current?.close()} className="flex-1 px-4 py-2 border border-gray-300 rounded-lg text-sm font-medium text-gray-700 hover:bg-gray-100 transition-colors">
            Cancel
          </button>
          <button type="submit" disabled={busy} className="flex-1 px-4 py-2 bg-blue-600 hover:bg-blue-700 text-white rounded-lg text-sm font-semibold transition-colors disabled:opacity-60 flex items-center justify-center gap-2">
            {busy ? <span className="animate-spin rounded-full h-4 w-4 border-2 border-white/40 border-t-white" aria-hidden="true" /> : <Check size={15} aria-hidden="true" />}
            {busy ? 'Working…' : submitLabel}
          </button>
        </div>
      </form>
    </dialog>
  );
};

export const RoleBadge = ({ role }: { role: Role | null }) => {
  if (!role) return <span className="inline-flex px-2.5 py-1 rounded-full text-xs font-semibold bg-amber-100 text-amber-800" title="In no Local-PVE group: set a role">No role</span>;
  const cfg = roleConfig[role];
  const Icon = cfg.icon;
  return (
    <span className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-semibold ${cfg.bg} ${cfg.color}`} title={cfg.pve}>
      <Icon size={12} aria-hidden="true" /> {cfg.label}
    </span>
  );
};

export const iconBtn = 'p-1.5 rounded-lg text-gray-400 transition-colors aria-disabled:opacity-30 aria-disabled:cursor-not-allowed';

