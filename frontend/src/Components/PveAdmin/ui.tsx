import { useEffect, useId, useRef, useState, type ReactNode } from 'react';
import { Loader2, Lock, RefreshCw, type LucideIcon } from 'lucide-react';
import { FiAlertTriangle } from 'react-icons/fi';
import type { IconType } from 'react-icons';
import ConfirmActionDialog from '../TableComponents/ActionButtons/ConfirmActionDialog';
import ReadOnlyNote from '../common/ReadOnlyNote';
import { useAccess } from '../../access';
import { errorText, statusOf } from './pveAdminApi';
import '../../CSS/pve-admin.css';

/*
 * Shared building blocks for the Datacenter / PVE Management pages (prefix lp-pa-*, CSS/pve-admin.css).
 * Plain light-mode Tailwind classes: the palette handles dark mode (no dark: variants). Every write is
 * admin-only: pass `disabled={!isAdmin}` or wrap controls in <AdminOnly>.
 */

// ── Formatting ───────────────────────────────────────────────────────────────
export const fmtBytes = (n?: number | null, digits = 1): string => {
  if (n == null || !Number.isFinite(n)) return '—';
  const u = ['B', 'KiB', 'MiB', 'GiB', 'TiB', 'PiB'];
  let i = 0;
  let v = Math.abs(n);
  while (v >= 1024 && i < u.length - 1) { v /= 1024; i++; }
  return `${n < 0 ? '-' : ''}${v.toFixed(i === 0 ? 0 : digits)} ${u[i]}`;
};

/** Proxmox epoch seconds → local date and time. */
export const fmtTime = (epoch?: number | string | null): string => {
  const n = Number(epoch);
  if (!epoch || !Number.isFinite(n) || n <= 0) return '—';
  return new Date(n * 1000).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' });
};

export const fmtDuration = (seconds?: number | null): string => {
  if (seconds == null || !Number.isFinite(seconds)) return '—';
  const s = Math.max(0, Math.round(seconds));
  const d = Math.floor(s / 86400), h = Math.floor((s % 86400) / 3600), m = Math.floor((s % 3600) / 60);
  if (d) return `${d}d ${h}h`;
  if (h) return `${h}h ${m}m`;
  if (m) return `${m}m ${s % 60}s`;
  return `${s}s`;
};

export const fmtPercent = (f?: number | null) => (f == null || !Number.isFinite(f) ? '—' : `${(f * 100).toFixed(f < 0.1 ? 1 : 0)}%`);

// ── Buttons ──────────────────────────────────────────────────────────────────
type BtnProps = {
  children: ReactNode;
  onClick?: () => void;
  tone?: 'primary' | 'secondary' | 'danger' | 'ghost';
  icon?: LucideIcon;
  busy?: boolean;
  /** Disabled (aria-disabled, so it stays focusable and keeps its tooltip). */
  disabled?: boolean;
  title?: string;
  type?: 'button' | 'submit';
  size?: 'sm' | 'md';
  form?: string;
  'aria-label'?: string;
};

export const Btn = ({ children, onClick, tone = 'secondary', icon: Icon, busy, disabled, title, type = 'button', size = 'md', form, ...rest }: BtnProps) => {
  const off = disabled || busy;
  return (
    <button
      type={type}
      form={form}
      title={title}
      aria-label={rest['aria-label']}
      aria-disabled={off || undefined}
      aria-busy={busy || undefined}
      onClick={(e) => { if (off) { e.preventDefault(); return; } onClick?.(); }}
      className={`lp-pa-btn lp-pa-btn-${tone} lp-pa-btn-${size}`}
    >
      {busy ? <Loader2 size={14} className="animate-spin" aria-hidden="true" /> : Icon ? <Icon size={14} aria-hidden="true" /> : null}
      <span>{children}</span>
    </button>
  );
};

