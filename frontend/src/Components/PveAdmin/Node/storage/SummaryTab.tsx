import { useId, useMemo, useState, type PointerEvent } from 'react';
import { KeyValues, LoadError, Loading, Pill, Section, UsageBar, fmtBytes, fmtPercent } from '../../ui';
import { STORAGE_TYPE, useRrd, type RrdPoint, type StorageSummary } from './storageApi';

/*
 * Summary tab: what the storage is (type, path or volume group, content types, flags), how full it is, and a
 * usage-over-time chart from the node's RRD data (one series, so no legend: the heading names it). The chart has a
 * crosshair + tooltip on hover and a table view for keyboard and screen-reader users.
 */
const CONTENT_LABEL: Record<string, string> = {
  backup: 'Backups', images: 'VM disks', rootdir: 'CT volumes', iso: 'ISO images', vztmpl: 'CT templates',
  import: 'Import', snippets: 'Snippets',
};
const CONFIG_LABEL: Record<string, string> = {
  path: 'Path', vgname: 'Volume group', thinpool: 'Thin pool', pool: 'Pool', server: 'Server', export: 'Export',
  share: 'Share', datastore: 'Datastore', nodes: 'Nodes', is_mountpoint: 'Is a mount point', mountpoint: 'Mount point',
  'prune-backups': 'Backup retention', 'max-protected-backups': 'Max. protected backups', monhost: 'Monitors',
};
const TIMEFRAMES = [['hour', 'Hour'], ['day', 'Day'], ['week', 'Week'], ['month', 'Month'], ['year', 'Year']] as const;

const SummaryTab = ({ node, summary: s }: { node: string; summary: StorageSummary }) => {
  const cfg = s.config ?? {};
  const items: [string, React.ReactNode][] = [
    ['Type', STORAGE_TYPE[s.type ?? ''] ?? s.type ?? '—'],
    ...Object.entries(cfg).filter(([k]) => CONFIG_LABEL[k]).map(([k, v]) => [CONFIG_LABEL[k], String(v)] as [string, React.ReactNode]),
    ['Content', s.content.length ? (
      <span className="lp-pst-pills">{s.content.map((c) => <Pill key={c}>{CONTENT_LABEL[c] ?? c}</Pill>)}</span>
    ) : 'None'],
    ['State', (
      <span className="lp-pst-pills">
        <Pill tone={s.enabled ? 'green' : 'amber'}>{s.enabled ? 'Enabled' : 'Disabled'}</Pill>
        <Pill tone={s.active ? 'green' : 'red'}>{s.active ? 'Active' : 'Not active'}</Pill>
        <Pill tone={s.shared ? 'blue' : 'gray'}>{s.shared ? 'Shared' : 'Local to the node'}</Pill>
      </span>
    )],
    ['Available', fmtBytes(s.avail)],
  ];
  return (
    <div className="lp-pst-stack">
      <div className="lp-pst-usage">
        <h3 className="text-sm font-semibold text-gray-900">Usage</h3>
        <UsageBar used={s.used} total={s.total} label={`Usage of ${s.storage}`} />
      </div>
      <KeyValues items={items} />
      {!s.config && (
        <p className="text-xs text-gray-500">The storage's configuration (path, volume group…) needs <code>Datastore.Allocate</code> to read.</p>
      )}
      <UsageHistory node={node} storage={s.storage} />
    </div>
  );
};

// ── Usage over time ─────────────────────────────────────────────────────────
const fmtWhen = (t: number, tf: string) => new Date(t * 1000).toLocaleString(undefined,
  tf === 'hour' || tf === 'day' ? { timeStyle: 'short' } : tf === 'year' ? { dateStyle: 'medium' } : { month: 'short', day: 'numeric', hour: 'numeric' });

