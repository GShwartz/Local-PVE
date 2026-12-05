// Helpers over the OS info the backend attaches to each ISO (GET /node/{node}/isos -> iso.os).
import { InstallerId, NodeIso } from '../../../types';

const versionParts = (v: string | undefined) => (v ?? '').match(/\d+/g)?.map(Number) ?? [];

const compareVersions = (a: string | undefined, b: string | undefined) => {
  const x = versionParts(a), y = versionParts(b);
  for (let i = 0; i < Math.max(x.length, y.length); i++) {
    const d = (x[i] ?? -1) - (y[i] ?? -1);
    if (d) return d;
  }
  return 0;
};

/** The ISO to use for an OS with several files: unattended-capable, amd64, newest version, then name. */
export const pickBestIso = (isos: NodeIso[]): NodeIso | undefined => {
  let best: NodeIso | undefined;
  for (const iso of isos) {
    if (!best) { best = iso; continue; }
    const a = iso.os, b = best.os;
    const score = (x?: typeof a) => [x?.unattended ? 1 : 0, !x?.arch || x.arch === 'amd64' ? 1 : 0];
    const [ua, aa] = score(a), [ub, ab] = score(b);
    if (ua !== ub) { if (ua > ub) best = iso; continue; }
    if (aa !== ab) { if (aa > ab) best = iso; continue; }
    const v = compareVersions(a?.version, b?.version);
    if (v > 0 || (v === 0 && iso.name > best.name)) best = iso;
  }
  return best;
};

export const formatSize = (bytes?: number) => (bytes ? `${(bytes / 1024 ** 3).toFixed(1)} GB` : '');

export const INSTALLER_LABEL: Record<InstallerId, string> = {
  preseed: 'Debian preseed',
  autoinstall: 'Ubuntu autoinstall',
  kickstart: 'Kickstart',
  windows: 'Windows answer file',
};
