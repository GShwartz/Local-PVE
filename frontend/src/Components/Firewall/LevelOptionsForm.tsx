import { useEffect, useId, useState } from 'react';
import styles from '../../CSS/ExpandedArea.module.css';
import { Spinner } from '../TableComponents/ExpandedRow/Firewall/FirewallControls';
import { ACTIONS, LOG_LEVELS } from '../TableComponents/ExpandedRow/Firewall/firewallUtils';

/*
 * Options of the datacenter or a node firewall, from a list of fields. The on/off switch is in
 * the panel header (it saves at once and may ask first); everything here saves with the button.
 * Switches are three-way ("Proxmox default", On, Off): an option Proxmox has no value for uses
 * its built-in default, and choosing "Proxmox default" clears it again.
 */
export type OptionField =
  | { key: string; label: string; kind: 'policy'; def: (typeof ACTIONS)[number]; hint?: string }
  | { key: string; label: string; kind: 'log'; hint?: string }
  | { key: string; label: string; kind: 'bool'; hint?: string; defLabel?: string };

type Draft = Record<string, string>;

const toDraft = (fields: OptionField[], o: Record<string, string | number>): Draft =>
  Object.fromEntries(fields.map((f) => {
    const v = o[f.key];
    if (f.kind === 'policy') return [f.key, v === undefined ? f.def : String(v)];
    if (f.kind === 'bool') return [f.key, v === undefined ? '' : String(Number(v) ? 1 : 0)];
    return [f.key, v === undefined ? '' : String(v)];
  }));

const selectCls = 'w-full px-2.5 py-1.5 bg-white border border-gray-300 rounded-md text-sm text-gray-900 focus:ring-2 focus:ring-blue-500/30 focus:border-blue-500 disabled:opacity-60';

const LevelOptionsForm = ({
  fields, options, isAdmin, saving, onSave,
}: {
  fields: OptionField[];
  options: Record<string, string | number>;
  isAdmin: boolean;
  saving: boolean;
  /** Only the changed keys: numbers for switches, "" to clear a switch or log level. */
  onSave: (changes: Record<string, string | number>) => void;
}) => {
  const id = useId();
  const serverJson = JSON.stringify(options);
  const [draft, setDraft] = useState<Draft>(() => toDraft(fields, options));
  // Reset the draft when Proxmox's options change (after a save, or someone else's edit).
  useEffect(() => setDraft(toDraft(fields, options)), [serverJson]); // eslint-disable-line react-hooks/exhaustive-deps

  const base = toDraft(fields, options);
  const changes: Record<string, string | number> = {};
  fields.forEach((f) => {
    const v = draft[f.key];
    if (v === base[f.key]) return;
    changes[f.key] = f.kind === 'bool' && v !== '' ? Number(v) : v;
  });
  const dirty = Object.keys(changes).length > 0;

  return (
    <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); if (dirty) onSave(changes); }}>
      <div className="grid gap-3 grid-cols-[repeat(auto-fit,minmax(11rem,1fr))]">
        {fields.map((f) => (
          <div key={f.key}>
            <label htmlFor={`${id}-${f.key}`} className="block text-xs font-semibold text-gray-600 mb-1">{f.label}</label>
            <select
              id={`${id}-${f.key}`}
              className={selectCls}
              value={draft[f.key]}
              disabled={!isAdmin || saving}
              aria-describedby={f.hint ? `${id}-${f.key}-hint` : undefined}
              onChange={(e) => setDraft((d) => ({ ...d, [f.key]: e.target.value }))}
            >
              {f.kind === 'policy' && ACTIONS.map((a) => <option key={a} value={a}>{a}</option>)}
              {f.kind === 'log' && (
                <>
                  <option value="">default (nolog)</option>
                  {LOG_LEVELS.map((l) => <option key={l} value={l}>{l}</option>)}
                </>
              )}
              {f.kind === 'bool' && (
                <>
                  <option value="">{f.defLabel ?? 'Proxmox default'}</option>
                  <option value="1">On</option>
                  <option value="0">Off</option>
                </>
              )}
            </select>
            {f.hint && <p id={`${id}-${f.key}-hint`} className="mt-1 text-xs text-gray-500">{f.hint}</p>}
          </div>
        ))}
      </div>

      {isAdmin && (
        <div className="flex items-center gap-2">
          <button
            type="submit"
            disabled={!dirty || saving}
            className={`${styles.button} ${!dirty || saving ? styles['button-disabled'] : styles['button-blue']}`}
          >
            {saving ? <><Spinner /> Saving…</> : 'Save options'}
          </button>
          {dirty && !saving && (
            <button type="button" onClick={() => setDraft(base)} className="text-xs font-medium text-gray-500 hover:text-gray-800 px-2 py-1">
              Discard
            </button>
          )}
        </div>
      )}
    </form>
  );
};

export default LevelOptionsForm;