const UsageHistory = ({ node, storage }: { node: string; storage: string }) => {
  const [tf, setTf] = useState<string>('day');
  const q = useRrd(node, storage, tf);
  const selId = useId();
  return (
    <Section
      title="Usage over time"
      description="Used space as the node recorded it (average per interval)."
      actions={(
        <label className="lp-pst-inline" htmlFor={selId}>
          <span>Time frame</span>
          <select id={selId} className="lp-pa-input" value={tf} onChange={(e) => setTf(e.target.value)}>
            {TIMEFRAMES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
          </select>
        </label>
      )}
    >
      {q.error ? <LoadError error={q.error} what="the usage history" privilege="Datastore.Audit" path={`/storage/${storage}`} />
        : q.isLoading ? <Loading /> : <UsageChart points={q.data ?? []} tf={tf} storage={storage} />}
    </Section>
  );
};

const UsageChart = ({ points, tf, storage }: { points: RrdPoint[]; tf: string; storage: string }) => {
  const [hover, setHover] = useState<number | null>(null);
  const geo = useMemo(() => {
    if (points.length < 2) return null;
    const t0 = points[0].time, t1 = points[points.length - 1].time;
    const max = Math.max(...points.map((p) => Math.max(p.total, p.used))) || 1;
    const x = (t: number) => ((t - t0) / (t1 - t0 || 1)) * 100;
    const y = (v: number) => 100 - (v / max) * 100;
    const line = points.map((p, i) => `${i ? 'L' : 'M'}${x(p.time).toFixed(3)},${y(p.used).toFixed(3)}`).join(' ');
    return { t0, t1, max, x, y, line, area: `${line} L100,100 L0,100 Z` };
  }, [points]);

  if (!geo) return <p className="text-sm text-gray-500">Not enough data for this time frame yet.</p>;
  const onMove = (e: PointerEvent<HTMLDivElement>) => {
    const r = e.currentTarget.getBoundingClientRect();
    const f = Math.min(1, Math.max(0, (e.clientX - r.left) / r.width));
    const t = geo.t0 + f * (geo.t1 - geo.t0);
    let best = 0;
    points.forEach((p, i) => { if (Math.abs(p.time - t) < Math.abs(points[best].time - t)) best = i; });
    setHover(best);
  };
  const hp = hover != null ? points[hover] : null;
  const last = points[points.length - 1];

  return (
    <figure className="lp-pst-chart">
      <figcaption className="sr-only">Used space of {storage} over the last {tf}; latest {fmtBytes(last.used)} of {fmtBytes(last.total)}.</figcaption>
      <div className="lp-pst-chart-grid">
        <div className="lp-pst-yaxis" aria-hidden="true">
          <span>{fmtBytes(geo.max, 0)}</span>
          <span>{fmtBytes(geo.max / 2, 0)}</span>
          <span>0</span>
        </div>
        <div className="lp-pst-plot" onPointerMove={onMove} onPointerLeave={() => setHover(null)} aria-hidden="true">
          <svg viewBox="0 0 100 100" preserveAspectRatio="none">
            {[25, 50, 75].map((g) => <line key={g} x1="0" x2="100" y1={g} y2={g} className="lp-pst-gridline" />)}
            <path d={geo.area} className="lp-pst-area" />
            <path d={geo.line} className="lp-pst-line" />
            {hp && <line x1={geo.x(hp.time)} x2={geo.x(hp.time)} y1="0" y2="100" className="lp-pst-cross" />}
          </svg>
          {hp && (
            <>
              <span className="lp-pst-dot" style={{ left: `${geo.x(hp.time)}%`, top: `${geo.y(hp.used)}%` }} />
              <div className={`lp-pst-tip ${geo.x(hp.time) > 60 ? 'lp-pst-tip-left' : ''}`} style={{ left: `${geo.x(hp.time)}%` }}>
                <strong>{fmtWhen(hp.time, tf)}</strong>
                <span>{fmtBytes(hp.used)} of {fmtBytes(hp.total)} ({fmtPercent(hp.total ? hp.used / hp.total : null)})</span>
              </div>
            </>
          )}
        </div>
        <div className="lp-pst-xaxis" aria-hidden="true">
          <span>{fmtWhen(geo.t0, tf)}</span>
          <span>{fmtWhen(geo.t1, tf)}</span>
        </div>
      </div>
      <details className="lp-pst-details">
        <summary>Show as a table</summary>
        <div className="lp-pst-table-scroll">
          <table className="w-full text-xs">
            <caption className="sr-only">Used space of {storage} over time</caption>
            <thead><tr><th scope="col">Time</th><th scope="col" className="text-right">Used</th><th scope="col" className="text-right">Total</th></tr></thead>
            <tbody>
              {points.map((p) => (
                <tr key={p.time}>
                  <th scope="row">{new Date(p.time * 1000).toLocaleString()}</th>
                  <td className="text-right tabular-nums">{fmtBytes(p.used)}</td>
                  <td className="text-right tabular-nums">{fmtBytes(p.total)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
    </figure>
  );
};

export default SummaryTab;
