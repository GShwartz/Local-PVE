import { useEffect, useId, useMemo, useRef, useState, type ReactNode } from 'react';
import { keepPreviousData, useQuery, useQueryClient } from '@tanstack/react-query';
import { Database, RotateCcw, Save, Sparkles, Trash2 } from 'lucide-react';
import { FiTrash2 } from 'react-icons/fi';
import '../../CSS/agent-settings.css';
import '../../CSS/db-settings.css';
import CopyButton from '../Agents/CopyButton';
import ConfirmActionDialog from '../TableComponents/ActionButtons/ConfirmActionDialog';
import { useUserInvalidAria } from './AgentsSettings';
import {
  bytes, cleanupNow, dbErrorText, dbSettingsKey, estimateDb, fetchDbSettings, saveDbSettings,
  type DbEstimate, type DbPool, type DbRecommendation, type DbRetention, type DbSettingsView,
} from './dbSettingsApi';

/*
 * Settings → Database: the admin estimates how big this installation gets (VMs and agents, people at once, the
 * database machine). The page recommends the backend's connection pool, how long to keep history and PostgreSQL
 * server settings, and estimates the database size. The pool and the history settings are saved and applied by the
 * backend (pool: next start; history: the clean-up every 6 h or "Clean up now"); the PostgreSQL settings are applied
 * by hand on the database machine (the app's database user isn't a superuser), with copyable commands.
 * Recommendations recompute as you type (debounced) from the values on the page, saved or not.
 */

type Section = 'estimate' | 'pool' | 'retention';
type Draft = Record<Section, Record<string, string>> & { ssd: boolean };

interface NumField { section: Section; key: string; label: string; unit?: string; hint?: string; error: string }

const ESTIMATE_FIELDS: NumField[] = [
  { section: 'estimate', key: 'vms', label: 'Virtual machines', hint: 'Proxmox VMs this app will manage.', error: 'Enter a whole number' },
  { section: 'estimate', key: 'agents', label: 'Agents', hint: 'Machines running the Local-PVE agent.', error: 'Enter a whole number' },
  { section: 'estimate', key: 'users', label: 'People using the app at once', hint: 'Signed-in browser tabs at the busiest time.', error: 'Enter a whole number' },
  { section: 'estimate', key: 'db_ram_gb', label: 'Database machine RAM', unit: 'GB', error: 'Enter a whole number of GB' },
  { section: 'estimate', key: 'db_cores', label: 'Database machine CPU cores', error: 'Enter a whole number' },
];
const POOL_FIELDS: NumField[] = [
  { section: 'pool', key: 'pool_size', label: 'Pool size', hint: 'Connections the backend keeps open.', error: 'Enter a whole number' },
  { section: 'pool', key: 'max_overflow', label: 'Extra connections at peaks', hint: 'Opened when the pool is busy, closed afterwards.', error: 'Enter a whole number' },
  { section: 'pool', key: 'pool_timeout_s', label: 'Wait for a free connection', unit: 's', hint: 'Then the request fails.', error: 'Enter a whole number of seconds' },
  { section: 'pool', key: 'pool_recycle_s', label: 'Replace connections after', unit: 's', error: 'Enter a whole number of seconds' },
];
const RETENTION_FIELDS: NumField[] = [
  { section: 'retention', key: 'audit_days', label: 'Keep the audit log for', unit: 'days', hint: '0 = keep forever.', error: '' },
  { section: 'retention', key: 'sessions_days', label: 'Keep ended sign-ins for', unit: 'days', hint: 'Sign-in records hold Proxmox tickets; ended ones are of no use.', error: 'Enter a whole number of days' },
  { section: 'retention', key: 'history_days', label: 'Keep terminal history for', unit: 'days', hint: '0 = keep forever. Shell commands recorded from agents (Agents → Terminal history).', error: '' },
];

const toDraft = (v: DbSettingsView['settings']): Draft => ({
  estimate: Object.fromEntries(Object.entries(v.estimate).filter(([k]) => k !== 'ssd').map(([k, x]) => [k, String(x)])),
  pool: Object.fromEntries(Object.entries(v.pool).map(([k, x]) => [k, String(x)])),
  retention: Object.fromEntries(Object.entries(v.retention).map(([k, x]) => [k, String(x)])),
  ssd: v.estimate.ssd,
});

