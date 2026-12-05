import type { ReactNode } from 'react';
import { ShieldCheck } from 'lucide-react';
import { useAgentJob, jobStateError } from '../useAgentJob';
import {
  CardButton, CardHead, ErrorNote, HelpList, HelpP, OfflineNote, Spinner, type AgentCardProps,
} from './common';

interface Audit {
  os?: { name?: string; version?: string; build?: string; uptime_hours?: number };
  patch?: { last_hotfix?: string | null; installed_on?: string | null; security_data?: { name: string; installed_on: string | null } } | null;
  firewall?: { name: string; enabled: boolean }[] | null;
  rdp?: { enabled: boolean | null; nla: boolean | null } | null;
  defender?: { antivirus_enabled: boolean; realtime: boolean; signature_age_days: number; tamper_protection: boolean } | null;
  bitlocker?: { mount: string; protection: string; encryption: string }[] | null;
  local_admins?: string[] | null;
  secure_boot?: boolean | null;
  listening_ports?: { port: number; address: string; process: string | null }[] | null;
  /** null: the agent can't tell (always on macOS). */
  pending_reboot?: { pending: boolean; reasons: string[] } | null;
  // macOS (agent 2.7.0, docs/AGENTS_DESIGN.md §15.2); every section is null when its tool failed.
  platform?: 'macos';
  filevault?: { enabled: boolean | null; status: string | null } | null;
  gatekeeper?: boolean | null;
  sip?: { enabled: boolean | null; status: string | null } | null;
  /** Software Update settings; a null value = not set (macOS default: on, except installing macOS updates). */
  auto_updates?: Partial<Record<AutoUpdateKey, boolean | null>> | null;
  xprotect?: { version: string | null } | null;
  remote_login?: boolean | null;
  screen_sharing?: boolean | null;
  firewall_detail?: { block_all: boolean; stealth: boolean | null; allow_signed: boolean | null; allow_signed_downloaded: boolean | null } | null;
}

type AutoUpdateKey = 'check' | 'download' | 'install_macos_updates' | 'install_security_responses'
  | 'install_system_data_files' | 'install_app_store_updates';
const AUTO_UPDATE_LABEL: Record<AutoUpdateKey, string> = {
  check: 'check',
  download: 'download',
  install_security_responses: 'security responses',
  install_system_data_files: 'system data files',
  install_macos_updates: 'macOS updates',
  install_app_store_updates: 'App Store apps',
};
/** What macOS does when the setting is missing. */
const AUTO_UPDATE_DEFAULT: Record<AutoUpdateKey, boolean> = {
  check: true, download: true, install_security_responses: true, install_system_data_files: true,
  install_macos_updates: false, install_app_store_updates: true,
};

const yn = (v: boolean | null | undefined) => v == null ? 'unknown' : v ? 'yes' : 'no';
const onOff = (v: boolean | null | undefined) => v == null ? 'unknown' : v ? 'on' : 'off';
const day = (iso: string | null | undefined) => (iso ? iso.split(/[T ]/)[0] : '');
const ports = (a: Audit) => {
  const list = a.listening_ports ?? [];
  return `${list.length} (${list.slice(0, 6).map((p) => p.port).join(', ')}${list.length > 6 ? '…' : ''})`;
};

