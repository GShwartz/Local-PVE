import { useEffect, useId, useMemo, useRef, useState, type ReactNode, type RefObject } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Bot, RotateCcw, Save, Undo2 } from 'lucide-react';
import '../../CSS/agent-settings.css';
import { useAccess } from '../../access';
import {
  agentConfigKey, agentErrorText, agentsKey, fetchAgents, putAgentConfig,
  type Agent, type AgentConfig, type HistoryRecorderConfig, type ScreenshotWatcherConfig,
} from '../Agents/agentsApi';
import {
  agentSettingsAgentKey, agentSettingsKey, fetchAgentSettings, fetchGlobalAgentSettings, putAgentOverrides,
  putGlobalAgentSettings, type AgentActionSettings, type AgentOverrides, type AgentSettingsReply,
  type GlobalAgentSettings, type SectionId,
} from '../Agents/agentSettingsApi';

/*
 * Settings → Agents (Phase 4): defaults for the agents' actions.
 *
 * - "All agents" edits the global defaults (every field, plus an optional global screenshot watcher that agents
 *   without their own watcher get pushed).
 * - Picking one agent edits its overrides: every field can inherit (blank / "Inherit") or override; its screenshot
 *   watcher is either the global one or its own (the per-agent config, PUT /agents/{id}/config).
 *
 * The backend fills a parameter an action is sent without (explicit values win), and the agent cards pre-fill their
 * controls from the effective settings. Editing is admin-only (the backend checks too).
 */

type Kind = 'enum' | 'int' | 'bool' | 'text';

interface FieldDef {
  key: string;
  label: string;
  hint?: string;
  kind: Kind;
  options?: { value: string; label: string }[];
  /** enum whose values are numbers */
  numeric?: boolean;
  min?: number;
  max?: number;
  unit?: string;
  maxLength?: number;
  mono?: boolean;
  /** Only for agents on this OS (hidden when editing an agent on the other one). */
  os?: 'windows' | 'linux';
}

interface GroupDef {
  id: SectionId;
  title: string;
  /** The action(s) the defaults apply to. */
  action: string;
  windowsOnly?: boolean;
  fields: FieldDef[];
}

