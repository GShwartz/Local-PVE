// UnattendedCard.tsx — "Unattended install" for ISO mode: shown when the chosen ISO has an installer the OS
// catalog knows (Debian preseed, Ubuntu autoinstall, Kickstart, Windows answer file). Explains what will happen
// and collects the installer's answers; the backend renders and delivers the answer file.
import { useId, useState } from 'react';
import { Eye, EyeOff, Info, Wand2 } from 'lucide-react';
import { InstallersInfo, IsoOsInfo } from '../../../types';
import { INSTALLER_LABEL } from './isoCatalog';
import { SSH_KEY, windowsComputerName, windowsMinDiskGb } from './vmFormRules';

export interface UnattendedState {
  enabled: boolean;
  username: string;
  password: string;
  sshKey: string;
  locale: string;
  timezone: string;
  keyboard: string;
  edition: string;
  productKey: string;
  rdp: boolean;
}

const browserTimeZone = () => {
  try { return Intl.DateTimeFormat().resolvedOptions().timeZone || 'Etc/UTC'; } catch { return 'Etc/UTC'; }
};

export const initialUnattended = (): UnattendedState => ({
  enabled: false, username: '', password: '', sshKey: '', locale: 'en_US.UTF-8', timezone: browserTimeZone(),
  keyboard: 'us', edition: '', productKey: '', rdp: true,
});

export const LINUX_USER = /^[a-z_][a-z0-9_-]{0,31}$/;
const WIN_USER = /^[A-Za-z0-9][A-Za-z0-9._-]{0,19}$/;
export { SSH_KEY };

/** Problems that block Deploy (the backend checks the same rules again). */
export const unattendedProblems = (ua: UnattendedState, os: IsoOsInfo | null | undefined): Record<string, string> => {
  const p: Record<string, string> = {};
  if (!ua.enabled || !os?.unattended) return p;
  const windows = os.installer === 'windows';
  if (windows) {
    if (ua.username && (!WIN_USER.test(ua.username) || ['guest', 'defaultaccount'].includes(ua.username.toLowerCase()))) p.username = 'Letters, digits, ".", "_" or "-" (max 20).';
  } else if (!ua.username) p.username = 'Required.';
  else if (!LINUX_USER.test(ua.username) || ua.username === 'root') p.username = 'Lower-case letters, digits, "-" or "_" (max 32), not root.';
  if (ua.password.length < 8 || ua.password.length > 128) p.password = '8 to 128 characters.';
  else if (windows) {
    const classes = [/[a-z]/, /[A-Z]/, /[0-9]/, /[^A-Za-z0-9]/].filter(r => r.test(ua.password)).length;
    if (classes < 3) p.password = 'Windows needs three of: lower case, upper case, digits, symbols.';
  }
  if (!windows && ua.sshKey.trim()) {
    const bad = ua.sshKey.split('\n').map(l => l.trim()).filter(Boolean).some(l => !SSH_KEY.test(l));
    if (bad) p.sshKey = 'One OpenSSH public key per line (ssh-ed25519 AAAA… comment).';
  }
  if (!/^[a-z]{2,3}_[A-Z]{2}(\.UTF-8)?$/.test(ua.locale)) p.locale = 'For example en_US.UTF-8.';
  if (!/^(UTC|[A-Z][A-Za-z_]+(\/[A-Za-z0-9_+-]+){1,2})$/.test(ua.timezone)) p.timezone = 'For example Europe/Berlin or Etc/UTC.';
  if (!/^[a-z]{2,3}$/.test(ua.keyboard)) p.keyboard = 'For example us, de, gb.';
  if (windows && ua.productKey && !/^[A-Z0-9]{5}(-[A-Z0-9]{5}){4}$/.test(ua.productKey.toUpperCase())) p.productKey = 'XXXXX-XXXXX-XXXXX-XXXXX-XXXXX';
  return p;
};

