import api from '../../api';

/*
 * Settings → Database (backend: Modules/routes/db_settings.py; math in services/db_sizing_pure.py).
 * Admin only. The pool applies on the next backend start, retention on the next clean-up (every 6 h, or "Clean up
 * now"); PostgreSQL server settings are only recommended, with commands to apply them on the database machine.
 */

export interface DbEstimate { vms: number; agents: number; users: number; db_ram_gb: number; db_cores: number; ssd: boolean }
export interface DbPool { pool_size: number; max_overflow: number; pool_timeout_s: number; pool_recycle_s: number }
export interface DbRetention { audit_days: number; sessions_days: number; history_days: number }

export interface DbSettings {
  estimate: DbEstimate;
  pool: DbPool;
  retention: DbRetention;
  meta: { updated_at: string | null; updated_by: string | null };
}

export interface PgSetting { name: string; value: string; why: string; restart: boolean; current?: string | null }

export interface DbRecommendation {
  pool: DbPool;
  retention: DbRetention;
  size: {
    audit_rows_per_day: number;
    audit_row_bytes: number;
    growth_per_month_bytes: number;
    after_1y_bytes: number;
    after_3y_bytes: number;
    steady_bytes: number | null;
    hot_bytes: number;
  };
  machine: { ram_gb: number; cores: number; disk_gb: number };
  postgres: PgSetting[];
  commands: { psql: string; compose: string };
  warnings: string[];
  assumptions: Record<string, number>;
}

export interface DbStats {
  engine: string | null;
  version: string | null;
  size_bytes: number | null;
  tables: { name: string; rows: number; bytes: number }[];
  settings: Record<string, string>;
  agents: number | null;
  audit_rows: number | null;
  audit_rows_per_day_30d: number | null;
  audit_row_bytes: number | null;
  error: string | null;
}

export interface CleanupResult {
  at: string | null;
  by: string;
  deleted: Record<string, number>;
  error: string | null;
  seconds?: number;
}

interface Limit { min: number; max: number; default: number }

export interface DbSettingsView {
  settings: DbSettings;
  active_pool: DbPool;
  next_pool: DbPool;
  env_pool: Partial<DbPool>;
  restart_needed: boolean;
  limits: { estimate: Record<keyof Omit<DbEstimate, 'ssd'>, Limit>; pool: Record<keyof DbPool, Limit>;
            retention: Record<keyof DbRetention, Limit>; audit_days_min: number };
  stats: DbStats;
  recommendation: DbRecommendation;
  last_cleanup: CleanupResult | null;
  schedule: { first_run_s: number; every_s: number };
  file: string;
}

export const dbSettingsKey = ['db-settings'] as const;

export const fetchDbSettings = async (): Promise<DbSettingsView> => (await api.get('/db-settings')).data;

export const estimateDb = async (body: { estimate: DbEstimate; pool: DbPool; retention: DbRetention }): Promise<DbRecommendation> =>
  (await api.post('/db-settings/estimate', body)).data;

export const saveDbSettings = async (body: { estimate: DbEstimate; pool: DbPool; retention: DbRetention }): Promise<DbSettingsView> =>
  (await api.put('/db-settings', body)).data;

export const cleanupNow = async (): Promise<{ result: CleanupResult; stats: DbStats }> =>
  (await api.post('/db-settings/cleanup')).data;

export const dbErrorText = (e: unknown): string => {
  const d = (e as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  if (typeof d === 'string') return d;
  return (e as Error)?.message || 'Request failed';
};

export const bytes = (n: number | null | undefined): string => {
  if (n == null) return '—';
  const units: [string, number][] = [['GB', 1024 ** 3], ['MB', 1024 ** 2], ['KB', 1024]];
  for (const [u, size] of units) {
    if (n >= size) {
      const v = n / size;
      return `${v < 10 ? v.toFixed(1) : Math.round(v).toLocaleString()} ${u}`;
    }
  }
  return `${n} B`;
};
