// IsoPicker.tsx — searchable picker for the ISOs on a node (hundreds are fine: filtered in memory, at most
// MAX_ROWS rendered). A trigger button opens a popup with a combobox input that drives a listbox through
// aria-activedescendant, so focus stays in the input while the arrow keys move through the options.
import { useEffect, useId, useMemo, useRef, useState } from 'react';
import { ChevronDown, Disc, Search, Wand2 } from 'lucide-react';
import { NodeIso } from '../../../types';
import { formatSize } from './isoCatalog';

interface IsoPickerProps {
  isos: NodeIso[] | undefined;
  loading: boolean;
  error: boolean;
  value: string;
  onChange: (volid: string) => void;
}

const MAX_ROWS = 200;

const IsoPicker = ({ isos, loading, error, value, onChange }: IsoPickerProps) => {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState('');
  const [active, setActive] = useState(0);
  const rootRef = useRef<HTMLDivElement>(null);
  const listRef = useRef<HTMLUListElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const baseId = useId();
  const listId = `${baseId}-list`;

  const sorted = useMemo(() => [...(isos ?? [])].sort((a, b) => {
    const ra = a.os?.role === 'os' ? 0 : 1, rb = b.os?.role === 'os' ? 0 : 1;
    if (ra !== rb) return ra - rb;
    return (a.os?.name ?? a.name).localeCompare(b.os?.name ?? b.name, undefined, { numeric: true }) || a.name.localeCompare(b.name);
  }), [isos]);

  const filtered = useMemo(() => {
    const words = query.trim().toLowerCase().split(/\s+/).filter(Boolean);
    if (!words.length) return sorted;
    return sorted.filter(i => {
      const hay = `${i.name} ${i.storage} ${i.os?.name ?? ''} ${i.os?.family_label ?? ''} ${i.os?.version ?? ''} ${i.os?.unattended ? 'unattended' : ''}`.toLowerCase();
      return words.every(w => hay.includes(w));
    });
  }, [sorted, query]);
  const shown = filtered.slice(0, MAX_ROWS);
  const selected = sorted.find(i => i.volid === value);

  useEffect(() => { setActive(0); }, [query]);
  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener('mousedown', onDown);
    return () => document.removeEventListener('mousedown', onDown);
  }, [open]);
  useEffect(() => {
    listRef.current?.querySelector<HTMLElement>(`[data-index="${active}"]`)?.scrollIntoView({ block: 'nearest' });
  }, [active, open]);

  const pick = (iso: NodeIso) => {
    onChange(iso.volid);
    setOpen(false);
    setQuery('');
    triggerRef.current?.focus();
  };

  const onKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'ArrowDown') { e.preventDefault(); setActive(a => Math.min(a + 1, shown.length - 1)); }
    else if (e.key === 'ArrowUp') { e.preventDefault(); setActive(a => Math.max(a - 1, 0)); }
    else if (e.key === 'Home') { e.preventDefault(); setActive(0); }
    else if (e.key === 'End') { e.preventDefault(); setActive(Math.max(shown.length - 1, 0)); }
    else if (e.key === 'Enter') { e.preventDefault(); if (shown[active]) pick(shown[active]); }
    else if (e.key === 'Escape') {
      // Close only the picker, not the whole Create VM form (it listens for Escape on window).
      e.preventDefault(); e.stopPropagation(); setOpen(false); triggerRef.current?.focus();
    }
  };

  const placeholder = loading ? 'Loading ISOs from the node…'
    : error ? 'Could not list ISOs on the node'
    : sorted.length ? 'Choose an ISO on the node…'
    : 'No ISOs on the node: upload one';

  return (
    <div className="relative" ref={rootRef}>
      <button
        ref={triggerRef}
        type="button"
        aria-haspopup="listbox"
        aria-expanded={open}
        disabled={loading || error || !sorted.length}
        onClick={() => setOpen(o => !o)}
        data-testid="iso-picker"
        className={`w-full flex items-center gap-3 px-4 py-2.5 bg-white border rounded-xl text-left transition-all disabled:cursor-not-allowed disabled:bg-gray-50 ${
          open ? 'border-blue-500 ring-4 ring-blue-500/10' : 'border-gray-200 hover:border-gray-300 shadow-sm'
        }`}
      >
        <Disc size={18} className="text-gray-400 shrink-0" aria-hidden />
        <span className="flex-1 min-w-0">
          {selected ? (
            <>
              <span className="block text-sm font-bold text-gray-900 truncate">{selected.os?.name ?? selected.name}</span>
              <span className="block text-[10px] text-gray-500 font-medium truncate">
                {selected.name} · {selected.storage}{selected.size ? ` · ${formatSize(selected.size)}` : ''}
              </span>
            </>
          ) : (
            <span className="text-sm text-gray-400 font-medium">{placeholder}</span>
          )}
        </span>
        {selected?.os?.unattended && (
          <span className="inline-flex items-center gap-1 text-[10px] font-bold text-emerald-700 bg-emerald-50 border border-emerald-200 rounded-md px-1.5 py-0.5 whitespace-nowrap">
            <Wand2 size={10} aria-hidden /> Unattended
          </span>
        )}
        <ChevronDown size={18} className={`text-gray-400 shrink-0 transition-transform ${open ? 'rotate-180' : ''}`} aria-hidden />
      </button>

      {open && (
        <div className="absolute z-[60] mt-2 w-full bg-white border border-gray-300 rounded-2xl shadow-2xl overflow-hidden animate-in fade-in zoom-in-95 duration-150 origin-top">
          <div className="p-3 border-b border-gray-100">
            <div className="relative">
              <Search className="absolute left-3 top-1/2 -translate-y-1/2 text-gray-400" size={14} aria-hidden />
              <input
                autoFocus
                type="text"
                role="combobox"
                aria-expanded="true"
                aria-controls={listId}
                aria-autocomplete="list"
                aria-label="Filter ISOs"
                aria-activedescendant={shown[active] ? `${baseId}-opt-${active}` : undefined}
                placeholder={`Filter ${sorted.length} ISO${sorted.length === 1 ? '' : 's'} by OS, version or file…`}
                value={query}
                onChange={e => setQuery(e.target.value)}
                onKeyDown={onKeyDown}
                className="w-full pl-9 pr-4 py-2 bg-white border border-gray-200 rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-blue-500/20"
              />
            </div>
          </div>
          <ul ref={listRef} id={listId} role="listbox" aria-label="ISOs on the node" className="max-h-72 overflow-y-auto p-2 space-y-1">
            {shown.map((iso, i) => {
              const os = iso.os;
              const isSel = iso.volid === value;
              return (
                <li
                  key={iso.volid}
                  id={`${baseId}-opt-${i}`}
                  data-index={i}
                  role="option"
                  aria-selected={isSel}
                  onMouseDown={e => e.preventDefault()}
                  onClick={() => pick(iso)}
                  onMouseMove={() => setActive(i)}
                  className={`flex items-center gap-3 px-3 py-2 rounded-xl cursor-pointer ${
                    i === active ? 'bg-blue-50 ring-1 ring-blue-200' : isSel ? 'bg-gray-50' : ''
                  }`}
                >
                  <span className="flex-1 min-w-0">
                    <span className={`block text-sm font-bold truncate ${isSel ? 'text-blue-900' : 'text-gray-800'}`}>{os?.name ?? iso.name}</span>
                    <span className="block text-[10px] text-gray-500 font-medium truncate">
                      {iso.name} · {iso.storage}{iso.size ? ` · ${formatSize(iso.size)}` : ''}
                    </span>
                  </span>
                  {os?.role === 'drivers' && <span className="text-[10px] font-bold text-gray-600 bg-gray-100 border border-gray-200 rounded-md px-1.5 py-0.5">Drivers</span>}
                  {os?.arch && os.arch !== 'amd64' && <span className="text-[10px] font-bold text-gray-600 bg-gray-100 border border-gray-200 rounded-md px-1.5 py-0.5">{os.arch}</span>}
                  {os?.unattended && (
                    <span className="inline-flex items-center gap-1 text-[10px] font-bold text-emerald-700 bg-emerald-50 border border-emerald-200 rounded-md px-1.5 py-0.5 whitespace-nowrap">
                      <Wand2 size={10} aria-hidden /> Unattended
                    </span>
                  )}
                </li>
              );
            })}
            {!shown.length && <li className="px-3 py-3 text-xs text-gray-500" role="presentation">No ISO matches “{query}”.</li>}
          </ul>
          {filtered.length > shown.length && (
            <p className="px-4 pb-3 text-[10px] text-gray-500 font-medium">Showing {shown.length} of {filtered.length}. Type to narrow the list.</p>
          )}
        </div>
      )}
    </div>
  );
};

export default IsoPicker;
