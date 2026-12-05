import { useEffect, useId, useMemo, useRef, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { Download, Loader2, PackageOpen, Search } from 'lucide-react';
import {
  downloadTemplate, errorText, templatesKey, useLxcCatalog, useLxcTemplates, waitForTask, type CatalogEntry,
} from './lxcApi';
import { formatBytes } from './lxcForm';

/*
 * Template card: the container templates already on the node (native radios: arrow keys, one tab stop, `required`
 * for the submit check), a filter when there are many, and the Proxmox template catalog (pveam) to download more
 * into a template storage. A finished download is picked at once.
 */

const SHOW_MAX = 60;

interface Props {
  node: string;
  value: string;
  onChange: (volid: string) => void;
  error?: string;
  addAlert: (message: string, type: string) => void;
}

const TemplatePicker = ({ node, value, onChange, error, addAlert }: Props) => {
  const id = useId();
  const qc = useQueryClient();
  const tq = useLxcTemplates(node);
  const templates = tq.data?.templates ?? [];
  const stores = tq.data?.storages ?? [];
  const [filter, setFilter] = useState('');
  const [catalogOpen, setCatalogOpen] = useState(false);
  const [catFilter, setCatFilter] = useState('');
  const [target, setTarget] = useState('');
  const [downloading, setDownloading] = useState<string | null>(null);
  const [dlError, setDlError] = useState<string | null>(null);
  const cq = useLxcCatalog(node, catalogOpen);
  const firstRadio = useRef<HTMLInputElement>(null);

  useEffect(() => { if (!target && stores[0]) setTarget(stores[0].storage); }, [stores, target]);
  // Nothing on the node: open the catalog straight away.
  useEffect(() => { if (tq.isSuccess && templates.length === 0) setCatalogOpen(true); }, [tq.isSuccess, templates.length]);

  useEffect(() => { firstRadio.current?.setCustomValidity(error ?? ''); }, [error, templates.length]);

  const shown = useMemo(() => {
    const f = filter.trim().toLowerCase();
    const list = f ? templates.filter((t) => `${t.label} ${t.name} ${t.storage}`.toLowerCase().includes(f)) : templates;
    // Keep the picked one visible even when the filter would hide it.
    const picked = templates.find((t) => t.volid === value);
    return picked && !list.includes(picked) ? [picked, ...list] : list;
  }, [templates, filter, value]);

  const catalog = useMemo(() => {
    const f = catFilter.trim().toLowerCase();
    const all = cq.data?.templates ?? [];
    return f ? all.filter((c) => `${c.label} ${c.template} ${c.headline}`.toLowerCase().includes(f)) : all;
  }, [cq.data, catFilter]);
  const have = new Set(templates.map((t) => t.name));

  const download = async (c: CatalogEntry) => {
    if (!target || downloading) return;
    setDownloading(c.template);
    setDlError(null);
    try {
      const upid = await downloadTemplate(node, target, c.template);
      await waitForTask(node, upid, 2000);
      await qc.invalidateQueries({ queryKey: templatesKey(node) });
      onChange(`${target}:vztmpl/${c.template}`);
      addAlert(`Template ${c.label} downloaded to ${target}.`, 'success');
    } catch (e) {
      setDlError(`Downloading ${c.label} failed: ${errorText(e)}`);
    } finally {
      setDownloading(null);
    }
  };

  const groups: { title: string; items: CatalogEntry[] }[] = [
    { title: 'Operating systems', items: catalog.filter((c) => c.section === 'system') },
    { title: 'TurnKey appliances', items: catalog.filter((c) => c.section !== 'system') },
  ].filter((g) => g.items.length);

  return (
    <div className="lp-lxc-card lp-lxc-field">
      <p className="lp-lxc-title" id={`${id}-title`}><PackageOpen size={12} aria-hidden="true" /> Template</p>

      {tq.isLoading && <p className="lp-lxc-hint" role="status"><Loader2 size={12} className="inline animate-spin" aria-hidden="true" /> Loading templates…</p>}
      {tq.isError && <p className="lp-lxc-alert" role="alert">Couldn't list the templates: {errorText(tq.error)}</p>}
      {(tq.data?.errors ?? []).map((e) => <p key={e} className="lp-lxc-hint">{e}</p>)}

      {templates.length > 6 && (
        <div className="lp-lxc-search">
          <Search size={14} aria-hidden="true" />
          <input type="search" value={filter} onChange={(e) => setFilter(e.target.value)} placeholder="Filter templates"
            aria-label="Filter templates" className="lp-lxc-input" />
        </div>
      )}

      {templates.length > 0 && (
        <fieldset className="lp-lxc-tpls" aria-labelledby={`${id}-title`} data-error={`${id}-err`}>
          {shown.slice(0, SHOW_MAX).map((t, i) => (
            <label key={t.volid} className="lp-lxc-tpl">
              <input ref={i === 0 ? firstRadio : undefined} type="radio" name={`${id}-tpl`} value={t.volid}
                checked={value === t.volid} onChange={() => onChange(t.volid)} required data-error={`${id}-err`} />
              <span className="lp-lxc-tpl-main">
                <span className="lp-lxc-tpl-label">{t.label}</span>
                <span className="lp-lxc-tpl-file">{t.name}</span>
              </span>
              <span className="lp-lxc-tpl-meta">{t.storage}{t.size ? ` · ${formatBytes(t.size)}` : ''}</span>
            </label>
          ))}
          {shown.length === 0 && <p className="lp-lxc-hint">No template matches “{filter}”.</p>}
          {shown.length > SHOW_MAX && <p className="lp-lxc-hint">Showing {SHOW_MAX} of {shown.length}. Filter to narrow the list.</p>}
        </fieldset>
      )}
      <span id={`${id}-err`} className="lp-lxc-err"><span role="img" aria-label="Error">⚠</span> {error ?? 'Pick a template.'}</span>
      {tq.isSuccess && templates.length === 0 && (
        <p className="lp-lxc-hint">No container templates on {node} yet. Download one from the Proxmox catalog below.</p>
      )}

      <button type="button" className="lp-lxc-link" aria-expanded={catalogOpen} aria-controls={`${id}-cat`}
        onClick={() => setCatalogOpen((o) => !o)}>
        <Download size={13} aria-hidden="true" /> {catalogOpen ? 'Hide the template catalog' : 'Download more templates'}
      </button>

      {catalogOpen && (
        <div id={`${id}-cat`} className="lp-lxc-cat" role="region" aria-label="Proxmox template catalog">
          {stores.length === 0 && tq.isSuccess ? (
            <p className="lp-lxc-alert">No storage on {node} holds container templates. Allow the “Container template”
              content on a storage in Proxmox (Datacenter → Storage), then try again.</p>
          ) : (
            <div className="lp-lxc-cat-head">
              <label className="lp-lxc-label" htmlFor={`${id}-target`}>Download to</label>
              <select id={`${id}-target`} value={target} onChange={(e) => setTarget(e.target.value)} className="lp-lxc-input lp-lxc-narrow">
                {stores.map((s) => (
                  <option key={s.storage} value={s.storage}>
                    {s.storage}{s.avail !== undefined ? ` (${formatBytes(s.avail)} free)` : ''}
                  </option>
                ))}
              </select>
              <input type="search" value={catFilter} onChange={(e) => setCatFilter(e.target.value)} placeholder="Filter the catalog"
                aria-label="Filter the catalog" className="lp-lxc-input" />
            </div>
          )}
          {cq.isLoading && <p className="lp-lxc-hint" role="status">Loading the catalog…</p>}
          {cq.isError && <p className="lp-lxc-alert" role="alert">Couldn't read the catalog: {errorText(cq.error)}</p>}
          {cq.data?.note && <p className="lp-lxc-hint">{cq.data.note}</p>}
          {dlError && <p className="lp-lxc-alert" role="alert">{dlError}</p>}
          <div className="lp-lxc-cat-list">
            {groups.map((g) => (
              <section key={g.title} aria-label={g.title}>
                <h3 className="lp-lxc-cat-group">{g.title}</h3>
                <ul>
                  {g.items.slice(0, SHOW_MAX).map((c) => {
                    const busy = downloading === c.template;
                    const there = have.has(c.template);
                    return (
                      <li key={c.template} className="lp-lxc-cat-item">
                        <span className="lp-lxc-tpl-main">
                          <span className="lp-lxc-tpl-label">{c.label}</span>
                          <span className="lp-lxc-tpl-file">{c.headline || c.template}</span>
                        </span>
                        {there ? (
                          <span className="lp-lxc-tpl-meta">On the node</span>
                        ) : (
                          <button type="button" className="lp-lxc-btn" onClick={() => download(c)}
                            disabled={!target || (!!downloading && !busy)} aria-busy={busy || undefined}
                            aria-label={`Download ${c.label}`}>
                            {busy ? <><Loader2 size={13} className="animate-spin" aria-hidden="true" /> Downloading…</>
                              : <><Download size={13} aria-hidden="true" /> Download</>}
                          </button>
                        )}
                      </li>
                    );
                  })}
                </ul>
              </section>
            ))}
            {cq.isSuccess && catalog.length === 0 && !cq.data?.note && <p className="lp-lxc-hint">Nothing matches “{catFilter}”.</p>}
          </div>
        </div>
      )}
    </div>
  );
};

export default TemplatePicker;