/** The request body part (no host name: the backend derives one per VM from its name). */
export const unattendedPayload = (ua: UnattendedState, os: IsoOsInfo) => {
  const windows = os.installer === 'windows';
  return {
    enabled: true,
    username: ua.username || undefined,
    password: ua.password,
    ssh_key: !windows && ua.sshKey.trim() ? ua.sshKey.trim() : undefined,
    locale: ua.locale,
    timezone: ua.timezone,
    keyboard: ua.keyboard,
    ...(windows ? {
      windows_edition: ua.edition || os.windows_editions[0]?.id,
      product_key: ua.productKey.trim().toUpperCase() || undefined,
      rdp: ua.rdp,
    } : {}),
  };
};

const hostnameOf = (vmName: string) =>
  vmName.toLowerCase().replace(/_/g, '-').replace(/[^a-z0-9-]/g, '-').replace(/-{2,}/g, '-').replace(/^-+|-+$/g, '').slice(0, 63);

interface UnattendedCardProps {
  os: IsoOsInfo | null | undefined;
  checking: boolean;
  installers: InstallersInfo | undefined;
  ua: UnattendedState;
  setUa: (patch: Partial<UnattendedState>) => void;
  vmName: string;
  instanceCount: number;
  uefi: boolean;
  diskController: string;
  nodeHasVirtio: boolean;
  /** Boot disk size (GB): Windows Setup has a minimum. */
  diskSizeGb: number;
}

const input = 'w-full border rounded-lg px-3 py-2 text-sm text-gray-800 bg-white focus:outline-none focus:ring-4 focus:ring-blue-500/10 focus:border-blue-500 border-gray-200';
const lbl = 'block text-[11px] font-bold text-gray-600 uppercase tracking-wide mb-1';