/** The draft as numbers, or null while any field isn't a whole number in range. */
const parseDraft = (d: Draft, limits: DbSettingsView['limits']) => {
  const out: Record<string, Record<string, number>> = { estimate: {}, pool: {}, retention: {} };
  for (const section of ['estimate', 'pool', 'retention'] as Section[]) {
    for (const [k, raw] of Object.entries(d[section])) {
      const lim = (limits[section] as Record<string, { min: number; max: number }>)[k];
      if (!/^\d+$/.test(raw.trim())) return null;
      const n = Number(raw);
      if (lim && (n < lim.min || n > lim.max)) return null;
      out[section][k] = n;
    }
  }
  const a = out.retention.audit_days;
  if (a > 0 && a < limits.audit_days_min) return null;
  return {
    estimate: { ...(out.estimate as unknown as Omit<DbEstimate, 'ssd'>), ssd: d.ssd } as DbEstimate,
    pool: out.pool as unknown as DbPool,
    retention: out.retention as unknown as DbRetention,
  };
};

const useDebounced = <T,>(value: T, ms: number): T => {
  const [v, setV] = useState(value);
  useEffect(() => {
    const t = window.setTimeout(() => setV(value), ms);
    return () => window.clearTimeout(t);
  }, [value, ms]);
  return v;
};

const fmtDays = (d: number) => (d === 0 ? 'forever' : d % 365 === 0 ? `${d / 365} year${d === 365 ? '' : 's'}` : `${d} days`);
const fmtWhen = (iso: string | null | undefined) => (iso ? new Date(iso).toLocaleString() : '—');
const TABLE_LABEL: Record<string, string> = {
  audit_log: 'audit entries', user_sessions: 'sign-in records', app_sessions: 'agents-only sessions', legacy_sessions: 'legacy sign-in records',
};

// ── one number field ──────────────────────────────────────────────────────────

const NumberInput = ({ f, value, onChange, min, max, recommended, envNote, audit }: {
  f: NumField; value: string; onChange: (v: string) => void; min: number; max: number;
  recommended?: number; envNote?: string; audit?: number;
}) => {
  const id = useId();
  const ref = useRef<HTMLInputElement>(null);
  const errText = audit !== undefined ? `Enter 0 (keep forever) or ${audit} to ${max}` : `${f.error} from ${min} to ${max}`;
  useEffect(() => {
    // 1–29 audit days: 0 or at least 30 (the audit log is the security record).
    if (audit === undefined || !ref.current) return;
    const n = Number(value);
    ref.current.setCustomValidity(/^\d+$/.test(value) && n > 0 && n < audit ? errText : '');
  }, [audit, value, errText]);
  const hints = [f.hint, envNote].filter(Boolean).join(' ');
  return (
    <div className="lp-as-field">
      <label htmlFor={id} className="lp-as-label">{f.label}</label>
      {hints && <span id={`${id}-h`} className="lp-as-hint">{hints}</span>}
      <span className="lp-as-unit">
        <input
          ref={ref} id={id} className="lp-as-input lp-as-num" type="number" inputMode="numeric" required
          min={min} max={max} step={1} value={value} onChange={(e) => onChange(e.target.value)}
          aria-describedby={hints ? `${id}-h` : undefined} data-error={`${id}-e`}
        />
        {f.unit}
      </span>
      {recommended !== undefined && (
        <span className="lp-db-rec">Recommended: <strong>{recommended.toLocaleString()}</strong>{f.unit ? ` ${f.unit}` : ''}
          {audit !== undefined && recommended > 0 ? ` (${fmtDays(recommended)})` : ''}</span>
      )}
      <span id={`${id}-e`} className="lp-as-err"><span role="img" aria-label="Error">⚠</span> {errText}</span>
    </div>
  );
};

const Stat = ({ label, children }: { label: string; children: ReactNode }) => (
  <div className="lp-db-stat"><dt>{label}</dt><dd>{children}</dd></div>
);

// ── the card ──────────────────────────────────────────────────────────────────

