import { useQuery } from '@tanstack/react-query';
import { agentKey, fetchAgent, type SysinfoResult } from '../agentsApi';
import { formatBytes, formatDateTime, formatDuration, osLabel, secondsSince } from '../agentUtils';
import {
  CardHead, ErrorNote, HelpList, HelpP, InfoLine, Loading, ReloadButton, readError, useAgentRead, type AgentCardProps,
} from './common';

const Meter = ({ percent, label }: { percent: number; label: string }) => {
  const p = Math.max(0, Math.min(100, percent));
  return (
    <span className="flex items-center gap-2 min-w-0">
      <meter className="lp-ag-meter" min={0} max={100} low={70} high={90} optimum={0} value={p} aria-label={label} />
      <span className="tabular-nums text-xs text-gray-600 shrink-0">{p.toFixed(0)}%</span>
    </span>
  );
};

/*
 * System info: live `sysinfo` (a status read: every role) while the agent is online; otherwise (offline) what
 * the agent last reported in its hello (GET /agents/{id}).
 */
const SystemInfoCard = ({ agent, canAct, canRead = canAct }: AgentCardProps) => {
  const live = canRead && agent.online && agent.capabilities.includes('sysinfo');
  const sys = useAgentRead<SysinfoResult>(agent, 'sysinfo', live, { waitS: 15 });
  const detail = useQuery({ queryKey: agentKey(agent.id), queryFn: () => fetchAgent(agent.id), staleTime: 30_000 });
  const hello = detail.data?.info ?? null;
  const s = sys.data;
  const titleId = `ag-sys-${agent.id}`;

  const bootIso = s?.boot_time ?? agent.boot_time ?? hello?.boot_time ?? null;
  const uptime = s?.uptime_s ?? (agent.online ? secondsSince(bootIso) : null);
  const ips = s?.ips ?? agent.ips ?? hello?.ips ?? [];
  const macs = s?.macs ?? agent.macs ?? hello?.macs ?? [];
  const users = s?.users?.map((u) => u.name) ?? hello?.users ?? (agent.current_user ? [agent.current_user] : []);

  return (
    <section aria-labelledby={titleId} className="w-full text-left">
      <CardHead id={titleId} title="System info"
        help={<>
          <HelpP>Hostname, OS, CPU and memory load, disks, boot time, signed-in users, IP and MAC addresses of this machine.</HelpP>
          <HelpList items={[
            <>Admins get a live reading (the agent's <code>sysinfo</code> action) while the agent is online; ↻ reads it again.</>,
            'Other roles, or an offline agent, see what the agent reported when it last connected ("Last reported").',
            'Read-only: nothing changes on the machine.',
          ]} />
        </>}
        badge={!s && <span className="text-xs text-gray-500">{live ? '' : 'Last reported'}</span>}>
        {live && (
          <ReloadButton label="Reload system info" onClick={() => sys.refetch()} spinning={sys.isFetching} disabled={sys.isFetching} />
        )}
      </CardHead>

      {live && sys.isLoading && <Loading>Asking the agent…</Loading>}
      {live && sys.error && <ErrorNote>Couldn't read system info: {readError(sys.error)}</ErrorNote>}

      <dl className="lp-ag-info mt-2">
        <InfoLine label="Hostname">{s?.hostname ?? agent.hostname ?? '—'}{hello?.fqdn && hello.fqdn !== agent.hostname ? <span className="text-gray-500"> ({hello.fqdn})</span> : null}</InfoLine>
        <InfoLine label="OS">{s?.os_name ?? osLabel(agent)} <span className="text-gray-500">{s?.os_version ?? agent.os_version}</span></InfoLine>
        {s?.kernel && <InfoLine label="Kernel">{s.kernel}</InfoLine>}
        {s?.arch && <InfoLine label="Architecture">{s.arch}</InfoLine>}
        {s?.cpu && (
          <InfoLine label="CPU">
            <span className="block">{s.cpu.model ?? '—'}</span>
            <span className="text-xs text-gray-500">{s.cpu.cores ?? '?'} cores, {s.cpu.threads ?? '?'} threads</span>
            {s.cpu.percent != null && <Meter percent={s.cpu.percent} label="CPU load" />}
          </InfoLine>
        )}
        {s?.memory && (
          <InfoLine label="Memory">
            <span className="text-xs text-gray-600">{formatBytes(s.memory.used)} of {formatBytes(s.memory.total)}</span>
            <Meter percent={s.memory.percent} label="Memory used" />
          </InfoLine>
        )}
        <InfoLine label="Booted">{formatDateTime(bootIso)}{uptime != null && <span className="text-gray-500"> (up {formatDuration(uptime)})</span>}</InfoLine>
        <InfoLine label="Users">{users.length ? users.join(', ') : <span className="text-gray-500">No one signed in</span>}</InfoLine>
        <InfoLine label="IPs"><span className="font-mono text-xs">{ips.length ? ips.join(', ') : '—'}</span></InfoLine>
        <InfoLine label="MACs"><span className="font-mono text-xs">{macs.length ? macs.join(', ') : '—'}</span></InfoLine>
      </dl>

      {s?.disks && s.disks.length > 0 && (
        <div className="mt-3">
          <h6 className="text-xs font-semibold uppercase tracking-wide text-gray-500 mb-1">Disks</h6>
          <ul className="space-y-1.5">
            {s.disks.map((d) => (
              <li key={d.mount} className="text-sm">
                <div className="flex justify-between gap-2">
                  <span className="font-mono text-xs truncate" title={d.mount}>{d.mount}{d.fs ? <span className="text-gray-500"> ({d.fs})</span> : null}</span>
                  <span className="text-xs text-gray-600 shrink-0">{formatBytes(d.used)} / {formatBytes(d.total)}</span>
                </div>
                <Meter percent={d.percent} label={`${d.mount} used`} />
              </li>
            ))}
          </ul>
        </div>
      )}

      {s?.raw && (
        <details className="mt-3">
          <summary className="cursor-pointer text-xs font-semibold text-blue-700">systeminfo output</summary>
          <pre className="lp-ag-term mt-2 max-h-72">{s.raw}</pre>
        </details>
      )}
    </section>
  );
};

export default SystemInfoCard;
