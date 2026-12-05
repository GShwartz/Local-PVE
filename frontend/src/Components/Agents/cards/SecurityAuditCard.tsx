import type { ReactNode } from 'react';
import { ShieldCheck } from 'lucide-react';
import { useAgentJob, jobStateError } from '../useAgentJob';
import { CardButton, CardHead, ErrorNote, OfflineNote, Spinner, type AgentCardProps } from './common';

interface Audit {
  os?: { name?: string; version?: string; build?: string; uptime_hours?: number };
  patch?: { last_hotfix?: string; installed_on?: string } | null;
  firewall?: { name: string; enabled: boolean }[];
  rdp?: { enabled: boolean | null; nla: boolean | null };
  defender?: { antivirus_enabled: boolean; realtime: boolean; signature_age_days: number; tamper_protection: boolean } | null;
  bitlocker?: { mount: string; protection: string; encryption: string }[] | null;
  local_admins?: string[];
  secure_boot?: boolean | null;
  listening_ports?: { port: number; address: string; process: string | null }[];
  pending_reboot?: { pending: boolean; reasons: string[] };
}

const Row = ({ label, value, tone }: { label: string; value: ReactNode; tone?: 'ok' | 'warn' | 'bad' }) => (
  <div className="flex items-start gap-2 py-1 border-b border-gray-100 last:border-0">
    <span className="text-xs text-gray-500 w-32 shrink-0">{label}</span>
    <span className={`text-sm ${tone === 'ok' ? 'text-emerald-700' : tone === 'warn' ? 'text-amber-700' : tone === 'bad' ? 'text-red-700' : 'text-gray-800'}`}>{value}</span>
  </div>
);

/*
 * Security audit (info.txt): a read-only report — patch level, firewall, RDP/NLA, Defender, BitLocker, local admins,
 * listening ports, pending reboot. security.audit; Windows; admin only.
 */
const SecurityAuditCard = ({ agent, isAdmin }: AgentCardProps) => {
  const job = useAgentJob<Audit>(agent.id);
  const { state, running } = job;
  const titleId = `ag-audit-${agent.id}`;
  const can = isAdmin && agent.online;
  const a = state.result;
  const err = jobStateError(state);
  const yn = (v: boolean | null | undefined) => v == null ? 'unknown' : v ? 'yes' : 'no';

  return (
    <section aria-labelledby={titleId} className="w-full text-left">
      <CardHead id={titleId} title="Security audit">
        <CardButton onClick={() => void job.start('security.audit', {})} disabled={!can || running} busy={running}>
          <ShieldCheck size={13} aria-hidden="true" /> {running ? 'Auditing…' : 'Run audit'}
        </CardButton>
      </CardHead>
      {!agent.online && <div className="mb-3"><OfflineNote what="The audit" /></div>}
      {running && <p className="flex items-center gap-2 text-sm text-gray-600" role="status"><Spinner /> Gathering system state…</p>}
      {err && <ErrorNote>{err}</ErrorNote>}

      {a && !running && (
        <div className="grid gap-x-6 md:grid-cols-2">
          <div>
            <Row label="OS" value={`${a.os?.name ?? '?'} (build ${a.os?.build ?? '?'})`} />
            <Row label="Uptime" value={a.os?.uptime_hours != null ? `${a.os.uptime_hours} h` : 'unknown'} />
            <Row label="Last hotfix" value={a.patch ? `${a.patch.last_hotfix} (${a.patch.installed_on?.split(' ')[0] ?? ''})` : 'unknown'} />
            <Row label="Pending reboot" value={a.pending_reboot?.pending ? a.pending_reboot.reasons.join(', ') || 'yes' : 'no'}
              tone={a.pending_reboot?.pending ? 'warn' : 'ok'} />
            <Row label="Firewall" value={(a.firewall ?? []).map((f) => `${f.name}: ${f.enabled ? 'on' : 'off'}`).join(' · ') || 'unknown'}
              tone={(a.firewall ?? []).every((f) => f.enabled) ? 'ok' : 'bad'} />
            <Row label="RDP" value={`${yn(a.rdp?.enabled)}${a.rdp?.enabled ? ` (NLA ${yn(a.rdp?.nla)})` : ''}`}
              tone={a.rdp?.enabled ? (a.rdp?.nla ? 'warn' : 'bad') : 'ok'} />
          </div>
          <div>
            <Row label="Defender AV" value={a.defender ? `${yn(a.defender.antivirus_enabled)}, realtime ${yn(a.defender.realtime)}` : 'unknown'}
              tone={a.defender?.realtime ? 'ok' : 'warn'} />
            <Row label="BitLocker" value={a.bitlocker?.length ? a.bitlocker.map((b) => `${b.mount} ${b.protection}`).join(' · ') : 'none / unknown'}
              tone={a.bitlocker?.some((b) => b.protection === 'On') ? 'ok' : 'warn'} />
            <Row label="Secure Boot" value={yn(a.secure_boot)} tone={a.secure_boot ? 'ok' : a.secure_boot === false ? 'warn' : undefined} />
            <Row label="Local admins" value={(a.local_admins ?? []).join(', ') || 'unknown'} tone={(a.local_admins?.length ?? 0) > 2 ? 'warn' : undefined} />
            <Row label="Listening ports" value={`${a.listening_ports?.length ?? 0} (${(a.listening_ports ?? []).slice(0, 6).map((p) => p.port).join(', ')}${(a.listening_ports?.length ?? 0) > 6 ? '…' : ''})`} />
          </div>
        </div>
      )}
      {!a && !running && !err && <p className="text-sm text-gray-500">Run a read-only security report for this machine.</p>}
    </section>
  );
};

export default SecurityAuditCard;
