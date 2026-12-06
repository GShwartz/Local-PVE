// vmFormRules.ts — the Create VM form's limits and checks, shared by the form and its cards (pure, no React).
/** One OpenSSH public key (also used by Create LXC and Deploy App through UnattendedCard's re-export). */
export const SSH_KEY = /^(ssh-(rsa|ed25519|dss)|ecdsa-sha2-nistp(256|384|521)|sk-(ssh-ed25519|ecdsa-sha2-nistp256)@openssh\.com) [A-Za-z0-9+/]+={0,3}( [A-Za-z0-9 ._@:+=-]{0,200})?$/;

/** Proxmox wants a DNS name: letters, digits and '-' (not first or last). Instances add "-N", so keep room. */
export const VM_NAME_MAX = 40;
export const isValidVmName = (n: string) =>
  n.length <= VM_NAME_MAX && /^[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?$/.test(n);
export const VM_NAME_HINT = `Letters, digits and "-" (not first or last), up to ${VM_NAME_MAX}. No "_" or spaces.`;

export const LIMITS = {
  qty: { min: 1, max: 20 },
  cpus: { min: 1, max: 128 },
  ram: { min: 512, max: 1_048_576 }, // MB (1 TiB)
};
export const inRange = (v: number, r: { min: number; max: number }) => Number.isInteger(v) && v >= r.min && v <= r.max;

/**
 * Disks each controller can take (the backend's slots): ide2 is always the CD-ROM; an unattended install's seed
 * CD takes ide3, and Windows' virtio-win CD takes sata5.
 */
export const busLimits = ({ seedCd, virtioCd }: { seedCd: boolean; virtioCd: boolean }): Record<string, number> => ({
  'VirtIO SCSI': 31,
  'VirtIO Block': 16,
  SATA: virtioCd ? 5 : 6,
  IDE: seedCd ? 2 : 3,
});

/** Controllers holding more disks than they can (boot disk included); empty when every disk fits. */
export const overfullBuses = (bootController: string, extra: { controller: string }[], limits: Record<string, number>) => {
  const count: Record<string, number> = {};
  for (const c of [bootController, ...extra.map(d => d.controller)]) count[c] = (count[c] ?? 0) + 1;
  return Object.entries(count).filter(([c, n]) => n > (limits[c] ?? Infinity)).map(([c]) => `${c} (max ${limits[c]})`);
};

/** Cloud-Init keys: one OpenSSH public key per line. */
export const sshKeysProblem = (text: string) => {
  const lines = text.split('\n').map(l => l.trim()).filter(Boolean);
  return lines.some(l => !SSH_KEY.test(l)) ? 'One OpenSSH public key per line (ssh-ed25519 AAAA… comment).' : '';
};

/** Windows Setup's disk minimum per release (GB): Windows 11 wants 64, the others 32. */
export const windowsMinDiskGb = (osKey: string | undefined) => (osKey?.startsWith('win-11') ? 64 : 32);

/** Windows NetBIOS name, as the backend's windows_computer_name derives it (15 characters, keeps a "-N" suffix). */
export const windowsComputerName = (hostname: string) => {
  const m = /^(.*?)(-\d{1,3})$/.exec(hostname);
  let name = hostname.length > 15 && m && m[1].replace(/^-+|-+$/g, '')
    ? m[1].slice(0, 15 - m[2].length).replace(/-+$/, '') + m[2]
    : hostname.slice(0, 15);
  name = name.replace(/^-+|-+$/g, '').toUpperCase();
  return !name || /^\d+$/.test(name) ? `VM-${name}`.slice(0, 15) : name;
};