// ── Page and sections ────────────────────────────────────────────────────────
export const AdminPage = ({
  title, subtitle, icon: Icon, actions, children, readOnlyNote = true, crumb,
}: {
  title: string;
  subtitle?: ReactNode;
  icon?: LucideIcon;
  actions?: ReactNode;
  children: ReactNode;
  /** Show the "read-only" line to non-admins (default true). */
  readOnlyNote?: boolean | string;
  /** Small text above the title, e.g. "Datacenter" or "Node pve". */
  crumb?: string;
}) => {
  const { isAdmin } = useAccess();
  return (
    <div className="animate-fade-in-up space-y-5 text-left lp-pa-page">
      <header className="lp-pa-head">
        <div className="min-w-0">
          {crumb && <p className="lp-pa-crumb">{crumb}</p>}
          <h2 className="text-xl font-bold text-gray-900 flex items-center gap-2">
            {Icon && <Icon size={20} className="text-blue-600 shrink-0" aria-hidden="true" />}
            {title}
          </h2>
          {subtitle && <p className="text-sm text-gray-500 mt-0.5">{subtitle}</p>}
        </div>
        {actions && <div className="lp-pa-head-actions">{actions}</div>}
      </header>
      {!isAdmin && readOnlyNote && (
        <ReadOnlyNote>{typeof readOnlyNote === 'string' ? readOnlyNote : 'Read-only: only an administrator changes these settings.'}</ReadOnlyNote>
      )}
      {children}
    </div>
  );
};

export const Section = ({
  title, description, actions, children, id, flush = false,
}: {
  title: ReactNode;
  description?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
  id?: string;
  /** No inner padding (a table that runs to the edges). */
  flush?: boolean;
}) => {
  const auto = useId();
  const hid = `${id ?? auto}-title`;
  return (
    <section className="lp-pa-section" aria-labelledby={hid}>
      <div className="lp-pa-section-head">
        <div className="min-w-0">
          <h3 id={hid} className="text-sm font-semibold text-gray-900">{title}</h3>
          {description && <p className="text-xs text-gray-500 mt-0.5">{description}</p>}
        </div>
        {actions && <div className="lp-pa-section-actions">{actions}</div>}
      </div>
      <div className={flush ? '' : 'lp-pa-section-body'}>{children}</div>
    </section>
  );
};

/** Refresh button for a page header (spins while the queries refetch). */
export const RefreshButton = ({ onClick, busy }: { onClick: () => void; busy?: boolean }) => (
  <Btn icon={RefreshCw} onClick={onClick} busy={busy} size="sm" title="Reload from Proxmox">Reload</Btn>
);

// ── States ───────────────────────────────────────────────────────────────────
export const Loading = ({ what = 'Loading…' }: { what?: string }) => (
  <p className="flex items-center gap-2 text-sm text-gray-500 py-2" role="status">
    <Loader2 size={15} className="animate-spin" aria-hidden="true" /> {what}
  </p>
);

export const Empty = ({ children }: { children: ReactNode }) => (
  <p className="text-sm text-gray-500 py-2">{children}</p>
);

/** Why something couldn't load. A 403 is the account's Proxmox privileges, explained, not a bug. */
export const LoadError = ({ error, what, privilege, path = '/' }: { error: unknown; what: string; privilege?: string; path?: string }) => {
  if (statusOf(error) === 403) {
    return (
      <div role="alert" className="lp-pa-note lp-pa-note-warn">
        <Lock size={15} className="shrink-0 mt-0.5" aria-hidden="true" />
        <div>
          <p className="font-semibold">Your Proxmox account can't read {what}.</p>
          <p>
            {privilege
              ? <>It needs <code>{privilege}</code> on <code>{path}</code>. </>
              : null}
            Sign in with a Proxmox user that has it (an administrator), or ask one to grant it.
          </p>
        </div>
      </div>
    );
  }
  return (
    <div role="alert" className="lp-pa-note lp-pa-note-error">
      <FiAlertTriangle className="shrink-0 mt-0.5" aria-hidden="true" />
      <p>Couldn't load {what}: {errorText(error)}</p>
    </div>
  );
};

export const Note = ({ children, tone = 'info' }: { children: ReactNode; tone?: 'info' | 'warn' | 'error' }) => (
  <div className={`lp-pa-note lp-pa-note-${tone}`} role={tone === 'info' ? 'note' : 'alert'}>{children}</div>
);