const GROUPS: GroupDef[] = [
  {
    id: 'shell', title: 'Command shell', action: 'shell.run', fields: [
      { key: 'windows_shell', label: 'Windows shell', kind: 'enum', os: 'windows',
        options: [{ value: 'powershell', label: 'PowerShell' }, { value: 'cmd', label: 'cmd' }] },
      { key: 'linux_shell', label: 'Linux shell', kind: 'enum', os: 'linux',
        options: [{ value: 'bash', label: 'bash' }, { value: 'sh', label: 'sh' }] },
      { key: 'timeout_s', label: 'Time limit', kind: 'int', min: 1, max: 3600, unit: 's', hint: 'The command is stopped after this many seconds.' },
    ],
  },
  {
    id: 'script', title: 'Run a script', action: 'script.run', fields: [
      { key: 'windows_interpreter', label: 'Windows interpreter', kind: 'enum', os: 'windows',
        options: [{ value: 'powershell', label: 'PowerShell' }, { value: 'cmd', label: 'Batch (cmd)' }, { value: 'python', label: 'Python' }] },
      { key: 'linux_interpreter', label: 'Linux interpreter', kind: 'enum', os: 'linux',
        options: [{ value: 'bash', label: 'bash' }, { value: 'sh', label: 'sh' }, { value: 'python', label: 'Python' }] },
      { key: 'timeout_s', label: 'Time limit', kind: 'int', min: 1, max: 3600, unit: 's' },
    ],
  },
  {
    id: 'message', title: 'Popup message', action: 'message.show', windowsOnly: true, fields: [
      { key: 'title', label: 'Title', kind: 'text', maxLength: 200 },
      { key: 'buttons', label: 'Buttons', kind: 'enum', options: [{ value: 'ok', label: 'OK' }, { value: 'yesno', label: 'Yes / No' }] },
      { key: 'timeout_s', label: 'Auto-close after', kind: 'int', min: 0, max: 86400, unit: 's', hint: '0 = never; the popup waits for the user.' },
    ],
  },
  {
    id: 'files', title: 'Files', action: 'fs.list / fs.write', fields: [
      { key: 'windows_start_path', label: 'Windows start folder', kind: 'text', maxLength: 1024, mono: true, os: 'windows' },
      { key: 'linux_start_path', label: 'Linux start folder', kind: 'text', maxLength: 1024, mono: true, os: 'linux' },
      { key: 'upload_overwrite', label: 'Uploads replace an existing file', kind: 'bool', hint: 'When off, an upload onto an existing file fails.' },
    ],
  },
  {
    id: 'power', title: 'Power', action: 'power.reboot', fields: [
      { key: 'reboot_delay_s', label: 'Reboot delay', kind: 'int', min: 0, max: 3600, unit: 's' },
    ],
  },
  {
    id: 'screenshot', title: 'Screenshot', action: 'screenshot', fields: [
      { key: 'monitor', label: 'Monitor', kind: 'enum', numeric: true, options: [
        { value: '1', label: 'Primary monitor' }, { value: '0', label: 'All monitors' },
        { value: '2', label: 'Monitor 2' }, { value: '3', label: 'Monitor 3' }, { value: '4', label: 'Monitor 4' }] },
    ],
  },
  {
    id: 'netscan', title: 'Network scan', action: 'net.scan', fields: [
      { key: 'resolve_names', label: 'Look up host names', kind: 'bool', hint: 'Slower: a reverse DNS lookup per device.' },
    ],
  },
  {
    id: 'apps', title: 'Applications', action: 'apps.execute', windowsOnly: true, fields: [
      { key: 'execute_in_user_session', label: 'Run programs on the user’s desktop', kind: 'bool', hint: 'When off, programs run hidden as SYSTEM.' },
    ],
  },
  {
    id: 'rdp', title: 'Remote Desktop', action: 'rdp.enable', windowsOnly: true, fields: [
      { key: 'include_current_user', label: 'Also allow the signed-in user', kind: 'bool' },
    ],
  },
  {
    id: 'tray', title: 'Tray icon updates', action: 'Update now', windowsOnly: true, fields: [
      { key: 'allow_update', label: 'Users may update the agent from the tray icon', kind: 'bool',
        hint: 'Off by default: anyone signed in to the machine could start it. When off, “Check for updates” still reports a new version and tells the user to ask an administrator. Tray updates and refusals go to the audit log. Agent 2.5.1+.' },
    ],
  },
];

type Draft = Record<string, string>;
const fid = (section: string, key: string) => `${section}.${key}`;

const valueText = (f: FieldDef, v: unknown): string => {
  if (v === undefined || v === null) return '';
  if (f.kind === 'bool') return v ? 'On' : 'Off';
  if (f.kind === 'enum') return f.options?.find((o) => o.value === String(v))?.label ?? String(v);
  if (f.kind === 'int') return `${v}${f.unit ? ` ${f.unit}` : ''}`;
  return String(v);
};

const toDraft = (src: AgentOverrides | AgentActionSettings | undefined): Draft => {
  const d: Draft = {};
  for (const g of GROUPS) {
    for (const f of g.fields) {
      const v = (src as Record<string, Record<string, unknown> | undefined> | undefined)?.[g.id]?.[f.key];
      d[fid(g.id, f.key)] = v === undefined || v === null ? '' : String(v);
    }
  }
  return d;
};

const fromDraft = (d: Draft, agentMode: boolean): Record<string, Record<string, unknown>> => {
  const out: Record<string, Record<string, unknown>> = {};
  for (const g of GROUPS) {
    for (const f of g.fields) {
      const raw = d[fid(g.id, f.key)] ?? '';
      if (agentMode && raw === '') continue;
      let v: unknown = raw;
      if (f.kind === 'int' || f.numeric) v = Number(raw);
      else if (f.kind === 'bool') v = raw === 'true';
      else if (f.kind === 'text') v = raw.trim();
      (out[g.id] ??= {})[f.key] = v;
    }
  }
  return out;
};

// ── screenshot watcher ────────────────────────────────────────────────────────

