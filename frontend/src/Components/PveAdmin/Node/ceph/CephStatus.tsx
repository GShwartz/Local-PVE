import { KeyValues, Pill, Section, UsageBar, fmtBytes } from '../../ui';
import { healthTone, healthWord, type CephStatus } from './cephApi';

/** Status tab: health with its checks, then monitors, managers, OSDs, placement groups, usage and I/O. */
const rate = (n: number) => `${fmtBytes(n)}/s`;

const CephStatusTab = ({ status }: { status: CephStatus }) => {
  const h = status.health;
  const pgClean = status.pg.states.filter((s) => s.state === 'active+clean').reduce((a, s) => a + s.count, 0);
  return (
    <div className="space-y-4">
      <Section
        title={<span className="flex items-center gap-2">Health <Pill tone={healthTone(h.status)}>{healthWord(h.status)}</Pill></span>}
        description={<code>{h.status}</code>}
      >
        {h.checks.length ? (
          <ul className="lp-pceph-checks">
            {h.checks.map((c) => (
              <li key={c.name}>
                <Pill tone={c.severity === 'HEALTH_ERR' ? 'red' : 'amber'}>{c.severity === 'HEALTH_ERR' ? 'Error' : 'Warning'}</Pill>
                <div className="min-w-0">
                  <p className="text-sm text-gray-900">{c.message}{c.muted && <span className="text-gray-500"> (muted)</span>}</p>
                  <p className="text-xs text-gray-500"><code>{c.name}</code></p>
                  {c.detail.length > 0 && (
                    <details className="lp-pceph-detail">
                      <summary>Details ({c.detail.length})</summary>
                      <ul>{c.detail.map((d, i) => <li key={i}>{d}</li>)}</ul>
                    </details>
                  )}
                </div>
              </li>
            ))}
          </ul>
        ) : <p className="text-sm text-gray-600">No health warnings.</p>}
      </Section>

      <div className="lp-pa-grid">
        <Section title="Monitors">
          <KeyValues items={[
            ['In quorum', `${status.mon.quorum.length} of ${status.mon.total}`],
            ['Monitors', status.mon.names.join(', ') || '—'],
          ]} />
        </Section>
        <Section title="Managers">
          <KeyValues items={[
            ['Active', status.mgr.active ?? <Pill tone="red">none</Pill>],
            ['Standby', status.mgr.standbys.join(', ') || 'none'],
          ]} />
        </Section>
        <Section title="OSDs">
          <KeyValues items={[
            ['Up', <span key="u">{status.osd.up} of {status.osd.total}{status.osd.up < status.osd.total && <> <Pill tone="red">{status.osd.total - status.osd.up} down</Pill></>}</span>],
            ['In', <span key="i">{status.osd.in} of {status.osd.total}{status.osd.in < status.osd.total && <> <Pill tone="amber">{status.osd.total - status.osd.in} out</Pill></>}</span>],
          ]} />
        </Section>
        <Section title="Placement groups">
          <KeyValues items={[
            ['Total', `${status.pg.total} in ${status.pg.pools} pool${status.pg.pools === 1 ? '' : 's'}`],
            ['Active + clean', `${pgClean} of ${status.pg.total}`],
          ]} />
          {status.pg.states.some((s) => s.state !== 'active+clean') && (
            <ul className="lp-pceph-pgstates" aria-label="Other placement group states">
              {status.pg.states.filter((s) => s.state !== 'active+clean').map((s) => (
                <li key={s.state}><code>{s.state}</code> <span className="tabular-nums">{s.count}</span></li>
              ))}
            </ul>
          )}
        </Section>
        <Section title="Usage">
          <UsageBar used={status.usage.used} total={status.usage.total} label="Ceph raw usage" />
          <p className="text-xs text-gray-500 mt-2">{status.pg.objects.toLocaleString()} objects · {fmtBytes(status.usage.avail)} free (raw)</p>
        </Section>
        <Section title="Client I/O">
          <KeyValues items={[
            ['Read', `${rate(status.io.read_bps)} · ${Math.round(status.io.read_ops)} op/s`],
            ['Write', `${rate(status.io.write_bps)} · ${Math.round(status.io.write_ops)} op/s`],
          ]} />
        </Section>
      </div>
    </div>
  );
};

export default CephStatusTab;