// ── Small pieces ─────────────────────────────────────────────────────────────
export const Pill = ({ children, tone = 'gray', title }: { children: ReactNode; tone?: 'gray' | 'green' | 'red' | 'amber' | 'blue'; title?: string }) => (
  <span className={`lp-pa-pill lp-pa-pill-${tone}`} title={title}>{children}</span>
);

/** Used / total with a bar (meter semantics). */
export const UsageBar = ({ used, total, label }: { used?: number | null; total?: number | null; label?: string }) => {
  const f = used != null && total ? Math.min(1, Math.max(0, used / total)) : null;
  const tone = f == null ? '' : f > 0.9 ? 'lp-pa-meter-red' : f > 0.75 ? 'lp-pa-meter-amber' : '';
  return (
    <div className="lp-pa-usage">
      <div
        className={`lp-pa-meter ${tone}`}
        role="meter"
        aria-label={label ?? 'Usage'}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={f == null ? undefined : Math.round(f * 100)}
        aria-valuetext={f == null ? 'unknown' : `${fmtPercent(f)} (${fmtBytes(used)} of ${fmtBytes(total)})`}
      >
        <span style={{ inlineSize: `${(f ?? 0) * 100}%` }} />
      </div>
      <span className="lp-pa-usage-text">{f == null ? '—' : `${fmtBytes(used)} / ${fmtBytes(total)} (${fmtPercent(f)})`}</span>
    </div>
  );
};

/** Key/value list (summaries). */
export const KeyValues = ({ items }: { items: [ReactNode, ReactNode][] }) => (
  <dl className="lp-pa-kv">
    {items.map(([k, v], i) => (
      <div key={i}>
        <dt>{k}</dt>
        <dd>{v ?? '—'}</dd>
      </div>
    ))}
  </dl>
);

// ── Table ────────────────────────────────────────────────────────────────────
export interface Column<T> {
  key: string;
  label: string;
  render?: (row: T) => ReactNode;
  /** Right-aligned number column. */
  numeric?: boolean;
  className?: string;
}

/**
 * A data table that never scrolls sideways in a normal card: below 600 px of its own width each row
 * becomes a stacked card with `data-label` captions (container query, .lp-fit-table rules in index.css).
 * The first column is the row header (<th scope=row>) unless `rowHeader` names another.
 */