interface WatcherDraft { use: boolean; enabled: boolean; thresholds: string; active: string; minInterval: string; dir: string }
const DEFAULT_WATCHER: ScreenshotWatcherConfig = {
  enabled: true, thresholds_s: [30, 60, 120], active_delay_s: 1, min_interval_s: 5, dir: 'C:\\lpve-agent\\screenshots',
};
const watcherDraft = (use: boolean, w: ScreenshotWatcherConfig | null | undefined): WatcherDraft => {
  const c = w ?? DEFAULT_WATCHER;
  return { use, enabled: c.enabled, thresholds: c.thresholds_s.join(', '), active: String(c.active_delay_s),
    minInterval: String(c.min_interval_s), dir: c.dir };
};
const parseThresholds = (s: string) => s.split(',').map((x) => x.trim()).filter(Boolean).map(Number);
const thresholdsError = (s: string): string => {
  const list = parseThresholds(s);
  if (!list.length || list.length > 8 || list.some((n) => !Number.isInteger(n) || n < 5 || n > 3600)) {
    return 'Enter 1 to 8 whole numbers of seconds from 5 to 3600, separated by commas.';
  }
  return '';
};
const watcherFromDraft = (w: WatcherDraft): ScreenshotWatcherConfig => ({
  enabled: w.enabled, thresholds_s: [...new Set(parseThresholds(w.thresholds))].sort((a, b) => a - b),
  active_delay_s: Number(w.active), min_interval_s: Number(w.minInterval), dir: w.dir.trim(),
});

// ── terminal history recorder (§16) ────────────────────────────────────────────

interface RecorderDraft { use: boolean; enabled: boolean; interval: string }
const RECORDER_INTERVALS = [30, 60, 300, 900, 3600];
const DEFAULT_RECORDER: HistoryRecorderConfig = { enabled: true, interval_s: 300 };
const recorderDraft = (use: boolean, r: HistoryRecorderConfig | null | undefined): RecorderDraft => {
  const c = r ?? DEFAULT_RECORDER;
  return { use, enabled: c.enabled, interval: String(c.interval_s) };
};
const recorderFromDraft = (r: RecorderDraft): HistoryRecorderConfig => ({
  enabled: r.enabled, interval_s: Number(r.interval) || DEFAULT_RECORDER.interval_s,
});
const recorderIntervalLabel = (s: number) => (s < 60 ? `${s} s` : s < 3600 ? `${s / 60} min` : `${s / 3600} h`);

// ── :user-invalid ↔ aria-invalid ──────────────────────────────────────────────

/**
 * Keeps aria-invalid and the error link (the id in data-error, listed in aria-describedby only while shown) in step
 * with :user-invalid, which matches only after the user left a field or tried to save. One polite live region
 * announces a new error on blur; after a failed save the browser focuses the first invalid field instead.
 */
export const useUserInvalidAria = (form: RefObject<HTMLFormElement>, announcer: RefObject<HTMLDivElement>) => {
  useEffect(() => {
    const root = form.current;
    if (!root) return;
    const announced = new WeakSet<Element>();
    let timer: number | undefined;
    const link = (el: HTMLElement, shown: boolean) => {
      const errId = el.dataset.error;
      if (!errId) return;
      const ids = (el.getAttribute('aria-describedby') ?? '').split(/\s+/).filter((i) => i && i !== errId);
      if (shown) ids.push(errId);
      if (ids.length) el.setAttribute('aria-describedby', ids.join(' '));
      else el.removeAttribute('aria-describedby');
    };
    const sync = (t: EventTarget | null, announce: boolean) => {
      const el = t as HTMLInputElement | null;
      if (!el?.matches?.('input, select, textarea')) return;
      const invalid = el.matches(':user-invalid');
      el.setAttribute('aria-invalid', invalid ? 'true' : 'false');
      link(el, invalid);
      const region = announcer.current;
      if (invalid && announce && !announced.has(el) && region) {
        announced.add(el);
        const msg = el.dataset.error ? document.getElementById(el.dataset.error)?.textContent ?? '' : '';
        const label = el.labels?.[0]?.textContent ?? '';
        window.clearTimeout(timer);
        region.textContent = '';
        timer = window.setTimeout(() => { region.textContent = `${label}: ${msg}`.trim(); }, 500);
      } else if (!invalid) {
        announced.delete(el);
      }
    };
    root.querySelectorAll('input, select, textarea').forEach((el) => sync(el, false));
    const onBlur = (e: Event) => sync(e.target, true);
    const onInput = (e: Event) => sync(e.target, false);
    const onInvalid = (e: Event) => { announced.add(e.target as Element); sync(e.target, false); };
    root.addEventListener('blur', onBlur, true);
    root.addEventListener('input', onInput);
    root.addEventListener('change', onBlur, true);
    root.addEventListener('invalid', onInvalid, true);
    return () => {
      window.clearTimeout(timer);
      root.removeEventListener('blur', onBlur, true);
      root.removeEventListener('input', onInput);
      root.removeEventListener('change', onBlur, true);
      root.removeEventListener('invalid', onInvalid, true);
    };
  }, [form, announcer]);
};

