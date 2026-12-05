import { Radar } from 'lucide-react';
import { useAgentJob, jobStateError } from '../useAgentJob';
import {
  CardButton, CardHead, ErrorNote, HelpList, HelpP, OfflineNote, Spinner, type AgentCardProps,
} from './common';

interface Device { ip: string; mac: string | null; reachable: boolean; hostname: string | null; is_self: boolean }
interface ScanResult { subnet: string | null; self_ip: string | null; scanned: number; count: number; devices: Device[] }

/*
 * Network device scan (info.txt): ping the agent's local /24 and read the ARP table → IP + MAC per device.
 * net.scan takes a few seconds; the button follows the job. Admin only.
 */
const NetworkScanCard = ({ agent, isAdmin }: AgentCardProps) => {
  const job = useAgentJob<ScanResult>(agent.id);
  const { state, running } = job;
  const titleId = `ag-net-${agent.id}`;
  const can = isAdmin && agent.online;
  const r = state.result;
  const devices = r?.devices ?? [];
  const err = jobStateError(state);

  return (
    <section aria-labelledby={titleId} className="w-full text-left">
      <CardHead id={titleId} title="Network scan"
        help={<>
          <HelpP>Lists the devices on this machine's local network with their IP and MAC addresses (<code>net.scan</code>).</HelpP>
          <HelpList items={[
            "The agent pings every address of its own /24 subnet and reads the machine's ARP table. It takes a few seconds.",
            'Green dot: answered the ping. Grey: known only from the ARP table (it may block ping).',
            'Host names come from reverse DNS when that is on in Settings → Agents.',
            'The pings come from this machine; network monitoring may notice the sweep. Nothing is changed.',
          ]} />
        </>}
        badge={r && <span className="text-xs text-gray-500">{r.count ?? devices.length} on {r.subnet ?? '?'}</span>}>
        <CardButton onClick={() => void job.start('net.scan', {}) /* resolve_names: Settings → Agents (backend default) */} disabled={!can || running} busy={running}
          title="Ping the machine's local subnet and list the devices found">
          <Radar size={13} aria-hidden="true" /> {running ? 'Scanning…' : 'Scan'}
        </CardButton>
      </CardHead>
      {!agent.online && <div className="mb-3"><OfflineNote what="The scan" /></div>}
      {running && <p className="flex items-center gap-2 text-sm text-gray-600" role="status"><Spinner /> Pinging the subnet…</p>}
      {err && <ErrorNote>{err}</ErrorNote>}

      {r && !running && (
        <div className="border border-gray-200 rounded-lg overflow-hidden">
          <table className="w-full text-sm text-left">
            <thead className="text-xs text-gray-500 bg-gray-50">
              <tr><th className="text-left px-3 py-1.5">IP</th><th className="text-left px-2 py-1.5">MAC</th><th className="text-left px-2 py-1.5">Hostname</th><th className="px-2 py-1.5"></th></tr>
            </thead>
            <tbody className="divide-y divide-gray-100">
              {devices.length === 0 && <tr><td colSpan={4} className="px-3 py-2 text-gray-500">No devices found.</td></tr>}
              {devices.map((d) => (
                <tr key={d.ip} className="hover:bg-gray-50">
                  <td className="text-left px-3 py-1 font-mono text-xs">{d.ip}{d.is_self && <span className="ml-1 text-[10px] text-blue-600">(this agent)</span>}</td>
                  <td className="text-left px-2 py-1 font-mono text-xs text-gray-600">{d.mac ?? '—'}</td>
                  <td className="text-left px-2 py-1 text-xs text-gray-600 truncate max-w-[14rem]" title={d.hostname ?? ''}>{d.hostname ?? ''}</td>
                  <td className="px-2 py-1 text-right">
                    <span className={`inline-block w-2 h-2 rounded-full ${d.reachable ? 'bg-emerald-500' : 'bg-gray-300'}`} title={d.reachable ? 'Responded to ping' : 'From the ARP cache only'} aria-label={d.reachable ? 'reachable' : 'not reachable'} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {!r && !running && !err && <p className="text-sm text-gray-500">Scan the agent's local subnet to list devices and their MAC addresses.</p>}
    </section>
  );
};

export default NetworkScanCard;