const UnattendedCard = ({ os, checking, installers, ua, setUa, vmName, instanceCount, uefi, diskController, nodeHasVirtio, diskSizeGb }: UnattendedCardProps) => {
  const id = useId();
  const [showPw, setShowPw] = useState(false);

  if (checking) return <p className="text-[11px] text-gray-500">Checking whether this ISO can install unattended…</p>;
  if (!os) return null;
  if (!os.unattended || !os.installer) {
    return os.role === 'os' ? (
      <p className="flex gap-2 text-[11px] text-gray-500" data-testid="unattended-unavailable">
        <Info size={14} className="shrink-0 mt-0.5" aria-hidden />
        <span>No unattended install for {os.name}{os.note ? `: ${os.note}` : '.'} The installer will wait for you in the console.</span>
      </p>
    ) : null;
  }

  const info = installers?.installers[os.installer];
  const windows = os.installer === 'windows';
  const errors = unattendedProblems(ua, os);
  const seedBlocked = info?.delivery === 'seed_iso' && installers && !installers.seed_iso_available;
  const virtioWarn = windows && ['VirtIO SCSI', 'VirtIO Block'].includes(diskController) && !nodeHasVirtio;
  const host = hostnameOf(vmName) || 'from-the-vm-name';
  // The backend names each VM's host from its own VM name (base-1, base-2, …); Windows keeps 15 characters + "-N".
  const hostFor = (n?: number) => {
    const h = n ? `${host}-${n}` : host;
    return windows ? windowsComputerName(h) : h;
  };
  const minDisk = windows ? windowsMinDiskGb(os.key) : 0;
  // Errors show once a field has something in it; empty required fields only hold back Deploy (see the hint).
  const filled = (k: string) => !!String((ua as unknown as Record<string, unknown>)[k] ?? '').trim();
  const shownErr = (k: string) => (filled(k) ? errors[k] : undefined);
  const err = (k: string) => shownErr(k) ? <p id={`${id}-${k}-err`} className="mt-1 text-[11px] text-red-700">{shownErr(k)}</p> : null;
  const aria = (k: string) => ({ 'aria-invalid': !!shownErr(k) || undefined, 'aria-describedby': shownErr(k) ? `${id}-${k}-err` : undefined });
  const missing = Object.keys(errors).filter(k => !filled(k));

  return (
    <section className="rounded-xl border border-emerald-200 bg-emerald-50/40 p-4 space-y-3" aria-labelledby={`${id}-title`} data-testid="unattended-card">
      <div className="flex items-start gap-3">
        <Wand2 size={18} className="text-emerald-700 mt-0.5 shrink-0" aria-hidden />
        <div className="flex-1">
          <label className="flex items-center justify-between gap-3 cursor-pointer">
            <span>
              <span id={`${id}-title`} className="block text-sm font-bold text-gray-900">Unattended install</span>
              <span className="block text-[11px] text-gray-600">{os.name} · {INSTALLER_LABEL[os.installer]}</span>
            </span>
            {/* Native switch where supported (Safari), a plain checkbox elsewhere. */}
            <input
              type="checkbox"
              {...({ switch: '' } as any)}
              checked={ua.enabled}
              onChange={e => setUa({ enabled: e.target.checked })}
              className="w-5 h-5 accent-emerald-600 cursor-pointer"
              data-testid="unattended-toggle"
            />
          </label>
        </div>
      </div>

      {!ua.enabled ? (
        <p className="text-[11px] text-gray-600">Off: the VM boots the ISO and the installer waits for you in the console.</p>
      ) : (
        <div className="space-y-3">
          <div className="text-[11px] text-gray-700 space-y-1.5 bg-white/70 rounded-lg p-3 border border-emerald-100" data-testid="unattended-explainer">
            <p><strong>What happens:</strong> {info?.summary ?? 'Local-PVE prepares an answer file for the installer.'}</p>
            <p><strong>Needs:</strong> {info?.requirements}</p>
            <p><strong>If it stalls:</strong> {info?.fallback}</p>
            <p>The VM starts as soon as it is created. The whole disk is erased. {info?.delivery === 'seed_iso'
              ? 'The small seed CD stays attached as a second drive and is removed when you delete the VM.'
              : 'The answer file is served for 6 hours, or until the VM is deleted.'}</p>
          </div>
          {seedBlocked && (
            <p className="text-[11px] font-bold text-red-700" role="alert">The server can't build seed CDs (the Python package pycdlib is missing). Ask an administrator to install the backend requirements and restart it.</p>
          )}
          {info?.delivery === 'http' && !installers?.http_base_url && (
            <p className="text-[11px] font-bold text-red-700" role="alert">The server doesn't know its address on the VM network. Set AUTOINSTALL_BASE_URL in backend/.env.</p>
          )}
          {virtioWarn && (
            <p className="text-[11px] font-bold text-amber-800" role="alert">There is no virtio-win ISO on the node, so Windows Setup won't see a VirtIO disk. Choose SATA under Storage, or upload virtio-win.iso.</p>
          )}
          {windows && diskSizeGb < minDisk && (
            <p className="text-[11px] font-bold text-amber-800" role="alert" data-testid="unattended-disk-small">Windows Setup needs at least {minDisk} GB; the boot disk is {diskSizeGb} GB. Choose a bigger size under Storage.</p>
          )}
          {windows && uefi && (
            <p className="text-[11px] text-gray-600">UEFI: Local-PVE presses Space a few times right after start to answer “Press any key to boot from CD”.</p>
          )}

          {missing.length > 0 && (
            <p className="text-[11px] font-bold text-amber-800" data-testid="unattended-missing">
              Fill in the {missing.map(k => ({ username: 'user name', password: 'password' } as Record<string, string>)[k] ?? k).join(' and ')} to deploy.
            </p>
          )}
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <div>
              <span className={lbl}>Host name</span>
              <p className="text-sm font-mono text-gray-800 py-2" data-testid="unattended-hostname">
                {instanceCount > 1 ? `${hostFor(1)} … ${hostFor(instanceCount)}` : hostFor()}
              </p>
            </div>
            <div>
              <label className={lbl} htmlFor={`${id}-user`}>{windows ? 'Administrator account' : 'User (gets sudo)'}</label>
              <input id={`${id}-user`} className={input} value={ua.username} autoComplete="off" spellCheck={false}
                placeholder={windows ? 'Administrator' : 'e.g. admin'} onChange={e => setUa({ username: e.target.value })} {...aria('username')} />
              {err('username')}
            </div>
            <div>
              <label className={lbl} htmlFor={`${id}-pw`}>Password</label>
              <div className="relative">
                <input id={`${id}-pw`} className={`${input} pr-9`} type={showPw ? 'text' : 'password'} value={ua.password}
                  autoComplete="new-password" onChange={e => setUa({ password: e.target.value })} {...aria('password')} />
                <button type="button" onClick={() => setShowPw(s => !s)} aria-label={showPw ? 'Hide password' : 'Show password'}
                  className="absolute right-2 top-1/2 -translate-y-1/2 text-gray-400 hover:text-gray-700">
                  {showPw ? <EyeOff size={14} /> : <Eye size={14} />}
                </button>
              </div>
              {err('password')}
              <p className="mt-1 text-[10px] text-gray-500">{windows
                ? 'Written to the answer file in Windows’ encoding (not encrypted).'
                : 'Only a SHA-512 hash goes into the answer file.'}</p>
            </div>
            {windows ? (
              <div>
                <label className={lbl} htmlFor={`${id}-ed`}>Edition</label>
                <select id={`${id}-ed`} className={input} value={ua.edition || os.windows_editions[0]?.id || ''}
                  onChange={e => setUa({ edition: e.target.value })}>
                  {os.windows_editions.map(ed => <option key={ed.id} value={ed.id}>{ed.label}</option>)}
                </select>
              </div>
            ) : (
              <div className="sm:row-span-2">
                <label className={lbl} htmlFor={`${id}-ssh`}>SSH public key (optional)</label>
                <textarea id={`${id}-ssh`} className={`${input} font-mono text-[11px] h-[4.5rem]`} value={ua.sshKey}
                  spellCheck={false} placeholder="ssh-ed25519 AAAA… you@host" onChange={e => setUa({ sshKey: e.target.value })} {...aria('sshKey')} />
                {err('sshKey')}
              </div>
            )}
            <div>
              <label className={lbl} htmlFor={`${id}-tz`}>Time zone</label>
              <input id={`${id}-tz`} className={input} value={ua.timezone} spellCheck={false}
                onChange={e => setUa({ timezone: e.target.value })} {...aria('timezone')} />
              {err('timezone')}
            </div>
            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className={lbl} htmlFor={`${id}-loc`}>Locale</label>
                <input id={`${id}-loc`} className={input} value={ua.locale} spellCheck={false}
                  onChange={e => setUa({ locale: e.target.value })} {...aria('locale')} />
                {err('locale')}
              </div>
              <div>
                <label className={lbl} htmlFor={`${id}-kb`}>Keyboard</label>
                <input id={`${id}-kb`} className={input} value={ua.keyboard} spellCheck={false}
                  onChange={e => setUa({ keyboard: e.target.value.toLowerCase() })} {...aria('keyboard')} />
                {err('keyboard')}
              </div>
            </div>
            {windows && (
              <>
                <div>
                  <label className={lbl} htmlFor={`${id}-pk`}>Product key (optional)</label>
                  <input id={`${id}-pk`} className={`${input} font-mono`} value={ua.productKey} spellCheck={false}
                    placeholder="XXXXX-XXXXX-XXXXX-XXXXX-XXXXX" onChange={e => setUa({ productKey: e.target.value })} {...aria('productKey')} />
                  {err('productKey')}
                </div>
                <label className="flex items-center gap-2 text-sm text-gray-700 cursor-pointer self-end pb-2">
                  <input type="checkbox" checked={ua.rdp} onChange={e => setUa({ rdp: e.target.checked })} className="w-4 h-4 accent-emerald-600" />
                  Turn on Remote Desktop
                </label>
              </>
            )}
          </div>
        </div>
      )}
    </section>
  );
};

export default UnattendedCard;