// ── field ─────────────────────────────────────────────────────────────────────

const FieldRow = ({
  id, f, value, onChange, agentMode, inherited, overridden,
}: {
  id: string; f: FieldDef; value: string; onChange: (v: string) => void;
  agentMode: boolean; inherited: unknown; overridden: boolean;
}) => {
  const hintId = f.hint ? `${id}-hint` : undefined;
  const errId = `${id}-err`;
  const inheritText = valueText(f, inherited);
  let control: ReactNode;
  let err = '';
  if (f.kind === 'enum' || (f.kind === 'bool' && agentMode)) {
    const opts = f.kind === 'bool' ? [{ value: 'true', label: 'On' }, { value: 'false', label: 'Off' }] : f.options ?? [];
    control = (
      <select id={id} value={value} onChange={(e) => onChange(e.target.value)} aria-describedby={hintId} className="lp-as-input">
        {agentMode && <option value="">Inherit ({inheritText})</option>}
        {opts.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
      </select>
    );
  } else if (f.kind === 'bool') {
    control = (
      <input id={id} type="checkbox" checked={value === 'true'} onChange={(e) => onChange(e.target.checked ? 'true' : 'false')}
        aria-describedby={hintId} className="lp-as-check" />
    );
  } else if (f.kind === 'int') {
    err = `Enter a whole number from ${f.min} to ${f.max}${agentMode ? ', or leave it blank to inherit' : ''}.`;
    control = (
      <span className="lp-as-unit">
        <input id={id} type="number" inputMode="numeric" step={1} min={f.min} max={f.max} required={!agentMode}
          value={value} onChange={(e) => onChange(e.target.value)} placeholder={agentMode ? `Inherit (${inheritText})` : undefined}
          aria-describedby={hintId} data-error={errId} className="lp-as-input lp-as-num" />
        {f.unit && <span aria-hidden="true">{f.unit}</span>}
      </span>
    );
  } else {
    err = agentMode ? `Up to ${f.maxLength} characters, or blank to inherit.` : `Enter a value (up to ${f.maxLength} characters).`;
    control = (
      <input id={id} type="text" required={!agentMode} maxLength={f.maxLength} pattern={agentMode ? undefined : '.*\\S.*'}
        value={value} onChange={(e) => onChange(e.target.value)} spellCheck={false} autoCapitalize="off"
        placeholder={agentMode ? `Inherit (${inheritText})` : undefined}
        aria-describedby={hintId} data-error={errId} className={`lp-as-input ${f.mono ? 'font-mono' : ''}`} />
    );
  }
  return (
    <div className={`lp-as-field ${f.kind === 'bool' && !agentMode ? 'lp-as-field-check' : ''}`}>
      <label htmlFor={id} className="lp-as-label">
        {f.label}
        {agentMode && overridden && <span className="lp-as-badge">Overridden</span>}
      </label>
      {f.hint && <span id={hintId} className="lp-as-hint">{f.hint}</span>}
      {control}
      {err && <span id={errId} className="lp-as-err"><span role="img" aria-label="Error">⚠</span> {err}</span>}
    </div>
  );
};

// ── form ──────────────────────────────────────────────────────────────────────

interface FormProps {
  agent: Agent | null;
  global: GlobalAgentSettings;
  builtin: AgentActionSettings;
  agentData?: AgentSettingsReply;
  readOnly: boolean;
  addAlert: (msg: string, type: string) => void;
}

const SettingsForm = ({ agent, global, builtin, agentData, readOnly, addAlert }: FormProps) => {
  const uid = useId();
  const qc = useQueryClient();
  const agentMode = agent !== null;
  const formRef = useRef<HTMLFormElement>(null);
  const announcerRef = useRef<HTMLDivElement>(null);
  useUserInvalidAria(formRef, announcerRef);

  const initialDraft = useMemo(
    () => (agentMode ? toDraft(agentData?.overrides) : toDraft(global)),
    [agentMode, agentData, global],
  );
  const initialWatcher = useMemo(() => (agentMode
    ? watcherDraft(agentData?.watcher.source === 'agent', agentData?.watcher.config ?? global.screenshot_watcher)
    : watcherDraft(!!global.screenshot_watcher, global.screenshot_watcher)), [agentMode, agentData, global]);
  const initialRecorder = useMemo(() => (agentMode
    ? recorderDraft(agentData?.recorder.source === 'agent', agentData?.recorder.config ?? global.history_recorder)
    : recorderDraft(!!global.history_recorder, global.history_recorder)), [agentMode, agentData, global]);

  const [draft, setDraft] = useState<Draft>(initialDraft);
  const [w, setW] = useState<WatcherDraft>(initialWatcher);
  const [r, setR] = useState<RecorderDraft>(initialRecorder);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const thresholdsRef = useRef<HTMLInputElement>(null);

  const draftDirty = JSON.stringify(draft) !== JSON.stringify(initialDraft);
  const watcherDirty = JSON.stringify(w) !== JSON.stringify(initialWatcher);
  const recorderDirty = JSON.stringify(r) !== JSON.stringify(initialRecorder);
  const configDirty = watcherDirty || recorderDirty;  // both live in the agent's pushed config
  const dirty = draftDirty || configDirty;
  const os = agent?.os;
  const showWatcher = !agentMode || os === 'windows';

  useEffect(() => {
    thresholdsRef.current?.setCustomValidity(w.use ? thresholdsError(w.thresholds) : '');
  }, [w.use, w.thresholds]);

  const set = (k: string, v: string) => setDraft((d) => ({ ...d, [k]: v }));
  const setWatch = (patch: Partial<WatcherDraft>) => setW((cur) => ({ ...cur, ...patch }));
  const setRec = (patch: Partial<RecorderDraft>) => setR((cur) => ({ ...cur, ...patch }));

  const save = async () => {
    if (readOnly || saving || !dirty) return;
    setError(null);
    setSaving(true);
    try {
      if (!agent) {
        const body: Partial<GlobalAgentSettings> = fromDraft(draft, false) as unknown as Partial<GlobalAgentSettings>;
        if (w.use) body.screenshot_watcher = watcherFromDraft(w);
        if (r.use) body.history_recorder = recorderFromDraft(r);
        const res = await putGlobalAgentSettings(body);
        addAlert(res.pushed
          ? `Agents settings saved and sent to ${res.pushed} online agent${res.pushed === 1 ? '' : 's'}.`
          : 'Agents settings saved.', 'success');
      } else {
        const res = draftDirty ? await putAgentOverrides(agent.id, fromDraft(draft, true) as AgentOverrides) : null;
        if (configDirty) {
          // The pushed config holds both the watcher and the recorder: send them together so saving one
          // doesn't drop the other.
          const cfg: AgentConfig = {};
          if (w.use) cfg.screenshot_watcher = watcherFromDraft(w);
          if (r.use) cfg.history_recorder = recorderFromDraft(r);
          await putAgentConfig(agent.id, cfg);
          void qc.invalidateQueries({ queryKey: agentConfigKey(agent.id) });
        }
        addAlert(`Settings for ${agent.name} saved${res?.pushed ? ' and sent to the agent' : ''}.`, 'success');
      }
      await qc.invalidateQueries({ queryKey: agentSettingsKey });
    } catch (err) {
      const text = agentErrorText(err);
      setError(text);
      addAlert(`Agents settings: ${text}`, 'error');
    } finally {
      setSaving(false);
    }
  };

  const groups = GROUPS.filter((g) => !agentMode || !g.windowsOnly || os === 'windows');

  return (
    <form ref={formRef} onSubmit={(e) => { e.preventDefault(); void save(); }} aria-busy={saving || undefined}>
      <div ref={announcerRef} aria-live="polite" className="sr-only" />
      <fieldset disabled={readOnly || saving} className="lp-as-grid">
        {groups.map((g) => {
          // macOS agents (2.7.0) take the Linux shell/interpreter/start-folder defaults, as the backend does.
          const fields = g.fields.filter((f) => !agentMode || !f.os || f.os === (os === 'macos' ? 'linux' : os));
          return (
            <fieldset key={g.id} className="lp-as-group">
              <legend>{g.title} <code>{g.action}</code></legend>
              {fields.map((f) => {
                const k = fid(g.id, f.key);
                return (
                  <FieldRow key={k} id={`${uid}-${g.id}-${f.key}`} f={f} value={draft[k] ?? ''} onChange={(v) => set(k, v)}
                    agentMode={agentMode} inherited={(global as unknown as Record<string, Record<string, unknown>>)[g.id]?.[f.key]}
                    overridden={(draft[k] ?? '') !== ''} />
                );
              })}
            </fieldset>
          );
        })}

        {showWatcher && (
          <fieldset className="lp-as-group lp-as-wide">
            <legend>Screenshot watcher <code>Windows</code></legend>
            {agentMode ? (
              <div className="lp-as-radios" role="radiogroup" aria-label="Watcher for this agent">
                <label><input type="radio" name={`${uid}-wsrc`} checked={!w.use} onChange={() => setWatch({ use: false })} />
                  Use the global default{' '}
                  <span className="lp-as-hint-inline">
                    ({global.screenshot_watcher ? (global.screenshot_watcher.enabled ? 'on' : 'off') : 'none set: no watcher'})
                  </span>
                </label>
                <label><input type="radio" name={`${uid}-wsrc`} checked={w.use} onChange={() => setWatch({ use: true })} />
                  This agent's own watcher
                </label>
              </div>
            ) : (
              <div className="lp-as-field lp-as-field-check">
                <label htmlFor={`${uid}-wuse`} className="lp-as-label">Give agents without their own watcher this one</label>
                <span id={`${uid}-wuse-hint`} className="lp-as-hint">Pushed to those agents now and whenever they connect.</span>
                <input id={`${uid}-wuse`} type="checkbox" checked={w.use} onChange={(e) => setWatch({ use: e.target.checked })}
                  aria-describedby={`${uid}-wuse-hint`} className="lp-as-check" />
              </div>
            )}
            {w.use && (
              <div className="lp-as-watch">
                <div className="lp-as-field lp-as-field-check">
                  <label htmlFor={`${uid}-wen`} className="lp-as-label">Take screenshots on idle</label>
                  <input id={`${uid}-wen`} type="checkbox" checked={w.enabled} onChange={(e) => setWatch({ enabled: e.target.checked })} className="lp-as-check" />
                </div>
                <div className="lp-as-field">
                  <label htmlFor={`${uid}-wth`} className="lp-as-label">Idle thresholds</label>
                  <span id={`${uid}-wth-hint`} className="lp-as-hint">Seconds, comma-separated, e.g. 30, 60, 120.</span>
                  <input id={`${uid}-wth`} ref={thresholdsRef} value={w.thresholds} required onChange={(e) => setWatch({ thresholds: e.target.value })}
                    aria-describedby={`${uid}-wth-hint`} data-error={`${uid}-wth-err`} className="lp-as-input" inputMode="numeric" />
                  <span id={`${uid}-wth-err`} className="lp-as-err"><span role="img" aria-label="Error">⚠</span> {thresholdsError(w.thresholds) || 'Check the thresholds.'}</span>
                </div>
                <div className="lp-as-field">
                  <label htmlFor={`${uid}-wad`} className="lp-as-label">After activity, wait</label>
                  <span className="lp-as-unit">
                    <input id={`${uid}-wad`} type="number" min={1} max={60} step={1} required value={w.active}
                      onChange={(e) => setWatch({ active: e.target.value })} data-error={`${uid}-wad-err`} className="lp-as-input lp-as-num" />
                    <span aria-hidden="true">s</span>
                  </span>
                  <span id={`${uid}-wad-err`} className="lp-as-err"><span role="img" aria-label="Error">⚠</span> Enter a whole number from 1 to 60.</span>
                </div>
                <div className="lp-as-field">
                  <label htmlFor={`${uid}-wmi`} className="lp-as-label">Minimum gap between shots</label>
                  <span className="lp-as-unit">
                    <input id={`${uid}-wmi`} type="number" min={1} max={3600} step={1} required value={w.minInterval}
                      onChange={(e) => setWatch({ minInterval: e.target.value })} data-error={`${uid}-wmi-err`} className="lp-as-input lp-as-num" />
                    <span aria-hidden="true">s</span>
                  </span>
                  <span id={`${uid}-wmi-err`} className="lp-as-err"><span role="img" aria-label="Error">⚠</span> Enter a whole number from 1 to 3600.</span>
                </div>
                <div className="lp-as-field lp-as-wide">
                  <label htmlFor={`${uid}-wdir`} className="lp-as-label">Save folder (on the machine)</label>
                  <input id={`${uid}-wdir`} value={w.dir} required maxLength={4096} pattern=".*\S.*" spellCheck={false} autoCapitalize="off"
                    onChange={(e) => setWatch({ dir: e.target.value })} data-error={`${uid}-wdir-err`} className="lp-as-input font-mono" />
                  <span id={`${uid}-wdir-err`} className="lp-as-err"><span role="img" aria-label="Error">⚠</span> Enter a folder path.</span>
                </div>
              </div>
            )}
          </fieldset>
        )}

        <fieldset className="lp-as-group lp-as-wide">
          <legend>Terminal history <code>admins only</code></legend>
          {agentMode ? (
            <div className="lp-as-radios" role="radiogroup" aria-label="History recording for this agent">
              <label><input type="radio" name={`${uid}-rsrc`} checked={!r.use} onChange={() => setRec({ use: false })} />
                Use the global default{' '}
                <span className="lp-as-hint-inline">
                  ({global.history_recorder ? (global.history_recorder.enabled ? 'on' : 'off') : 'none set: off'})
                </span>
              </label>
              <label><input type="radio" name={`${uid}-rsrc`} checked={r.use} onChange={() => setRec({ use: true })} />
                This agent's own setting
              </label>
            </div>
          ) : (
            <div className="lp-as-field lp-as-field-check">
              <label htmlFor={`${uid}-ruse`} className="lp-as-label">Set a default for agents without their own</label>
              <span id={`${uid}-ruse-hint`} className="lp-as-hint">Records shell history (PSReadLine, bash, zsh) by reading the history files. Pushed to those agents now and whenever they connect. Users aren't told.</span>
              <input id={`${uid}-ruse`} type="checkbox" checked={r.use} onChange={(e) => setRec({ use: e.target.checked })}
                aria-describedby={`${uid}-ruse-hint`} className="lp-as-check" />
            </div>
          )}
          {r.use && (
            <div className="lp-as-watch">
              <div className="lp-as-field lp-as-field-check">
                <label htmlFor={`${uid}-ren`} className="lp-as-label">Record terminal history</label>
                <input id={`${uid}-ren`} type="checkbox" checked={r.enabled} onChange={(e) => setRec({ enabled: e.target.checked })} className="lp-as-check" />
              </div>
              <div className="lp-as-field">
                <label htmlFor={`${uid}-riv`} className="lp-as-label">Check the history files every</label>
                <select id={`${uid}-riv`} value={r.interval} onChange={(e) => setRec({ interval: e.target.value })} className="lp-as-input">
                  {RECORDER_INTERVALS.map((s) => <option key={s} value={s}>{recorderIntervalLabel(s)}</option>)}
                </select>
              </div>
            </div>
          )}
        </fieldset>
      </fieldset>

      {error && <p role="alert" className="lp-as-alert">{error}</p>}

      <div className="lp-as-actions">
        <button type="submit" disabled={readOnly || saving || !dirty} aria-busy={saving || undefined} className="lp-as-btn lp-as-btn-primary">
          <Save size={14} aria-hidden="true" /> {saving ? 'Saving…' : 'Save agents settings'}
        </button>
        <button type="button" disabled={readOnly || saving || !dirty} onClick={() => { setDraft(initialDraft); setW(initialWatcher); setR(initialRecorder); setError(null); }}
          className="lp-as-btn">
          <Undo2 size={14} aria-hidden="true" /> Discard changes
        </button>
        {agentMode ? (
          <button type="button" disabled={readOnly || saving}
            onClick={() => { setDraft(toDraft(undefined)); setWatch({ use: false }); setRec({ use: false }); }} className="lp-as-btn">
            <RotateCcw size={14} aria-hidden="true" /> Inherit everything
          </button>
        ) : (
          <button type="button" disabled={readOnly || saving} onClick={() => setDraft(toDraft(builtin))} className="lp-as-btn">
            <RotateCcw size={14} aria-hidden="true" /> Built-in defaults
          </button>
        )}
        {dirty && !saving && <span className="lp-as-hint-inline">Unsaved changes</span>}
      </div>
    </form>
  );
};

// ── section ───────────────────────────────────────────────────────────────────

const AgentsSettings = ({ addAlert }: { addAlert: (msg: string, type: string) => void }) => {
  const uid = useId();
  const readOnly = !useAccess().isAdmin; // defaults are shared: admins only (the backend checks too)
  const [scope, setScope] = useState('global');
  const globalQ = useQuery({ queryKey: agentSettingsKey, queryFn: fetchGlobalAgentSettings, refetchOnWindowFocus: false, retry: false });
  const agentsQ = useQuery({ queryKey: agentsKey, queryFn: fetchAgents, staleTime: 30_000 });
  const agentQ = useQuery({
    queryKey: agentSettingsAgentKey(scope), queryFn: () => fetchAgentSettings(scope),
    enabled: scope !== 'global', refetchOnWindowFocus: false, retry: false,
  });
  const agents = agentsQ.data ?? [];
  const agent = scope === 'global' ? null : agents.find((a) => a.id === scope) ?? null;
  const withOverrides = new Set(globalQ.data?.overrides ?? []);

  useEffect(() => { // the picked agent was removed
    if (scope !== 'global' && agentsQ.data && !agentsQ.data.some((a) => a.id === scope)) setScope('global');
  }, [scope, agentsQ.data]);

  const loading = globalQ.isLoading || (scope !== 'global' && agentQ.isLoading);
  const loadErr = globalQ.error ?? (scope !== 'global' ? agentQ.error : null);
  const formKey = `${scope}:${globalQ.dataUpdatedAt}:${scope === 'global' ? 0 : agentQ.dataUpdatedAt}`;

  return (
    <section className="lp-as" aria-labelledby={`${uid}-title`}>
      <div className="lp-as-head">
        <Bot size={16} aria-hidden="true" className="text-blue-500" />
        <h3 id={`${uid}-title`}>Agents</h3>
      </div>
      <div className="lp-as-body">
        <p className="lp-as-intro">
          Defaults for the agents' actions, and whether users may update an agent from its tray icon. An action sent
          without a value uses these, and the agent cards start with them. Pick one agent to override them for that
          machine only.
        </p>
        <div className="lp-as-scope">
          <label htmlFor={`${uid}-scope`} className="lp-as-label">Settings for</label>
          <select id={`${uid}-scope`} value={scope} onChange={(e) => setScope(e.target.value)} className="lp-as-input">
            <option value="global">All agents (global defaults)</option>
            {agents.map((a) => (
              <option key={a.id} value={a.id}>
                {a.name} ({a.os === 'windows' ? 'Windows' : a.os === 'macos' ? 'macOS' : 'Linux'}){withOverrides.has(a.id) ? ' · has overrides' : ''}
              </option>
            ))}
          </select>
          {readOnly && <span className="lp-as-hint-inline">Read only: only admins can change these.</span>}
        </div>

        {loading && <p className="lp-as-hint-inline" role="status">Loading agents settings…</p>}
        {loadErr && <p role="alert" className="lp-as-alert">Couldn't load the agents settings: {agentErrorText(loadErr)}</p>}
        {!loading && !loadErr && globalQ.data && (scope === 'global' || (agentQ.data && agent)) && (
          <SettingsForm key={formKey} agent={agent} global={globalQ.data.settings} builtin={globalQ.data.builtin}
            agentData={agentQ.data} readOnly={readOnly} addAlert={addAlert} />
        )}
      </div>
    </section>
  );
};

export default AgentsSettings;
