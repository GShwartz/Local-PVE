import { useEffect, useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import api from '../../api';
import type { HistoryRecorderConfig, ScreenshotWatcherConfig } from './agentsApi';

/*
 * Agents settings (Phase 4): action defaults for every agent (global) and per-agent overrides.
 * Backend: Modules/routes/agent_settings.py (validation in services/agent_settings_pure.py).
 *
 * The backend fills any parameter an action is sent without, so a card that leaves a parameter out
 * gets the effective default; cards that show a control pre-fill it with useDefaulted().
 */

export interface AgentActionSettings {
  shell: { windows_shell: 'powershell' | 'cmd'; linux_shell: 'bash' | 'sh'; timeout_s: number };
  script: { windows_interpreter: 'powershell' | 'cmd' | 'python'; linux_interpreter: 'bash' | 'sh' | 'python'; timeout_s: number };
  power: { reboot_delay_s: number };
  files: { windows_start_path: string; linux_start_path: string; upload_overwrite: boolean };
  message: { title: string; buttons: 'ok' | 'yesno'; timeout_s: number };
  screenshot: { monitor: number };
  netscan: { resolve_names: boolean };
  apps: { execute_in_user_session: boolean };
  rdp: { include_current_user: boolean };
  /** Not an action default: may a signed-in user update the agent from its tray icon (Windows, agent 2.5.1+)?
   *  Pushed to the agent with its config; the agent's service enforces it and audits every tray update. */
  tray: { allow_update: boolean };
}

export type SectionId = keyof AgentActionSettings;

/** The global settings: every field, plus the optional global screenshot watcher and history recorder. */
export type GlobalAgentSettings = AgentActionSettings & {
  screenshot_watcher?: ScreenshotWatcherConfig;
  history_recorder?: HistoryRecorderConfig;
};

/** A sparse per-agent override (missing = inherit). */
export type AgentOverrides = { [S in SectionId]?: Partial<AgentActionSettings[S]> };

export interface GlobalSettingsReply {
  settings: GlobalAgentSettings;
  builtin: AgentActionSettings;
  /** Ids of the agents that have an override. */
  overrides: string[];
}

export interface AgentSettingsReply {
  agent_id: string;
  /** Only in the reply to a save: the agent was online and got its changed config. */
  pushed?: boolean;
  overrides: AgentOverrides;
  effective: GlobalAgentSettings;
  /** Where the agent's screenshot watcher comes from: its own config, the global default, or nowhere. */
  watcher: { source: 'agent' | 'global' | 'none'; config: ScreenshotWatcherConfig | null };
  /** Same for the terminal history recorder (§16). */
  recorder: { source: 'agent' | 'global' | 'none'; config: HistoryRecorderConfig | null };
}

export const agentSettingsKey = ['agent-settings'] as const;
/** Under agentSettingsKey, so invalidating that key refreshes every agent's effective settings too. */
export const agentSettingsAgentKey = (id: string) => ['agent-settings', 'agent', id] as const;

export const fetchGlobalAgentSettings = async (): Promise<GlobalSettingsReply> =>
  (await api.get<GlobalSettingsReply>('/agent-settings')).data;

export const putGlobalAgentSettings = async (settings: Partial<GlobalAgentSettings>) =>
  (await api.put<{ settings: GlobalAgentSettings; pushed: number }>('/agent-settings', { settings })).data;

export const fetchAgentSettings = async (id: string): Promise<AgentSettingsReply> =>
  (await api.get<AgentSettingsReply>(`/agent-settings/agents/${encodeURIComponent(id)}`)).data;

export const putAgentOverrides = async (id: string, overrides: AgentOverrides) =>
  (await api.put<AgentSettingsReply>(`/agent-settings/agents/${encodeURIComponent(id)}`, { overrides })).data;

/** One agent's effective settings, for pre-filling its cards (cached a minute; refreshed when settings are saved). */
export const useAgentDefaults = (agentId: string, enabled = true) => {
  const q = useQuery({
    queryKey: agentSettingsAgentKey(agentId),
    queryFn: () => fetchAgentSettings(agentId),
    enabled,
    staleTime: 60_000,
    retry: false,
    refetchOnWindowFocus: false,
  });
  return { defaults: q.data?.effective, watcher: q.data?.watcher, recorder: q.data?.recorder,
    ready: !enabled || !q.isLoading };
};

/**
 * A control's state that follows a default (which may arrive after the first render) until the
 * user changes it. `value` must be a primitive.
 */
export function useDefaulted<T extends string | number | boolean>(value: T | undefined, fallback: T): [T, (v: T) => void] {
  const [state, setState] = useState<T>(value ?? fallback);
  const touched = useRef(false);
  useEffect(() => {
    if (!touched.current && value !== undefined) setState(value);
  }, [value]);
  return [state, (v: T) => { touched.current = true; setState(v); }];
}

/** Preset choices plus the current value (a setting may hold a value that isn't a preset). */
export const withValue = (presets: readonly number[], value: number) =>
  presets.includes(value) ? [...presets] : [...presets, value].sort((a, b) => a - b);
