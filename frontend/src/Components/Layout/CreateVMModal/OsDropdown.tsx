import React, { useState, useMemo, useRef, useEffect } from 'react';
import { Search, Check, ChevronDown, Disc, Wand2 } from 'lucide-react';
import { useCloudImages, useNodeIsos } from './useNodeProvisioning';
import { NodeIso } from '../../../types';
import { pickBestIso } from './isoCatalog';

interface OsOption {
  id: string;
  name: string;
  distro: string;
  version: string;
  isLTS?: boolean;
  /** Cloud-Init login user of the official cloud image. */
  defaultUser?: string;
  /** No public cloud image: only an ISO on the node can provide it. */
  isoOnly?: boolean;
}

/** OSes with a cloud image the backend knows (backend CLOUD_IMAGES); ids match the OS catalog's keys. */
export const OS_IMAGES: OsOption[] = [
  { id: 'ubuntu-22.04', name: 'Ubuntu 22.04', distro: 'ubuntu', version: 'Jammy Jellyfish', isLTS: true, defaultUser: 'ubuntu' },
  { id: 'ubuntu-24.04', name: 'Ubuntu 24.04', distro: 'ubuntu', version: 'Noble Numbat', isLTS: true, defaultUser: 'ubuntu' },
  { id: 'debian-12', name: 'Debian 12', distro: 'debian', version: 'Bookworm', defaultUser: 'debian' },
  { id: 'rocky-9', name: 'Rocky Linux 9', distro: 'rocky', version: 'Blue Onyx', defaultUser: 'rocky' },
  // No public cloud image: install it from an ISO instead.
  { id: 'win-2022', name: 'Windows Server 2022', distro: 'windows', version: 'Standard', isoOnly: true },
];

/** Default Cloud-Init login user for an image id ('' when unknown). */
export const defaultUserFor = (id: string) => OS_IMAGES.find(o => o.id === id)?.defaultUser ?? '';

interface OsDropdownProps {
  value: string;
  onSelect: (id: string) => void;
  addAlert: (msg: string, type: string) => void;
  /** Node whose staged images and ISOs decide which entries are usable. */
  node: string;
  /** An OS that is on the node only as an ISO was picked: switch the form to ISO mode with this volid. */
  onPickIso?: (volid: string) => void;
}

/** One row: an OS release, with the cloud image and/or ISOs that can provide it. */
interface Entry {
  id: string;
  name: string;
  distro: string;
  detail: string;
  cloud?: OsOption;
  isos: NodeIso[];
  search: string;
}

type Availability =
  | { ok: true; via: 'cloud' }
  | { ok: true; via: 'iso'; iso: NodeIso }
  | { ok: false; reason: string };

/** Render at most this many rows; the filter narrows the rest. */
const MAX_ROWS = 150;

const DISTRO_COLORS: Record<string, string> = {
  ubuntu: 'bg-orange-500', debian: 'bg-pink-600', rocky: 'bg-emerald-600', alma: 'bg-sky-700', centos: 'bg-violet-600',
  fedora: 'bg-blue-700', rhel: 'bg-red-600', oracle: 'bg-red-700', windows: 'bg-blue-500', mint: 'bg-green-600',
  opensuse: 'bg-lime-600', arch: 'bg-cyan-600', alpine: 'bg-indigo-600', freebsd: 'bg-red-800', other: 'bg-slate-500',
};

const DistroIcon = ({ distro }: { distro: string }) => (
  <div className={`w-8 h-8 rounded-lg flex items-center justify-center text-[10px] font-black text-white shrink-0 shadow-sm ${DISTRO_COLORS[distro] || DISTRO_COLORS.other}`}>
    {distro.substring(0, 2).toUpperCase()}
  </div>
);

