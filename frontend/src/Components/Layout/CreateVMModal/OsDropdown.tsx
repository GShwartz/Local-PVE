import { useState, useMemo, useRef, useEffect } from 'react';
import { Search, Check, ChevronDown } from 'lucide-react';
import { useCloudImages } from './useNodeProvisioning';

interface OsOption {
  id: string;
  name: string;
  distro: 'ubuntu' | 'debian' | 'rocky' | 'windows' | 'other';
  version: string;
  isLTS?: boolean;
  /** Cloud-Init login user of the official cloud image. */
  defaultUser?: string;
}

export const OS_IMAGES: OsOption[] = [
  { id: 'ubuntu-22.04', name: 'Ubuntu 22.04', distro: 'ubuntu', version: 'Jammy Jellyfish', isLTS: true, defaultUser: 'ubuntu' },
  { id: 'ubuntu-24.04', name: 'Ubuntu 24.04', distro: 'ubuntu', version: 'Noble Numbat', isLTS: true, defaultUser: 'ubuntu' },
  { id: 'debian-12', name: 'Debian 12', distro: 'debian', version: 'Bookworm', defaultUser: 'debian' },
  { id: 'rocky-9', name: 'Rocky Linux 9', distro: 'rocky', version: 'Blue Onyx', defaultUser: 'rocky' },
  // No public cloud image: install it from an ISO instead.
  { id: 'win-2022', name: 'Windows Server 2022', distro: 'windows', version: 'Standard' },
];

/** Default Cloud-Init login user for an image id ('' when unknown). */
export const defaultUserFor = (id: string) => OS_IMAGES.find(o => o.id === id)?.defaultUser ?? '';

interface OsDropdownProps {
  value: string;
  onSelect: (id: string) => void;
  addAlert: (msg: string, type: string) => void;
  /** Node whose staged images decide which entries are usable. */
  node: string;
}

/** Why an image cannot be picked right now, or null if it can. */
type Availability = { ok: true } | { ok: false; reason: string };

const OsDropdown = ({ value, onSelect, node }: OsDropdownProps) => {
  const [isOpen, setIsOpen] = useState(false);
  const [search, setSearch] = useState('');
  const cloudImages = useCloudImages(node);

  const availability = (id: string): Availability => {
    if (cloudImages.data?.iso_only.includes(id) || id === 'win-2022') return { ok: false, reason: 'ISO only' };
    if (!cloudImages.data) return { ok: true }; // unknown yet: let the backend decide
    const img = cloudImages.data.images.find(i => i.id === id);
    if (!img) return { ok: false, reason: 'Not supported' };
    if (!img.available) return { ok: false, reason: `Not on node (${img.file ?? 'missing'})` };
    return { ok: true };
  };

  // Drop a selection that became unusable (other node, image removed).
  useEffect(() => {
    if (value && !availability(value).ok) onSelect('');
  }, [value, cloudImages.data]);
  
  // 1. Create a reference to the dropdown container
  const dropdownRef = useRef<HTMLDivElement>(null);

  // 2. Add the "Click Outside" logic
  useEffect(() => {
    const handleClickOutside = (event: MouseEvent) => {
      // If the dropdown is open and the click target is NOT inside our ref, close it
      if (dropdownRef.current && !dropdownRef.current.contains(event.target as Node)) {
        setIsOpen(false);
      }
    };

    // Attach listener
    document.addEventListener('mousedown', handleClickOutside);
    
    // Clean up listener on unmount
    return () => document.removeEventListener('mousedown', handleClickOutside);
  }, []);

  const filteredImages = useMemo(() => {
    return OS_IMAGES.filter((os) =>
      os.name.toLowerCase().includes(search.toLowerCase()) ||
      os.distro.toLowerCase().includes(search.toLowerCase())
    );
  }, [search]);

  const selectedOs = OS_IMAGES.find((os) => os.id === value);

  const DistroIcon = ({ distro }: { distro: string }) => {
    const colors: Record<string, string> = {
      ubuntu: 'bg-orange-500',
      debian: 'bg-pink-600',
      rocky: 'bg-emerald-600',
      windows: 'bg-blue-500',
      other: 'bg-slate-500',
    };
    return (
      <div className={`w-8 h-8 rounded-lg flex items-center justify-center text-[10px] font-black text-white shrink-0 shadow-sm ${colors[distro] || colors.other}`}>
        {distro.substring(0, 2).toUpperCase()}
      </div>
    );
  };

  return (
    // 3. Attach the ref to the outer div
    <div className="relative" ref={dropdownRef}>
      <label className="block text-xs font-bold text-gray-700 uppercase mb-2 ml-1">
        Select Image
      </label>
      
      <button
        type="button"
        onClick={() => setIsOpen(!isOpen)}
        className={`w-full flex items-center justify-between px-4 py-3 bg-white border rounded-xl transition-all duration-200 ${
          isOpen ? 'border-blue-500 ring-4 ring-blue-500/10' : 'border-gray-200 hover:border-gray-300 shadow-sm'
        }`}
      >
        <div className="flex items-center gap-3">
          {selectedOs ? (
            <>
              <DistroIcon distro={selectedOs.distro} />
              <div className="text-left">
                <p className="text-sm font-bold text-gray-900 leading-tight">{selectedOs.name}</p>
                <p className="text-[10px] text-gray-400 font-medium">{selectedOs.version}</p>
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
                type="text"
                placeholder="Filter by name..."
                className="w-full pl-9 pr-4 py-2 bg-white border border-gray-200 rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-blue-500/20"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
              />
            </div>
          </div>

          <div className="max-h-60 overflow-y-auto p-2 space-y-1">
            {filteredImages.map((os) => {
              const avail = availability(os.id);
              return (
              <button
                key={os.id}
                type="button"
                disabled={!avail.ok}
                title={avail.ok ? undefined : avail.reason}
                onClick={() => {
                  onSelect(os.id);
                  setIsOpen(false);
                }}
                className={`w-full flex items-center gap-3 p-2 rounded-xl transition-all disabled:opacity-50 disabled:cursor-not-allowed ${
                  value === os.id ? 'bg-blue-50' : 'hover:bg-gray-50'
                }`}
              >
                <DistroIcon distro={os.distro} />
                <div className="text-left flex-1">
                  <p className={`text-sm font-bold ${value === os.id ? 'text-blue-900' : 'text-gray-800'}`}>{os.name}</p>
                  <p className="text-[10px] text-gray-400 font-medium">{os.version}</p>
                </div>
                {!avail.ok && (
                  <span className="text-[10px] font-bold text-amber-700 bg-amber-50 border border-amber-200 rounded-md px-1.5 py-0.5 mr-1 whitespace-nowrap">
                    {avail.reason}
                  </span>
                )}
                {value === os.id && <Check size={14} className="text-blue-600 mr-2" />}
              </button>
              );
            })}
          </div>
          {cloudImages.isError && (
            <p className="px-3 pb-3 text-[10px] text-amber-700 font-medium">Could not check which images are on the node.</p>
          )}
          {cloudImages.data && (
            <p className="px-3 pb-3 text-[10px] text-gray-400 font-medium">
              Images are read from <span className="font-mono">{cloudImages.data.storage}:import/</span> on the node.
            </p>
          )}
        </div>
      )}
    </div>
  );
};

export default OsDropdown;
