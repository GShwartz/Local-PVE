import { useLayoutEffect, useRef, useState } from 'react';
import api from '../../../../api';
import { errorText, usePveQuery } from '../../pveAdminApi';
import { Btn, LoadError, Loading, RefreshButton, Section } from '../../ui';
import { cephPath } from './cephApi';
import type { LogLine } from '../tasks/tasksApi';

/** ceph.conf (read-only) and the Ceph cluster log (newest lines; more on request). */
export const CephConfigTab = ({ node }: { node: string }) => {
  const q = usePveQuery<{ raw: string }>(['ceph', node, 'config'], cephPath(node, '/config'));
  return (
    <Section title="Configuration" description={<><code>/etc/pve/ceph.conf</code>, shared by every node in the cluster.</>}
             actions={<RefreshButton onClick={() => void q.refetch()} busy={q.isFetching} />}>
      {q.isLoading ? <Loading /> : q.isError ? <LoadError error={q.error} what="ceph.conf" privilege="Sys.Audit" /> : (
        <pre className="lp-pa-log" tabIndex={0} aria-label="ceph.conf">{q.data?.raw || '(empty)'}</pre>
      )}
    </Section>
  );
};

const PAGE = 300;

export const CephLogTab = ({ node }: { node: string }) => {
  const q = usePveQuery<{ lines: LogLine[]; start: number; total: number | null }>(['ceph', node, 'log'], cephPath(node, '/log'),
    { params: { limit: PAGE }, refetchInterval: 10_000 });
  const [earlier, setEarlier] = useState<LogLine[]>([]);
  const [earlierStart, setEarlierStart] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');
  const ref = useRef<HTMLPreElement>(null);
  const atBottom = useRef(true);
  const first = earlierStart ?? q.data?.start ?? 0;
  // Earlier chunks + the refreshed tail, one line per number.
  const byN = new Map<number, LogLine>();
  for (const l of [...earlier, ...(q.data?.lines ?? [])]) byN.set(l.n, l);
  const lines = [...byN.values()].sort((a, b) => a.n - b.n);

  useLayoutEffect(() => {
    const el = ref.current;
    if (el && atBottom.current) el.scrollTop = el.scrollHeight;
  }, [q.data]);

  const loadEarlier = async () => {
    if (first <= 0) return;
    setBusy(true);
    setErr('');
    const from = Math.max(0, first - PAGE);
    try {
      const { data } = await api.get<{ lines: LogLine[] }>(cephPath(node, '/log'), { params: { start: from, limit: first - from } });
      setEarlier((cur) => [...data.lines, ...cur]);
      setEarlierStart(from);
      atBottom.current = false;
    } catch (e) {
      setErr(errorText(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Section title="Cluster log" description="Ceph's own log (the newest lines, refreshed every 10 s)."
             actions={(
               <>
                 {first > 0 && <Btn size="sm" onClick={loadEarlier} busy={busy}>Show earlier lines</Btn>}
                 <RefreshButton onClick={() => void q.refetch()} busy={q.isFetching} />
               </>
             )}>
      {err && <p role="alert" className="text-sm text-red-700 mb-2">Couldn't load earlier lines: {err}</p>}
      {q.isLoading ? <Loading /> : q.isError ? <LoadError error={q.error} what="the Ceph log" privilege="Sys.Syslog" /> : (
        <pre ref={ref} className="lp-pa-log lp-pceph-log" tabIndex={0} aria-label="Ceph cluster log"
             onScroll={() => { const el = ref.current; if (el) atBottom.current = el.scrollHeight - el.scrollTop - el.clientHeight < 24; }}>
          {lines.length ? lines.map((l) => l.t).join('\n') : '(empty)'}
        </pre>
      )}
    </Section>
  );
};