export function DataTable<T>({
  caption, columns, rows, rowKey, empty = 'Nothing here yet.', actions, rowHeader,
}: {
  caption: string;
  columns: Column<T>[];
  rows: T[];
  rowKey: (row: T) => string;
  empty?: ReactNode;
  /** Per-row action buttons (last column). */
  actions?: (row: T) => ReactNode;
  rowHeader?: string;
}) {
  const head = rowHeader ?? columns[0]?.key;
  if (!rows.length) return <div className="lp-pa-section-body"><Empty>{empty}</Empty></div>;
  return (
    <div className="lp-fit-table lp-pa-table">
      <table className="w-full text-sm">
        <caption className="sr-only">{caption}</caption>
        <thead>
          <tr>
            {columns.map((c) => (
              <th key={c.key} scope="col" className={c.numeric ? 'text-right' : ''}>{c.label}</th>
            ))}
            {actions && <th scope="col"><span className="sr-only">Actions</span></th>}
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={rowKey(r)}>
              {columns.map((c) => {
                const v = c.render ? c.render(r) : ((r as any)[c.key] ?? '—');
                const cls = `${c.numeric ? 'text-right tabular-nums' : ''} ${c.className ?? ''}`;
                return c.key === head
                  ? <th key={c.key} scope="row" className={`lp-pa-rowhead ${cls}`}>{v}</th>
                  : <td key={c.key} data-label={c.label} className={cls}>{v}</td>;
              })}
              {actions && <td className="lp-pa-row-actions">{actions(r)}</td>}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

// ── Forms ────────────────────────────────────────────────────────────────────
export const inputCls = 'lp-pa-input';

export const Field = ({ label, hint, children, wide }: { label: string; hint?: ReactNode; children: ReactNode; wide?: boolean }) => (
  <label className={`lp-pa-field ${wide ? 'lp-pa-field-wide' : ''}`}>
    <span className="lp-pa-field-label">{label}</span>
    {children}
    {hint && <span className="lp-pa-field-hint">{hint}</span>}
  </label>
);

/** A checkbox with its label on the right. */
export const Check = ({ label, checked, onChange, disabled, hint }: { label: string; checked: boolean; onChange: (v: boolean) => void; disabled?: boolean; hint?: ReactNode }) => (
  <label className="lp-pa-check">
    <input type="checkbox" checked={checked} disabled={disabled} onChange={(e) => onChange(e.target.checked)} />
    <span>{label}{hint && <span className="lp-pa-field-hint block">{hint}</span>}</span>
  </label>
);

/**
 * A native modal form (<dialog> + showModal, Esc closes). Mount it only while open. The form's native
 * validation runs before onSubmit; `:user-invalid` marks bad fields after the user touched them.
 */
export const FormDialog = ({
  title, children, onSubmit, onClose, submitLabel = 'Save', busy, wide, danger, info,
}: {
  title: string;
  children: ReactNode;
  onSubmit: () => void | Promise<void>;
  onClose: () => void;
  submitLabel?: string;
  busy?: boolean;
  wide?: boolean;
  danger?: boolean;
  /** Read-only dialog: one button (submitLabel, e.g. 'Close'), no Cancel. */
  info?: boolean;
}) => {
  const ref = useRef<HTMLDialogElement>(null);
  const id = useId();
  const closeRef = useRef(onClose);
  closeRef.current = onClose;
  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    const onCancel = (e: Event) => { e.preventDefault(); closeRef.current(); };
    d.addEventListener('cancel', onCancel);
    if (!d.open) d.showModal();
    return () => d.removeEventListener('cancel', onCancel);
  }, []);
  return (
    <dialog ref={ref} aria-labelledby={`${id}-t`} className={`lp-pa-dialog ${wide ? 'lp-pa-dialog-wide' : ''}`}
            onClick={(e) => e.stopPropagation()}>
      <form
        onSubmit={(e) => { e.preventDefault(); if (!busy) void onSubmit(); }}
        className="flex flex-col min-h-0"
      >
        <h1 id={`${id}-t`} className="lp-pa-dialog-title">{title}</h1>
        <div className="lp-pa-dialog-body">{children}</div>
        <div className="lp-pa-dialog-foot">
          {!info && <Btn onClick={onClose}>Cancel</Btn>}
          <Btn type="submit" tone={danger ? 'danger' : 'primary'} busy={busy}>{submitLabel}</Btn>
        </div>
      </form>
    </dialog>
  );
};

/**
 * Promise-based confirmation: `const [dialog, confirm] = useConfirm();` render {dialog}, then
 * `if (await confirm({title, message, confirmLabel})) …`.
 */
export const useConfirm = () => {
  const [req, setReq] = useState<null | {
    title: string; message: ReactNode; confirmLabel: string; tone?: 'danger' | 'warning'; icon?: IconType;
    resolve: (ok: boolean) => void;
  }>(null);
  const dialog = req ? (
    <ConfirmActionDialog
      title={req.title}
      message={req.message}
      confirmLabel={req.confirmLabel}
      tone={req.tone ?? 'danger'}
      icon={req.icon ?? FiAlertTriangle}
      onConfirm={() => { req.resolve(true); setReq(null); }}
      onCancel={() => { req.resolve(false); setReq(null); }}
    />
  ) : null;
  const confirm = (o: { title: string; message: ReactNode; confirmLabel: string; tone?: 'danger' | 'warning'; icon?: IconType }) =>
    new Promise<boolean>((resolve) => setReq({ ...o, resolve }));
  return [dialog, confirm] as const;
};

/** Read-only for non-admins: disables everything inside (fieldset), keeps the layout. */
export const AdminOnly = ({ children }: { children: ReactNode }) => {
  const { isAdmin } = useAccess();
  return <fieldset disabled={!isAdmin} className="contents" title={isAdmin ? undefined : 'Only an administrator can change this'}>{children}</fieldset>;
};
