// Per-user operator permissions (role-based access, 2026-12-05). An admin ticks what each operator may do;
// admins always have everything and viewers nothing. The backend enforces it (services/permissions_pure.py);
// rows are keyed by the sign-in name in lower case, so a Proxmox user and a local account with the same name share one.
import { useEffect, useId, useMemo, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { ListChecks, RotateCcw } from 'lucide-react';
import api from '../../api';
import type { PermissionInfo } from '../../access';
import { errText, FormDialog } from './shared';

interface Catalog { permissions: PermissionInfo[]; defaults: string[] }
interface Saved { users: Record<string, string[]>; defaults: string[] }

/** Same key as the backend's `user_key`: lower case, and a bare "root" signs in as root@pam. */
export const permissionKey = (name: string) => {
  const n = name.trim().toLowerCase();
  return n === 'root' ? 'root@pam' : n;
};

/** The catalog and every saved row; admins only (the page is admin-only). */
export const useUserPermissions = (enabled = true) => {
  const catalog = useQuery<Catalog>({
    queryKey: ['permissions-catalog'],
    queryFn: async () => (await api.get<Catalog>('/permissions')).data,
    staleTime: Infinity,
    enabled,
  });
  const saved = useQuery<Saved>({
    queryKey: ['user-permissions'],
    queryFn: async () => (await api.get<Saved>('/user-permissions')).data,
    retry: (n, err: any) => err?.response?.status !== 403 && n < 1,
    enabled,
  });
  const defaults = saved.data?.defaults ?? catalog.data?.defaults ?? [];
  return {
    catalog: catalog.data?.permissions ?? [],
    defaults,
    ready: !!catalog.data && !!saved.data,
    /** The saved list, or null when the user has the defaults. */
    savedFor: (name: string): string[] | null => saved.data?.users[permissionKey(name)] ?? null,
  };
};

/** "Default permissions" / "6 of 23 permissions" under an operator's role badge. */
export const PermissionSummary = ({ name, perms, agentsOnly = false }: {
  name: string;
  perms: ReturnType<typeof useUserPermissions>;
  agentsOnly?: boolean;
}) => {
  if (!perms.ready) return null;
  const saved = perms.savedFor(name);
  const pool = perms.catalog.filter((p) => !agentsOnly || p.group === 'Agents');
  const have = (saved ?? perms.defaults).filter((k) => pool.some((p) => p.key === k)).length;
  return (
    <span className="block mt-1 text-xs text-gray-500">
      {saved ? `${have} of ${pool.length} permissions` : `Default permissions (${have} of ${pool.length})`}
    </span>
  );
};

/*
 * The editor: one checkbox per permission, grouped (Virtual machines, Agents). Local accounts never reach
 * Proxmox, so for them only the Agents group is shown and their VM permissions are kept as saved.
 * Save writes the full list (PUT); "Reset to defaults" deletes the row. Takes effect on the user's next
 * request (the server caches a user's permissions for at most 10 s); their page shows it after a reload.
 */
const PermissionsDialog = ({ name, agentsOnly = false, onClose, addAlert }: {
  name: string;
  agentsOnly?: boolean;
  onClose: () => void;
  addAlert: (message: string, type: string) => void;
}) => {
  const id = useId();
  const queryClient = useQueryClient();
  const perms = useUserPermissions();
  const saved = perms.savedFor(name);
  const [ticked, setTicked] = useState<Set<string> | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  // Start from the saved list (or the defaults) once both have loaded.
  useEffect(() => {
    if (perms.ready && ticked === null) setTicked(new Set(saved ?? perms.defaults));
  }, [perms.ready, saved, perms.defaults, ticked]);

  const groups = useMemo(() => {
    const out = new Map<string, PermissionInfo[]>();
    for (const p of perms.catalog) {
      if (agentsOnly && p.group !== 'Agents') continue;
      out.set(p.group, [...(out.get(p.group) ?? []), p]);
    }
    return [...out.entries()];
  }, [perms.catalog, agentsOnly]);

  const refresh = () => queryClient.invalidateQueries({ queryKey: ['user-permissions'] });

  const submit = async () => {
    if (!ticked) return;
    setBusy(true); setError('');
    try {
      await api.put(`/user-permissions/${encodeURIComponent(permissionKey(name))}`, { permissions: [...ticked] });
      await refresh();
      addAlert(`Permissions saved for ${name}.`, 'success');
      onClose();
    } catch (err) {
      setError(errText(err, 'Couldn’t save the permissions.'));
    } finally {
      setBusy(false);
    }
  };

  const reset = async () => {
    setBusy(true); setError('');
    try {
      await api.delete(`/user-permissions/${encodeURIComponent(permissionKey(name))}`);
      await refresh();
      addAlert(`${name} has the default operator permissions again.`, 'success');
      onClose();
    } catch (err) {
      setError(errText(err, 'Couldn’t reset the permissions.'));
    } finally {
      setBusy(false);
    }
  };

  const toggle = (key: string) => setTicked((prev) => {
    const next = new Set(prev ?? []);
    if (next.has(key)) next.delete(key); else next.add(key);
    return next;
  });
  const setGroup = (items: PermissionInfo[], on: boolean) => setTicked((prev) => {
    const next = new Set(prev ?? []);
    for (const p of items) { if (on) next.add(p.key); else next.delete(p.key); }
    return next;
  });

  return (
    <FormDialog
      title={`Permissions of ${name}`}
      icon={ListChecks}
      onClose={onClose}
      onSubmit={submit}
      busy={busy || !ticked}
      error={error}
      submitLabel="Save"
      wide
      extraAction={saved && (
        <button type="button" onClick={() => { if (!busy) void reset(); }} disabled={busy}
          title="Delete the saved list: they get the default operator permissions"
          className="flex items-center justify-center gap-1.5 px-4 py-2 border border-gray-300 rounded-lg text-sm font-medium text-gray-700 hover:bg-gray-100 transition-colors disabled:opacity-60">
          <RotateCcw size={14} aria-hidden="true" /> Reset to defaults
        </button>
      )}
    >
      <p className="text-sm text-gray-600">
        What <span className="font-mono">{name}</span> may do as an operator, on every {agentsOnly ? 'agent' : 'VM and agent'}.
        Everyone can see the pages and the agents’ status; these unlock the actions. {saved ? 'A saved list.' : 'Now: the default operator permissions.'}
      </p>
      {!ticked ? (
        <div className="flex justify-center py-8" role="status" aria-label="Loading permissions">
          <div className="animate-spin rounded-full h-6 w-6 border-b-2 border-blue-500" />
        </div>
      ) : (
        <div className="max-h-[55vh] overflow-y-auto space-y-4 pr-1">
          {groups.map(([group, items]) => {
            const all = items.every((p) => ticked.has(p.key));
            const none = items.every((p) => !ticked.has(p.key));
            return (
              <fieldset key={group} className="border border-gray-200 rounded-lg px-3 pb-3">
                <legend className="px-1 text-xs font-semibold text-gray-500 uppercase tracking-wider">{group}</legend>
                <div className="flex gap-2 mb-2 text-xs">
                  <button type="button" onClick={() => setGroup(items, true)} aria-disabled={all || undefined}
                    className="text-blue-700 hover:underline aria-disabled:opacity-40 aria-disabled:no-underline">All</button>
                  <span aria-hidden="true" className="text-gray-300">·</span>
                  <button type="button" onClick={() => setGroup(items, false)} aria-disabled={none || undefined}
                    className="text-blue-700 hover:underline aria-disabled:opacity-40 aria-disabled:no-underline">None</button>
                </div>
                <div className="grid gap-x-4 gap-y-2 sm:grid-cols-2">
                  {items.map((p) => (
                    <label key={p.key} className="flex items-start gap-2 text-sm cursor-pointer">
                      <input type="checkbox" className="mt-0.5" checked={ticked.has(p.key)} onChange={() => toggle(p.key)}
                        aria-describedby={`${id}-${p.key}`} />
                      <span className="min-w-0">
                        <span className="block text-gray-800">{p.label}</span>
                        <span id={`${id}-${p.key}`} className="block text-xs text-gray-500">{p.description}</span>
                      </span>
                    </label>
                  ))}
                </div>
              </fieldset>
            );
          })}
        </div>
      )}
    </FormDialog>
  );
};

export default PermissionsDialog;