/** The macOS rows: FileVault, Gatekeeper, SIP, automatic updates, XProtect, Remote Login, Screen Sharing, firewall. */
const MacReport = ({ a }: { a: Audit }) => {
  const fw = a.firewall?.[0];
  const fd = a.firewall_detail;
  const au = a.auto_updates;
  const auKeys = Object.keys(AUTO_UPDATE_LABEL) as AutoUpdateKey[];
  const auEffective = (k: AutoUpdateKey) => au?.[k] ?? AUTO_UPDATE_DEFAULT[k];
  const auOff = auKeys.filter((k) => k !== 'install_macos_updates' && !auEffective(k));
  return (
    <div className="grid gap-x-6 md:grid-cols-2">
      <div>
        <Row label="OS" value={`${a.os?.name ?? '?'}${a.os?.version ? ` ${a.os.version}` : ''} (build ${a.os?.build ?? '?'})`} />
        <Row label="Uptime" value={a.os?.uptime_hours != null ? `${a.os.uptime_hours} h` : 'unknown'} />
        <Row label="Last update" value={a.patch?.last_hotfix ? `${a.patch.last_hotfix} (${day(a.patch.installed_on)})` : 'unknown'} />
        <Row label="Security data" value={a.patch?.security_data ? `${a.patch.security_data.name} (${day(a.patch.security_data.installed_on)})` : 'unknown'} />
        <Row label="XProtect" value={a.xprotect?.version ? `version ${a.xprotect.version}` : 'unknown'} />
        <Row label="Pending reboot" value="unknown" />
        <Row label="Firewall"
          value={fw ? `${onOff(fw.enabled)}${fd ? `${fd.block_all ? ', blocks all incoming' : ''}${fd.stealth ? ', stealth mode' : ''}` : ''}` : 'unknown'}
          tone={fw == null ? undefined : fw.enabled ? 'ok' : 'bad'} />
        {fd && (fd.allow_signed != null || fd.allow_signed_downloaded != null) && (
          <Row label="Signed apps allowed" value={`built-in ${yn(fd.allow_signed)}, downloaded ${yn(fd.allow_signed_downloaded)}`} />
        )}
      </div>
      <div>
        <Row label="FileVault" value={a.filevault?.status ?? onOff(a.filevault?.enabled)}
          tone={a.filevault?.enabled == null ? undefined : a.filevault.enabled ? 'ok' : 'bad'} />
        <Row label="Gatekeeper" value={a.gatekeeper == null ? 'unknown' : a.gatekeeper ? 'on (assessments enabled)' : 'off'}
          tone={a.gatekeeper == null ? undefined : a.gatekeeper ? 'ok' : 'bad'} />
        <Row label="SIP" value={a.sip?.status ?? onOff(a.sip?.enabled)}
          tone={a.sip?.enabled == null ? undefined : a.sip.enabled ? 'ok' : 'bad'} />
        <Row label="Automatic updates"
          value={au == null ? 'unknown' : auKeys.map((k) => `${AUTO_UPDATE_LABEL[k]} ${au[k] == null ? `${onOff(AUTO_UPDATE_DEFAULT[k])} (default)` : onOff(au[k])}`).join(' · ')}
          tone={au == null ? undefined : auOff.length ? 'warn' : 'ok'} />
        <Row label="Remote Login (SSH)" value={onOff(a.remote_login)} tone={a.remote_login ? 'warn' : a.remote_login === false ? 'ok' : undefined} />
        <Row label="Screen Sharing" value={onOff(a.screen_sharing)} tone={a.screen_sharing ? 'warn' : a.screen_sharing === false ? 'ok' : undefined} />
        <Row label="Local admins" value={(a.local_admins ?? []).join(', ') || 'unknown'} tone={(a.local_admins?.length ?? 0) > 2 ? 'warn' : undefined} />
        <Row label="Listening ports" value={ports(a)} />
      </div>
    </div>
  );
};

const Row = ({ label, value, tone }: { label: string; value: ReactNode; tone?: 'ok' | 'warn' | 'bad' }) => (
  <div className="flex items-start gap-2 py-1 border-b border-gray-100 last:border-0">
    <span className="text-xs text-gray-500 w-32 shrink-0">{label}</span>
    <span className={`text-sm ${tone === 'ok' ? 'text-emerald-700' : tone === 'warn' ? 'text-amber-700' : tone === 'bad' ? 'text-red-700' : 'text-gray-800'}`}>{value}</span>
  </div>
);

/*
 * Security audit (info.txt): a read-only report — patch level, firewall, RDP/NLA, Defender, BitLocker, local admins,
 * listening ports, pending reboot. security.audit; Windows and macOS (FileVault, Gatekeeper, SIP, automatic updates,
 * XProtect, Remote Login, Screen Sharing, application firewall); admin only.
 */
