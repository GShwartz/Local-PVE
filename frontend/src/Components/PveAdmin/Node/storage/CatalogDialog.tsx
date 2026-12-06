import { useEffect, useId, useMemo, useRef, useState } from 'react';
import { CheckCircle2, Download, Search } from 'lucide-react';
import { usePveAction, type AddAlert } from '../../pveAdminApi';
import { Btn, DataTable, LoadError, Loading, Note, Pill, inputCls, type Column } from '../../ui';
import { api, base, key, useCatalog, type CatalogEntry } from './storageApi';

/*
 * The Proxmox container template catalog (aplinfo, LXC + amd64 only). Each Download runs a Proxmox task on the node;
 * its button stays busy until the task ends, then the CT Templates list reloads and the row says "On this storage".
 * A plain native modal (no form: nothing to submit), closed with Esc, the Close button or a click outside.
 */
const CatalogDialog = ({ node, storage, addAlert, onClose }: {
  node: string; storage: string; addAlert: AddAlert; onClose: () => void;
}) => {
  const ref = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  const searchId = useId();
  const q = useCatalog(node, storage, true);
  const { run, busy } = usePveAction(addAlert);
  const [filter, setFilter] = useState('');
  const closeRef = useRef(onClose);
  closeRef.current = onClose;

  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    const onCancel = (e: Event) => { e.preventDefault(); closeRef.current(); };
    d.addEventListener('cancel', onCancel);
    if (!d.open) d.showModal();
    return () => d.removeEventListener('cancel', onCancel);
  }, []);

  const rows = useMemo(() => {
    const f = filter.trim().toLowerCase();
    const all = q.data?.templates ?? [];
    return f ? all.filter((t) => `${t.template} ${t.headline ?? ''} ${t.os ?? ''} ${t.section ?? ''}`.toLowerCase().includes(f)) : all;
  }, [q.data, filter]);

  const columns: Column<CatalogEntry>[] = [
    {
      key: 'template', label: 'Template',
      render: (t) => (
        <span className="lp-pst-name">
          <span>{t.headline || t.package || t.template}</span>
          <span className="lp-pst-notes font-mono">{t.template}</span>
        </span>
      ),
    },
    { key: 'section', label: 'Section', render: (t) => t.section ?? '—' },
    { key: 'version', label: 'Version', render: (t) => t.version ?? '—' },
  ];

  return (
    <dialog ref={ref} aria-labelledby={titleId} className="lp-pa-dialog lp-pa-dialog-wide"
            onClick={(e) => { e.stopPropagation(); if (e.target === ref.current) onClose(); }}>
      <div className="flex flex-col min-h-0 lp-pst-dialog-inner">
        <h1 id={titleId} className="lp-pa-dialog-title">Container templates for {storage}</h1>
        <div className="lp-pa-dialog-body">
          <div className="lp-pst-toolbar lp-pst-toolbar-flat">
            <label htmlFor={searchId} className="sr-only">Filter templates</label>
            <Search size={14} aria-hidden="true" className="text-gray-400" />
            <input id={searchId} type="search" className={inputCls} placeholder="Filter: debian, alpine, ubuntu…" value={filter}
                   onChange={(e) => setFilter(e.target.value)} />
            {q.data && <span className="lp-pst-count" role="status">{rows.length} of {q.data.templates.length}</span>}
          </div>
          {q.error ? <LoadError error={q.error} what="the template catalog" />
            : q.isLoading ? <Loading what="Loading the catalog…" />
              : q.data?.note ? <Note>{q.data.note}</Note> : (
                <DataTable
                  caption="Template catalog"
                  columns={columns}
                  rows={rows}
                  rowKey={(t) => t.template}
                  empty="Nothing matches the filter."
                  actions={(t) => t.downloaded
                    ? <Pill tone="green"><CheckCircle2 size={11} aria-hidden="true" />On this storage</Pill>
                    : (
                      <Btn size="sm" icon={Download} busy={busy(t.template)} aria-label={`Download ${t.template}`}
                           onClick={() => void run(t.template,
                             () => api.post(`${base(node, storage)}/catalog/download`, { template: t.template }),
                             { node, success: `${t.template} downloaded to ${storage}`, failure: 'Download failed',
                               invalidate: [key(node, storage), ['overview']] })}>
                        Download
                      </Btn>
                    )}
                />
              )}
        </div>
        <div className="lp-pa-dialog-foot">
          <Btn onClick={onClose}>Close</Btn>
        </div>
      </div>
    </dialog>
  );
};

export default CatalogDialog;