const DatabaseSettings = ({ addAlert }: { addAlert: (msg: string, type: string) => void }) => {
  const q = useQuery({ queryKey: dbSettingsKey, queryFn: fetchDbSettings, staleTime: 15_000 });
  return (
    <section className="lp-as lp-db" aria-labelledby="lp-db-title">
      <div className="lp-as-head">
        <Database size={16} className="text-blue-500" aria-hidden="true" />
        <h3 id="lp-db-title">Database</h3>
      </div>
      <div className="lp-as-body">
        {q.isPending && <p className="lp-as-intro" role="status">Loading the database settings…</p>}
        {q.isError && <p className="lp-as-alert" role="alert">Couldn't load the database settings: {dbErrorText(q.error)}</p>}
        {q.data && <DbForm view={q.data} addAlert={addAlert} />}
      </div>
    </section>
  );
};

const DbForm = ({ view, addAlert }: { view: DbSettingsView; addAlert: (msg: string, type: string) => void }) => {
  const qc = useQueryClient();
  const uid = useId();
  const formRef = useRef<HTMLFormElement>(null);
  const announcerRef = useRef<HTMLDivElement>(null);
  useUserInvalidAria(formRef, announcerRef);

  // A refetch with the same values keeps the edits; a save (new values) resets the form to them.
  const savedKey = JSON.stringify(view.settings);
  const initial = useMemo(() => toDraft(view.settings), [savedKey]); // eslint-disable-line react-hooks/exhaustive-deps
  const [draft, setDraft] = useState<Draft>(initial);
  useEffect(() => setDraft(initial), [initial]);
  const dirty = JSON.stringify(draft) !== JSON.stringify(initial);
  const [saving, setSaving] = useState(false);
  const [cleaning, setCleaning] = useState(false);
  const [confirmCleanup, setConfirmCleanup] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const parsed = useMemo(() => parseDraft(draft, view.limits), [draft, view.limits]);
  const debounced = useDebounced(parsed, 400);
  const est = useQuery({
    queryKey: ['db-estimate', debounced],
    queryFn: () => estimateDb(debounced!),
    enabled: debounced !== null && dirty,
    placeholderData: keepPreviousData,
    staleTime: 60_000,
  });
  // Saved values → the recommendation that came with them; edited values → the live estimate.
  const rec: DbRecommendation = (dirty && est.data) || view.recommendation;
  const [announce, setAnnounce] = useState('');
  useEffect(() => {
    if (!dirty || !est.data) return;
    setAnnounce(`Estimate updated: about ${bytes(est.data.size.after_1y_bytes)} after a year; `
      + `database machine ${est.data.machine.ram_gb} GB RAM, ${est.data.machine.cores} cores recommended.`);
  }, [est.data, dirty]);

  const set = (section: Section, key: string) => (v: string) =>
    setDraft((d) => ({ ...d, [section]: { ...d[section], [key]: v } }));
  const applyRecommended = (section: 'pool' | 'retention') =>
    setDraft((d) => ({ ...d, [section]: Object.fromEntries(Object.entries(rec[section]).map(([k, x]) => [k, String(x)])) }));

  const save = async () => {
    if (saving || !dirty) return;
    if (!formRef.current?.reportValidity() || !parsed) return;
    setError(null);
    setSaving(true);
    try {
      const next = await saveDbSettings(parsed);
      qc.setQueryData(dbSettingsKey, next);
      addAlert(next.restart_needed
        ? 'Database settings saved. Restart the backend to use the new connection pool.'
        : 'Database settings saved.', 'success');
    } catch (e) {
      setError(dbErrorText(e));
    } finally {
      setSaving(false);
    }
  };

  const runCleanup = async () => {
    setConfirmCleanup(false);
    setCleaning(true);
    try {
      const { result } = await cleanupNow();
      const n = Object.values(result.deleted).reduce((a, b) => a + b, 0);
      addAlert(result.error ? `Clean-up stopped: ${result.error}` : n ? `Clean-up removed ${n.toLocaleString()} old row${n === 1 ? '' : 's'}.` : 'Clean-up: nothing to remove.',
        result.error ? 'error' : 'success');
      await qc.invalidateQueries({ queryKey: dbSettingsKey });
    } catch (e) {
      addAlert(`Clean-up failed: ${dbErrorText(e)}`, 'error');
    } finally {
      setCleaning(false);
    }
  };

  const s = view.stats;
  const limits = view.limits;
  const pg = s.engine === 'postgresql';
  const savedAudit = view.settings.retention.audit_days;
  const last = view.last_cleanup;
  const envPool = view.env_pool as Record<string, number>;
  const ENV_NAME: Record<string, string> = { pool_size: 'DB_POOL_SIZE', max_overflow: 'DB_MAX_OVERFLOW', pool_timeout_s: 'DB_POOL_TIMEOUT', pool_recycle_s: 'DB_POOL_RECYCLE' };
  const differs = rec.postgres.filter((p) => p.current != null && p.current !== p.value);

  return (
    <form ref={formRef} onSubmit={(e) => { e.preventDefault(); void save(); }}>
      <p className="lp-as-intro">
        Estimate how big this installation will get. The page recommends the backend's connection pool, how long to
        keep history and PostgreSQL settings, and estimates the database size. The backend applies the pool (at its
        next start) and the history settings; PostgreSQL settings are applied on the database machine with the
        commands below.
      </p>

      {/* Now */}
      <dl className="lp-db-stats" aria-label="The database now">
        <Stat label="PostgreSQL">{s.version ?? (s.engine || '—')}</Stat>
        <Stat label="Size">{bytes(s.size_bytes)}</Stat>
        <Stat label="Agents enrolled">{s.agents ?? '—'}</Stat>
        <Stat label="Audit log">{s.audit_rows != null ? `${s.audit_rows.toLocaleString()} entries` : '—'}
          {s.audit_rows_per_day_30d != null && <span className="lp-db-sub">{s.audit_rows_per_day_30d} a day (30-day average)</span>}</Stat>
        <Stat label="Server connections">{s.settings.max_connections ?? '—'}</Stat>
        <Stat label="Backend pool now">
          {view.active_pool.pool_size} + {view.active_pool.max_overflow} extra
          {view.restart_needed && <span className="lp-as-badge lp-db-restart">Restart the backend to use {view.next_pool.pool_size} + {view.next_pool.max_overflow}</span>}
        </Stat>
      </dl>
      {s.error && <p className="lp-as-alert" role="alert">Couldn't read the database statistics ({s.error}).</p>}
      {s.tables.length > 0 && (
        <details className="lp-db-details">
          <summary>Tables ({s.tables.length})</summary>
          <div className="lp-db-scroll" tabIndex={0} role="region" aria-label="Tables">
            <table className="lp-db-table">
              <thead><tr><th scope="col">Table</th><th scope="col" className="lp-db-num">Rows</th><th scope="col" className="lp-db-num">Size</th></tr></thead>
              <tbody>
                {s.tables.map((t) => (
                  <tr key={t.name}><th scope="row"><code>{t.name}</code></th><td className="lp-db-num">{t.rows.toLocaleString()}</td><td className="lp-db-num">{bytes(t.bytes)}</td></tr>
                ))}
              </tbody>
            </table>
          </div>
        </details>
      )}

      <div className="lp-as-grid lp-db-grid">
        {/* Estimate */}
        <fieldset className="lp-as-group">
          <legend>Expected size</legend>
          {ESTIMATE_FIELDS.map((f) => {
            const lim = (limits.estimate as Record<string, { min: number; max: number }>)[f.key];
            return <NumberInput key={f.key} f={f} value={draft.estimate[f.key]} onChange={set('estimate', f.key)} min={lim.min} max={lim.max} />;
          })}
          <div className="lp-as-field lp-as-field-check">
            <input id={`${uid}-ssd`} type="checkbox" className="lp-as-check" checked={draft.ssd}
                   onChange={(e) => setDraft((d) => ({ ...d, ssd: e.target.checked }))} />
            <label htmlFor={`${uid}-ssd`} className="lp-as-label">The database is on SSD storage</label>
          </div>
        </fieldset>

        {/* Result */}
        <div className="lp-as-group lp-db-result" aria-busy={est.isFetching}>
          <h4 className="lp-db-h4">Estimate{dirty && est.isFetching ? <span className="lp-db-sub"> (updating…)</span> : null}</h4>
          {dirty && !parsed && <p className="lp-as-hint-inline">Fix the highlighted values to update the estimate.</p>}
          <dl className="lp-db-stats lp-db-stats-tight">
            <Stat label="Audit entries a day">{Math.round(rec.size.audit_rows_per_day).toLocaleString()}</Stat>
            <Stat label="Growth a month">{bytes(rec.size.growth_per_month_bytes)}</Stat>
            <Stat label="After 1 year">{bytes(rec.size.after_1y_bytes)}</Stat>
            <Stat label={rec.size.steady_bytes != null ? 'Stops growing at' : 'After 3 years'}>
              {bytes(rec.size.steady_bytes ?? rec.size.after_3y_bytes)}
            </Stat>
          </dl>
          <h4 className="lp-db-h4">Database machine</h4>
          <dl className="lp-db-stats lp-db-stats-tight">
            <Stat label="RAM">{rec.machine.ram_gb} GB</Stat>
            <Stat label="CPU cores">{rec.machine.cores}</Stat>
            <Stat label="Disk for the database">{rec.machine.disk_gb} GB</Stat>
          </dl>
          {rec.warnings.length > 0 && (
            <ul className="lp-db-warn">
              {rec.warnings.map((w) => <li key={w}><span role="img" aria-label="Warning">⚠</span> {w}</li>)}
            </ul>
          )}
          <details className="lp-db-details">
            <summary>How this is estimated</summary>
            <p className="lp-as-hint-inline">
              About {rec.assumptions.audit_rows_per_vm_day} audit entries a day per VM, {rec.assumptions.audit_rows_per_agent_day} per
              agent and {rec.assumptions.audit_rows_per_user_day} per person, {rec.assumptions.logins_per_user_day} sign-ins a day per
              person, {bytes(rec.size.audit_row_bytes)} per audit entry{s.audit_row_bytes ? ' (measured on this database)' : ''}, and one
              last-seen write a minute per online agent. RAM covers the often-read data (everything but older audit entries) and the
              connections; disk leaves room for clean-up, the write-ahead log and one backup copy.
            </p>
          </details>
        </div>

        {/* Pool */}
        <fieldset className="lp-as-group">
          <legend>Backend connection pool</legend>
          <p className="lp-as-hint-inline lp-db-note">Applies when the backend starts next.</p>
          {POOL_FIELDS.map((f) => {
            const lim = limits.pool[f.key as keyof DbPool];
            const env = envPool[f.key] !== undefined ? `Set to ${envPool[f.key]} by ${ENV_NAME[f.key]} in the environment, which wins over this value.` : undefined;
            return <NumberInput key={f.key} f={f} value={draft.pool[f.key]} onChange={set('pool', f.key)} min={lim.min} max={lim.max}
                                recommended={(rec.pool as unknown as Record<string, number>)[f.key]} envNote={env} />;
          })}
          <button type="button" className="lp-as-btn" onClick={() => applyRecommended('pool')}><Sparkles size={13} aria-hidden="true" /> Use recommended pool</button>
        </fieldset>

        {/* Retention */}
        <fieldset className="lp-as-group">
          <legend>History</legend>
          {RETENTION_FIELDS.map((f) => {
            const lim = limits.retention[f.key as keyof DbRetention];
            return <NumberInput key={f.key} f={f} value={draft.retention[f.key]} onChange={set('retention', f.key)} min={lim.min} max={lim.max}
                                recommended={(rec.retention as unknown as Record<string, number>)[f.key]}
                                audit={f.key === 'audit_days' ? limits.audit_days_min : undefined} />;
          })}
          <button type="button" className="lp-as-btn" onClick={() => applyRecommended('retention')}><Sparkles size={13} aria-hidden="true" /> Use recommended history</button>
          <div className="lp-db-cleanup">
            <p className="lp-as-hint-inline">
              Old rows are removed {Math.round(view.schedule.first_run_s / 60)} minutes after the backend starts and then every {Math.round(view.schedule.every_s / 3600)} hours,
              with the saved values (audit log: {fmtDays(savedAudit)}).
              {' '}Last clean-up: {last ? <>{fmtWhen(last.at)} by {last.by}{last.error ? ` — stopped: ${last.error}` : `, removed ${Object.entries(last.deleted).filter(([, n]) => n).map(([t, n]) => `${n.toLocaleString()} ${TABLE_LABEL[t] ?? t}`).join(', ') || 'nothing'}`}</> : 'not since the backend started'}.
            </p>
            <button type="button" className="lp-as-btn" disabled={cleaning || dirty} aria-describedby={dirty ? `${uid}-cdirty` : undefined}
                    onClick={() => setConfirmCleanup(true)}>
              <Trash2 size={13} aria-hidden="true" /> {cleaning ? 'Cleaning up…' : 'Clean up now'}
            </button>
            {dirty && <span id={`${uid}-cdirty`} className="lp-as-hint">Save first: the clean-up uses the saved values.</span>}
          </div>
        </fieldset>
      </div>

      {/* PostgreSQL */}
      <fieldset className="lp-as-group lp-db-pg">
        <legend>PostgreSQL server settings</legend>
        <p className="lp-as-hint-inline">
          Recommended for a {draft.estimate.db_ram_gb || '?'} GB, {draft.estimate.db_cores || '?'}-core database machine and the pool above.
          {pg ? (differs.length ? ` ${differs.length} of ${rec.postgres.length} differ from what the server uses now.` : ' The server already uses these values.')
              : ' (The current values can only be read from PostgreSQL.)'}
          {' '}The app's database user can't change these; run the commands as the database machine's administrator.
        </p>
        <div className="lp-db-scroll" tabIndex={0} role="region" aria-label="PostgreSQL settings">
          <table className="lp-db-table">
            <thead>
              <tr><th scope="col">Setting</th><th scope="col">Now</th><th scope="col">Recommended</th><th scope="col">Takes effect</th><th scope="col">Why</th></tr>
            </thead>
            <tbody>
              {rec.postgres.map((p) => {
                const diff = p.current != null && p.current !== p.value;
                return (
                  <tr key={p.name} data-diff={diff || undefined}>
                    <th scope="row"><code>{p.name}</code></th>
                    <td><code>{p.current ?? '—'}</code></td>
                    <td><code>{p.value}</code>{diff && <span className="sr-only"> (differs)</span>}</td>
                    <td>{p.restart ? 'After a restart' : 'After a reload'}</td>
                    <td className="lp-db-why">{p.why}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        <div className="lp-db-code">
          <div className="lp-db-code-head"><h4 className="lp-db-h4" id={`${uid}-psql-h`}>On the database machine (PostgreSQL installed directly)</h4>
            <CopyButton targetId={`${uid}-psql`} label="Copy the commands for the database machine" /></div>
          <pre aria-labelledby={`${uid}-psql-h`} tabIndex={0}><code id={`${uid}-psql`}>{rec.commands.psql}</code></pre>
        </div>
        <div className="lp-db-code">
          <div className="lp-db-code-head"><h4 className="lp-db-h4" id={`${uid}-compose-h`}>Docker Compose (the postgres service)</h4>
            <CopyButton targetId={`${uid}-compose`} label="Copy the Docker Compose lines" /></div>
          <pre aria-labelledby={`${uid}-compose-h`} tabIndex={0}><code id={`${uid}-compose`}>{rec.commands.compose}</code></pre>
        </div>
      </fieldset>

      {error && <p className="lp-as-alert" role="alert">{error}</p>}
      <div className="lp-as-actions">
        <button type="submit" className="lp-as-btn lp-as-btn-primary" disabled={!dirty || saving}>
          <Save size={13} aria-hidden="true" /> {saving ? 'Saving…' : 'Save database settings'}
        </button>
        <button type="button" className="lp-as-btn" disabled={!dirty || saving} onClick={() => { setDraft(initial); setError(null); }}>
          <RotateCcw size={13} aria-hidden="true" /> Revert
        </button>
        {view.settings.meta.updated_at && (
          <span className="lp-as-hint">Last saved {fmtWhen(view.settings.meta.updated_at)}{view.settings.meta.updated_by ? ` by ${view.settings.meta.updated_by}` : ''}.</span>
        )}
      </div>
      <div ref={announcerRef} className="sr-only" aria-live="polite" />
      <p className="sr-only" role="status">{announce}</p>

      {confirmCleanup && (
        <ConfirmActionDialog
          title="Clean up old rows now?"
          message={savedAudit
            ? `Audit entries older than ${fmtDays(savedAudit)} and sign-in records that ended more than ${fmtDays(view.settings.retention.sessions_days)} ago are deleted. This can't be undone.`
            : `Sign-in records that ended more than ${fmtDays(view.settings.retention.sessions_days)} ago are deleted. The audit log is kept (set to keep forever).`}
          confirmLabel="Clean up"
          icon={FiTrash2}
          tone={savedAudit ? 'danger' : 'warning'}
          onConfirm={() => void runCleanup()}
          onCancel={() => setConfirmCleanup(false)}
        />
      )}
    </form>
  );
};

export default DatabaseSettings;