const SecurityAuditCard = ({ agent, isAdmin }: AgentCardProps) => {
  const job = useAgentJob<Audit>(agent.id);
  const { state, running } = job;
  const titleId = `ag-audit-${agent.id}`;
  const can = isAdmin && agent.online;
  const a = state.result;
  const err = jobStateError(state);
  const mac = agent.os === 'macos';

  return (
    <section aria-labelledby={titleId} className="w-full text-left">
      <CardHead id={titleId} title="Security audit"
        help={mac ? <>
          <HelpP>A read-only security report for this Mac (<code>security.audit</code>): macOS version and uptime, last Apple update and security data (XProtect), the application firewall, FileVault, Gatekeeper, System Integrity Protection, automatic update settings, Remote Login (SSH), Screen Sharing, administrators and listening ports.</HelpP>
          <HelpList items={[
            <>It reads the state as root with Apple's own tools (<code>fdesetup</code>, <code>spctl</code>, <code>csrutil</code>, <code>socketfilterfw</code>, <code>dscl</code>) and changes nothing.</>,
            '"(default)" under automatic updates means the setting isn\u2019t set, so macOS uses its default. "unknown" means a tool gave no answer; macOS has no pending-restart flag.',
            'Green looks fine, amber is worth a look, red is a risk (for example FileVault or the firewall off).',
          ]} />
        </> : <>
          <HelpP>A read-only security report for this machine (<code>security.audit</code>): OS build and uptime, last update, pending restart, firewall profiles, Remote Desktop and NLA, Defender, BitLocker, Secure Boot, local administrators and listening ports.</HelpP>
          <HelpList items={[
            'It runs a PowerShell report as SYSTEM and changes nothing.',
            'Green looks fine, amber is worth a look, red is a risk (for example a firewall profile off, or Remote Desktop without NLA).',
          ]} />
        </>}>
        <CardButton onClick={() => void job.start('security.audit', {})} disabled={!can || running} busy={running}
          title="Gather the report now (read-only)">
          <ShieldCheck size={13} aria-hidden="true" /> {running ? 'Auditing…' : 'Run audit'}
        </CardButton>
      </CardHead>
      {!agent.online && <div className="mb-3"><OfflineNote what="The audit" /></div>}
      {running && <p className="flex items-center gap-2 text-sm text-gray-600" role="status"><Spinner /> Gathering system state…</p>}
      {err && <ErrorNote>{err}</ErrorNote>}

      {a && !running && (a.platform === 'macos' ? <MacReport a={a} /> : (
        <div className="grid gap-x-6 md:grid-cols-2">
          <div>
            <Row label="OS" value={`${a.os?.name ?? '?'} (build ${a.os?.build ?? '?'})`} />
            <Row label="Uptime" value={a.os?.uptime_hours != null ? `${a.os.uptime_hours} h` : 'unknown'} />
            <Row label="Last hotfix" value={a.patch ? `${a.patch.last_hotfix} (${a.patch.installed_on?.split(' ')[0] ?? ''})` : 'unknown'} />
            <Row label="Pending reboot"
              value={a.pending_reboot == null ? 'unknown' : a.pending_reboot.pending ? a.pending_reboot.reasons.join(', ') || 'yes' : 'no'}
              tone={a.pending_reboot == null ? undefined : a.pending_reboot.pending ? 'warn' : 'ok'} />
            <Row label="Firewall" value={(a.firewall ?? []).map((f) => `${f.name}: ${f.enabled ? 'on' : 'off'}`).join(' · ') || 'unknown'}
              tone={!a.firewall?.length ? undefined : a.firewall.every((f) => f.enabled) ? 'ok' : 'bad'} />
            <Row label="RDP" value={`${yn(a.rdp?.enabled)}${a.rdp?.enabled ? ` (NLA ${yn(a.rdp?.nla)})` : ''}`}
              tone={a.rdp?.enabled == null ? undefined : a.rdp.enabled ? (a.rdp?.nla ? 'warn' : 'bad') : 'ok'} />
          </div>
          <div>
            <Row label="Defender AV" value={a.defender ? `${yn(a.defender.antivirus_enabled)}, realtime ${yn(a.defender.realtime)}` : 'unknown'}
              tone={a.defender?.realtime ? 'ok' : 'warn'} />
            <Row label="BitLocker" value={a.bitlocker?.length ? a.bitlocker.map((b) => `${b.mount} ${b.protection}`).join(' · ') : 'none / unknown'}
              tone={a.bitlocker?.some((b) => b.protection === 'On') ? 'ok' : 'warn'} />
            <Row label="Secure Boot" value={yn(a.secure_boot)} tone={a.secure_boot ? 'ok' : a.secure_boot === false ? 'warn' : undefined} />
            <Row label="Local admins" value={(a.local_admins ?? []).join(', ') || 'unknown'} tone={(a.local_admins?.length ?? 0) > 2 ? 'warn' : undefined} />
            <Row label="Listening ports" value={ports(a)} />
          </div>
        </div>
      ))}
      {!a && !running && !err && <p className="text-sm text-gray-500">Run a read-only security report for this machine.</p>}
    </section>
  );
};

export default SecurityAuditCard;