const OsDropdown = ({ value, onSelect, node, onPickIso }: OsDropdownProps) => {
  const [isOpen, setIsOpen] = useState(false);
  const [search, setSearch] = useState('');
  const cloudImages = useCloudImages(node);
  const nodeIsos = useNodeIsos(node);

  // Cloud OSes first, then every other OS release found among the node's ISOs (grouped by catalog key).
  const entries = useMemo<Entry[]>(() => {
    const byKey = new Map<string, Entry>();
    for (const o of OS_IMAGES) {
      byKey.set(o.id, { id: o.id, name: o.name, distro: o.distro, detail: o.version, cloud: o, isos: [], search: '' });
    }
    for (const iso of nodeIsos.data ?? []) {
      const os = iso.os;
      if (!os || os.role !== 'os' || os.key.startsWith('file-')) continue;
      let e = byKey.get(os.key);
      if (!e) {
        e = { id: os.key, name: os.name, distro: os.family, detail: os.family_label, isos: [], search: '' };
        byKey.set(os.key, e);
      }
      e.isos.push(iso);
    }
    const list = [...byKey.values()];
    for (const e of list) {
      e.search = [e.name, e.distro, e.detail, ...e.isos.map(i => i.name)].join(' ').toLowerCase();
      if (!e.cloud && e.isos.length) e.detail = `${e.isos.length} ISO${e.isos.length > 1 ? 's' : ''} on the node`;
    }
    const cloud = list.filter(e => e.cloud);
    const rest = list.filter(e => !e.cloud).sort((a, b) => a.name.localeCompare(b.name, undefined, { numeric: true }));
    return [...cloud, ...rest];
  }, [nodeIsos.data]);

  const availability = (e: Entry): Availability => {
    const best = pickBestIso(e.isos);
    if (e.cloud && !e.cloud.isoOnly && !cloudImages.data?.iso_only.includes(e.id)) {
      const img = cloudImages.data?.images.find(i => i.id === e.id);
      if (!cloudImages.data || img?.available) return { ok: true, via: 'cloud' }; // unknown yet: let the backend decide
    }
    if (best) return { ok: true, via: 'iso', iso: best };
    if (e.cloud?.isoOnly || cloudImages.data?.iso_only.includes(e.id)) return { ok: false, reason: 'ISO only: none on node' };
    if (!cloudImages.data) return { ok: false, reason: 'Checking…' };
    const img = cloudImages.data.images.find(i => i.id === e.id);
    if (!img) return { ok: false, reason: 'Not supported' };
    return { ok: false, reason: `Not on node (${img.file ?? 'missing'})` };
  };

  // Drop a cloud selection that became unusable (other node, image removed).
  useEffect(() => {
    if (!value) return;
    const e = entries.find(x => x.id === value);
    const a = e ? availability(e) : null;
    if (!a || !a.ok || a.via !== 'cloud') onSelect('');
  }, [value, cloudImages.data, entries]);

  const dropdownRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const handleClickOutside = (event: MouseEvent) => {
      if (dropdownRef.current && !dropdownRef.current.contains(event.target as Node)) setIsOpen(false);
    };
    document.addEventListener('mousedown', handleClickOutside);
    return () => document.removeEventListener('mousedown', handleClickOutside);
  }, []);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    const words = q.split(/\s+/).filter(Boolean);
    return words.length ? entries.filter(e => words.every(w => e.search.includes(w))) : entries;
  }, [search, entries]);
  const shown = filtered.slice(0, MAX_ROWS);

  const selected = entries.find(e => e.id === value);

  const triggerRef = useRef<HTMLButtonElement>(null);
  // Escape closes only this list. React's stopPropagation also stops the native event before it reaches
  // window, where the Create VM form listens for Escape to close (and clear) the whole form.
  const onListKeyDown = (e: React.KeyboardEvent) => {
    if (e.key !== 'Escape' || !isOpen) return;
    e.preventDefault();
    e.stopPropagation();
    setIsOpen(false);
    triggerRef.current?.focus();
  };

  const choose = (e: Entry) => {
    const a = availability(e);
    if (!a.ok) return;
    if (a.via === 'cloud') onSelect(e.id);
    else onPickIso?.(a.iso.volid);
    setIsOpen(false);
  };

  return (
    <div className="relative" ref={dropdownRef} onKeyDown={onListKeyDown}>
      <label className="block text-xs font-bold text-gray-700 uppercase mb-2 ml-1">
        Select Image
      </label>

      <button
        ref={triggerRef}
        type="button"
        onClick={() => setIsOpen(!isOpen)}
        aria-expanded={isOpen}
        className={`w-full flex items-center justify-between px-4 py-3 bg-white border rounded-xl transition-all duration-200 ${
          isOpen ? 'border-blue-500 ring-4 ring-blue-500/10' : 'border-gray-200 hover:border-gray-300 shadow-sm'
        }`}
      >
        <div className="flex items-center gap-3">
          {selected ? (
            <>
              <DistroIcon distro={selected.distro} />
              <div className="text-left">
                <p className="text-sm font-bold text-gray-900 leading-tight">{selected.name}</p>
                <p className="text-[10px] text-gray-400 font-medium">{selected.detail}</p>
              </div>
            </>
          ) : (
            <span className="text-sm text-gray-400 font-medium">Choose an OS image...</span>
          )}
        </div>
        <ChevronDown size={18} className={`text-gray-400 transition-transform duration-200 ${isOpen ? 'rotate-180' : ''}`} />
      </button>

      {isOpen && (
        <div className="absolute z-[60] mt-2 w-full bg-white border border-gray-300 rounded-2xl shadow-2xl overflow-hidden animate-in fade-in zoom-in-95 duration-150 origin-top">
          <div className="p-3 border-b border-gray-50 bg-gray-50/30">
            <div className="relative">
              <Search className="absolute left-3 top-1/2 -translate-y-1/2 text-gray-400" size={14} />
              <input
                autoFocus
                type="search"
                aria-label="Filter operating systems"
                placeholder="Filter by name, version or file…"
                className="w-full pl-9 pr-4 py-2 bg-white border border-gray-200 rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-blue-500/20"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') {
                    e.preventDefault();
                    const first = shown.find(x => availability(x).ok);
                    if (first) choose(first);
                  }
                }}
              />
            </div>
          </div>

          <div className="max-h-72 overflow-y-auto p-2 space-y-1" data-testid="os-dropdown-list">
            {shown.map((os) => {
              const avail = availability(os);
              const viaIso = avail.ok && avail.via === 'iso';
              const unattended = viaIso && !!avail.iso.os?.unattended;
              return (
                <button
                  key={os.id}
                  type="button"
                  disabled={!avail.ok}
                  data-os-key={os.id}
                  title={!avail.ok ? avail.reason : viaIso ? `Uses ${avail.iso.name} (switches to ISO mode)` : undefined}
                  onClick={() => choose(os)}
                  className={`w-full flex items-center gap-3 p-2 rounded-xl transition-all disabled:opacity-50 disabled:cursor-not-allowed ${
                    value === os.id ? 'bg-blue-50' : 'hover:bg-gray-50'
                  }`}
                >
                  <DistroIcon distro={os.distro} />
                  <div className="text-left flex-1 min-w-0">
                    <p className={`text-sm font-bold truncate ${value === os.id ? 'text-blue-900' : 'text-gray-800'}`}>{os.name}</p>
                    <p className="text-[10px] text-gray-400 font-medium truncate">{viaIso ? avail.iso.name : os.detail}</p>
                  </div>
                  {!avail.ok && (
                    <span className="text-[10px] font-bold text-amber-700 bg-amber-50 border border-amber-200 rounded-md px-1.5 py-0.5 mr-1 whitespace-nowrap">
                      {avail.reason}
                    </span>
                  )}
                  {viaIso && (
                    <span className="inline-flex items-center gap-1 text-[10px] font-bold text-blue-700 bg-blue-50 border border-blue-200 rounded-md px-1.5 py-0.5 mr-1 whitespace-nowrap">
                      {unattended ? <Wand2 size={10} aria-hidden /> : <Disc size={10} aria-hidden />}
                      {unattended ? 'ISO · unattended' : 'ISO on node'}
                    </span>
                  )}
                  {value === os.id && <Check size={14} className="text-blue-600 mr-2" />}
                </button>
              );
            })}
            {!shown.length && <p className="px-2 py-3 text-xs text-gray-500">Nothing matches “{search}”.</p>}
            {filtered.length > shown.length && (
              <p className="px-2 py-2 text-[10px] text-gray-500 font-medium">
                Showing {shown.length} of {filtered.length}. Type to narrow the list.
              </p>
            )}
          </div>
          {(cloudImages.isError || nodeIsos.isError) && (
            <p className="px-3 pb-3 text-[10px] text-amber-700 font-medium">Could not check which images are on the node.</p>
          )}
          {cloudImages.data && (
            <p className="px-3 pb-3 text-[10px] text-gray-400 font-medium">
              Cloud images are read from <span className="font-mono">{cloudImages.data.storage}:import/</span>; an OS that is only on the node as an ISO switches the form to ISO mode.
            </p>
          )}
        </div>
      )}
    </div>
  );
};

export default OsDropdown;
