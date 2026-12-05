import { useEffect, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Camera, Download, Save } from 'lucide-react';
import {
  agentConfigKey, downloadAgentFile, getAgentConfig, putAgentConfig, runActionResult,
  type FsEntry, type ScreenshotWatcherConfig, type TransferMeta,
} from '../agentsApi';
import { useAgentRunner } from '../useAgentJob';
import { agentSettingsAgentKey, useAgentDefaults } from '../agentSettingsApi';
import {
  CardButton, CardHead, ErrorNote, HelpList, HelpP, Loading, OfflineNote, Spinner, type AgentCardProps,
} from './common';

const PRESETS = [30, 60, 120, 300];
const DEFAULT_DIR = 'C:\\lpve-agent\\screenshots';
interface FsListResult { path: string; entries: FsEntry[] }

/*
 * Screenshot idle-watcher (info.txt): configure the agent to take a screenshot on pointer/keyboard idle thresholds
 * and after activity, saved on the machine. The config is stored on the server and pushed to the agent (it survives
 * restarts). You can also list and download the saved shots. Windows; admin only.
 */
const ScreenshotWatcherCard = ({ agent, isAdmin, addAlert }: AgentCardProps) => {
  const cfgQuery = useQuery({
    queryKey: agentConfigKey(agent.id), queryFn: () => getAgentConfig(agent.id),
    enabled: isAdmin, staleTime: 30_000,
  });
  const { busy, run } = useAgentRunner(addAlert);
  // No watcher of its own: the agent runs the global one from Settings → Agents (if set); show that.
  const { watcher: eff } = useAgentDefaults(agent.id, isAdmin);
  const inherited = !cfgQuery.data?.screenshot_watcher && eff?.source === 'global' ? eff.config : null;
  const titleId = `ag-watch-${agent.id}`;
  const canEdit = isAdmin && agent.online;

  const [enabled, setEnabled] = useState(false);
  const [thresholds, setThresholds] = useState<number[]>([30, 60, 120]);
  const [activeDelay, setActiveDelay] = useState(1);
  const [dir, setDir] = useState(DEFAULT_DIR);
  const [shots, setShots] = useState<FsEntry[] | null>(null);
  const [shotsErr, setShotsErr] = useState<string | null>(null);

  // Load the stored config into the form once.
  useEffect(() => {
    const w = cfgQuery.data?.screenshot_watcher ?? inherited;
    if (w) {
      setEnabled(w.enabled);
      setThresholds(w.thresholds_s?.length ? w.thresholds_s : [30, 60, 120]);
      setActiveDelay(w.active_delay_s ?? 1);
      setDir(w.dir || DEFAULT_DIR);
    }
  }, [cfgQuery.data, inherited]);

  const toggleThreshold = (t: number) =>
    setThresholds((prev) => prev.includes(t) ? prev.filter((x) => x !== t) : [...prev, t].sort((a, b) => a - b));

  const save = () => {
    if (!canEdit) return;
    const watcher: ScreenshotWatcherConfig = {
      enabled, thresholds_s: thresholds.length ? thresholds : [30], active_delay_s: activeDelay,
      min_interval_s: 5, dir: dir.trim() || DEFAULT_DIR,
    };
    void run('save', () => putAgentConfig(agent.id, { screenshot_watcher: watcher }),
      { refetch: [agentConfigKey(agent.id), agentSettingsAgentKey(agent.id)], success: enabled ? 'Screenshot watcher enabled' : 'Screenshot watcher saved' });
  };

  const loadShots = () =>
    run('shots', async () => {
      setShotsErr(null);
      try {
        const res = await runActionResult<FsListResult>(agent.id, 'fs.list', { path: dir.trim() || DEFAULT_DIR }, { waitS: 15 });
        setShots(res.entries.filter((e) => !e.is_dir && e.name.toLowerCase().endsWith('.png')));
      } catch (err) {
        setShots([]);
        setShotsErr((err as Error)?.message || 'Could not list the folder (it may not exist until a shot is taken).');
      }
    });

  const downloadShot = (name: string) =>
    run(`shot:${name}`, async () => {
      const path = (dir.trim() || DEFAULT_DIR).replace(/\\+$/, '') + '\\' + name;
      const meta = await runActionResult<TransferMeta>(agent.id, 'fs.read', { path }, { waitS: 25 });
      await downloadAgentFile(agent.id, meta.transfer_id, name);
    }, { success: `Downloaded ${name}` });

  return (
    <section aria-labelledby={titleId} className="w-full text-left">
      <CardHead id={titleId} title="Screenshot watcher"
        help={<>
          <HelpP>Makes the agent take screenshots by itself when the user stops using the mouse and keyboard, and once when they come back. The user isn't told.</HelpP>
          <HelpList items={[
            'Runs in the active user session, Remote Desktop sessions included, while the agent runs.',
            <>Shots are saved as PNG files on the machine, in the save folder (names start with <code>pointer-static-60sec</code> or <code>pointer-active-1sec</code>, then the date and time). They are not sent anywhere: <strong>View saved shots</strong> lists them for download. Nothing deletes old shots.</>,
            'Save stores the settings on the server and pushes them to the agent, which keeps them across restarts.',
            'An agent without its own settings uses the global watcher from Settings → Agents.',
          ]} />
        </>}
        badge={(cfgQuery.data?.screenshot_watcher ?? inherited)?.enabled
          ? <span className="px-2 py-0.5 rounded-full text-xs font-semibold bg-emerald-100 text-emerald-800">On</span>
          : <span className="px-2 py-0.5 rounded-full text-xs font-semibold bg-gray-100 text-gray-600">Off</span>} />

      {!agent.online && <div className="mb-3"><OfflineNote what="The watcher config" /></div>}
      {cfgQuery.isLoading && <Loading>Loading config…</Loading>}
      {inherited && (
        <p className="mb-2 text-xs text-gray-500">Using the global default from Settings → Agents. Saving here gives this agent its own.</p>
      )}

      <fieldset disabled={!canEdit || busy.has('save')} className="space-y-3">
        <label className="flex items-center gap-2 text-sm font-medium text-gray-800">
          <input type="checkbox" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} className="h-4 w-4" />
          Take screenshots on idle
        </label>
        <p className="text-xs text-gray-500 -mt-1">
          A shot is taken when the mouse and keyboard have been idle for each selected number of seconds, and once
          after the user becomes active again. Saved on the machine under the folder below.
        </p>
        <div>
          <span className="block text-xs text-gray-600 mb-1">Idle thresholds</span>
          <div className="flex flex-wrap gap-3">
            {PRESETS.map((t) => (
              <label key={t} className="flex items-center gap-1.5 text-sm text-gray-700">
                <input type="checkbox" checked={thresholds.includes(t)} onChange={() => toggleThreshold(t)} className="h-4 w-4" />
                {t < 60 ? `${t} s` : `${t / 60} min`}
              </label>
            ))}
          </div>
        </div>
        <label className="flex items-center gap-2 text-xs text-gray-600">
          After activity, wait
          <select value={activeDelay} onChange={(e) => setActiveDelay(Number(e.target.value))}
            className="px-2 py-1 text-xs border border-gray-300 rounded-md">
            {[1, 2, 5, 10].map((t) => <option key={t} value={t}>{t} s</option>)}
          </select>
          then take one
        </label>
        <label className="block text-xs text-gray-600">Save folder (on the machine)
          <input value={dir} onChange={(e) => setDir(e.target.value)} spellCheck={false} autoCapitalize="off"
            className="mt-1 w-full px-3 py-1.5 font-mono text-sm border border-gray-300 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-500/30 focus:border-blue-500" />
        </label>
      </fieldset>

      <div className="mt-3 flex flex-wrap items-center gap-2">
        <CardButton onClick={save} disabled={!canEdit || busy.has('save')} busy={busy.has('save')}
          title="Save these settings on the server and send them to the agent">
          <Save size={13} aria-hidden="true" /> Save
        </CardButton>
        <CardButton tone="gray" onClick={() => void loadShots()} disabled={!agent.online || busy.has('shots')} busy={busy.has('shots')}
          title="List the PNG files in the save folder on the machine">
          <Camera size={13} aria-hidden="true" /> View saved shots
        </CardButton>
      </div>

      {shotsErr && <div className="mt-2"><ErrorNote>{shotsErr}</ErrorNote></div>}
      {shots && !shotsErr && (
        <div className="mt-2 border border-gray-200 rounded-lg">
          <ul className="max-h-56 overflow-y-auto divide-y divide-gray-100 text-sm" aria-label="Saved screenshots">
            {shots.length === 0 && <li className="px-3 py-2 text-gray-500">No screenshots yet.</li>}
            {shots.map((e) => (
              <li key={e.name} className="flex items-center gap-2 px-3 py-1.5 hover:bg-gray-50">
                <Camera size={14} className="shrink-0 text-gray-400" aria-hidden="true" />
                <span className="truncate flex-1 font-mono text-xs" title={e.name}>{e.name}</span>
                <button type="button" onClick={() => void downloadShot(e.name)} disabled={busy.has(`shot:${e.name}`)}
                  title={`Download ${e.name}`} aria-label={`Download ${e.name}`}
                  className="p-1.5 rounded-md text-gray-500 hover:bg-gray-200 disabled:opacity-40 shrink-0">
                  {busy.has(`shot:${e.name}`) ? <Spinner /> : <Download size={14} aria-hidden="true" />}
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
};

export default ScreenshotWatcherCard;
