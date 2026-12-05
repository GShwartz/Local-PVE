import { useEffect, useId, useState } from 'react';
import { FiPlus, FiTrash2 } from 'react-icons/fi';
import { useQuery, useQueryClient, type UseQueryResult } from '@tanstack/react-query';
import api from '../../api';
import { FirewallReferences, FirewallScopeData } from '../../types';
import styles from '../../CSS/ExpandedArea.module.css';
import ConfirmActionDialog from '../TableComponents/ActionButtons/ConfirmActionDialog';
import { Spinner } from '../TableComponents/ExpandedRow/Firewall/FirewallControls';
import { useFirewallRunner } from '../TableComponents/ExpandedRow/Firewall/useFirewall';
import { LoadError } from './AccessNote';
import { scopeKey } from './HostFirewallPanel';
import RulesSection from './RulesSection';
import { useAccess } from '../../access';

const GROUP_RE = /^[A-Za-z][A-Za-z0-9_-]{1,17}$/;
const inputCls = 'w-full px-2.5 py-1.5 bg-white border border-gray-300 rounded-md text-sm text-gray-900 placeholder-gray-400 focus:ring-2 focus:ring-blue-500/30 focus:border-blue-500';

/** One security group's rules. A group can't include another group. */
const GroupRules = ({ name, q, refs, addAlert }: {
  name: string;
  q: UseQueryResult<FirewallScopeData>;
  refs?: FirewallReferences;
  addAlert: (m: string, t: string) => void;
}) => {
  const { busy, run } = useFirewallRunner(scopeKey('group', name), `Security group ${name}`, addAlert);
  const { isAdmin } = useAccess();
  if (q.isLoading) return <p className="flex items-center gap-2 text-sm text-gray-500" role="status"><Spinner /> Loading rules…</p>;
  if (q.error || !q.data) return <LoadError error={q.error} what={`security group ${name}`} path="/" />;
  return (
    <RulesSection
      rules={q.data.rules}
      digest={q.data.rules_digest}
      url="/firewall/scope/group/rules"
      params={{ name }}
      label={`Security group ${name}`}
      isAdmin={isAdmin}
      busy={busy}
      run={run}
      refs={refs}
      allowGroup={false}
      ifaceHints={['net0', 'net1']}
      emptyText="No rules in this group yet."
    />
  );
};

/*
 * Security groups: named rule sets defined at the datacenter, used from VM, node or
 * datacenter rules (Direction "Security group"). Proxmox refuses to delete a group that still
 * has rules, so Delete is offered only for an empty group.
 */
const SecurityGroupsPanel = ({
  cluster, clusterError, refs, addAlert,
}: {
  cluster?: FirewallScopeData;
  clusterError: unknown;
  refs?: FirewallReferences;
  addAlert: (msg: string, type: string) => void;
}) => {
  const id = useId();
  const { isAdmin } = useAccess(); // groups are admin-only (not a grantable permission)
  const queryClient = useQueryClient();
  const groups = cluster?.groups ?? [];
  const [selected, setSelected] = useState<string | null>(null);
  const [newName, setNewName] = useState('');
  const [newComment, setNewComment] = useState('');
  const [nameError, setNameError] = useState<string | null>(null);
  const [confirmDelete, setConfirmDelete] = useState<string | null>(null);
  const { busy, run } = useFirewallRunner(scopeKey('cluster'), 'Datacenter', addAlert);

  const current = groups.find((g) => g.name === selected) ?? groups[0];
  useEffect(() => { if (current && current.name !== selected) setSelected(current.name); }, [current?.name]); // eslint-disable-line react-hooks/exhaustive-deps
  const groupQ = useQuery({
    queryKey: scopeKey('group', current?.name),
    queryFn: async () => (await api.get<FirewallScopeData>('/firewall/scope/group', { params: { name: current!.name } })).data,
    enabled: !!current,
  });
  const currentRules = groupQ.data?.rules;

  if (clusterError && !cluster) return <LoadError error={clusterError} what="the security groups" path="/" />;
  if (!cluster) return <p className="flex items-center gap-2 text-sm text-gray-500" role="status"><Spinner /> Loading security groups…</p>;

  const create = (e: React.FormEvent) => {
    e.preventDefault();
    const name = newName.trim();
    if (!GROUP_RE.test(name)) { setNameError('2-18 characters: letters, digits, - and _, starting with a letter.'); return; }
    if (groups.some((g) => g.name === name)) { setNameError('A group with this name exists.'); return; }
    setNameError(null);
    run('create', () => api.post('/firewall/groups', { group: name, comment: newComment.trim() || null }),
      `Security group ${name} created`, setNameError)
      .then((ok) => {
        if (!ok) return;
        setNewName(''); setNewComment(''); setSelected(name);
        queryClient.invalidateQueries({ queryKey: ['fw-admin-refs'] });
      });
  };

  const remove = (name: string) =>
    run(`delete-${name}`, () => api.delete(`/firewall/groups/${encodeURIComponent(name)}`, { params: { digest: cluster.groups_digest } }),
      `Security group ${name} deleted`)
      .then((ok) => {
        if (!ok) return;
        if (selected === name) setSelected(null);
        queryClient.removeQueries({ queryKey: scopeKey('group', name) });
        queryClient.invalidateQueries({ queryKey: ['fw-admin-refs'] });
      });

  return (
    <section aria-labelledby={`${id}-title`} className="space-y-5">
      <div className="border-b border-gray-200 pb-3">
        <h3 id={`${id}-title`} className="text-base font-semibold text-gray-900">Security groups</h3>
        <p className="text-sm text-gray-500 mt-0.5">Named rule sets. Add one to a VM, node or datacenter with a rule whose direction is “Security group”.</p>
      </div>

      <div className="grid gap-6 lg:grid-cols-[16rem_minmax(0,1fr)]">
        <div className="space-y-4">
          {groups.length > 0 ? (
            <ul aria-label="Security groups" className="space-y-1">
              {groups.map((g) => {
                const active = g.name === current?.name;
                return (
                  <li key={g.name}>
                    <button
                      type="button"
                      aria-current={active || undefined}
                      onClick={() => setSelected(g.name)}
                      className={`w-full text-left px-3 py-2 rounded-lg border transition-colors ${active ? 'border-blue-300 bg-blue-50 text-blue-800' : 'border-transparent text-gray-700 hover:bg-gray-100'}`}
                    >
                      <span className="block text-sm font-semibold font-mono">{g.name}</span>
                      {g.comment && <span className="block text-xs text-gray-500 truncate">{g.comment}</span>}
                    </button>
                  </li>
                );
              })}
            </ul>
          ) : (
            <p className="text-sm text-gray-500 italic">No security groups yet.</p>
          )}

          {isAdmin && <form onSubmit={create} noValidate className="space-y-2 rounded-lg border border-gray-200 bg-gray-50 p-3" aria-label="New security group">
            <div>
              <label htmlFor={`${id}-name`} className="block text-xs font-semibold text-gray-600 mb-1">New group</label>
              <input
                id={`${id}-name`}
                className={`${inputCls} font-mono ${nameError ? 'border-red-400' : ''}`}
                value={newName}
                maxLength={18}
                autoComplete="off"
                spellCheck={false}
                placeholder="e.g. web-servers"
                aria-invalid={nameError ? true : undefined}
                aria-describedby={nameError ? `${id}-name-err` : undefined}
                onChange={(e) => { setNewName(e.target.value); if (nameError) setNameError(null); }}
              />
              {nameError && <p id={`${id}-name-err`} className="mt-1 text-xs text-red-600">{nameError}</p>}
            </div>
            <div>
              <label htmlFor={`${id}-comment`} className="block text-xs font-semibold text-gray-600 mb-1">Comment</label>
              <input id={`${id}-comment`} className={inputCls} value={newComment} maxLength={256} placeholder="optional" onChange={(e) => setNewComment(e.target.value)} />
            </div>
            <button
              type="submit"
              disabled={busy.has('create')}
              className={`${styles.button} ${busy.has('create') ? styles['button-disabled'] : styles['button-blue']}`}
            >
              {busy.has('create') ? <><Spinner /> Creating…</> : <><FiPlus aria-hidden="true" /> Create group</>}
            </button>
          </form>}
        </div>

        <div className="min-w-0">
          {current ? (
            <div className="space-y-3">
              <div className="flex items-start justify-between gap-3 flex-wrap">
                <div>
                  <h4 className="text-sm font-semibold text-gray-900 font-mono">{current.name}</h4>
                  {current.comment && <p className="text-xs text-gray-500">{current.comment}</p>}
                </div>
                {isAdmin && <button
                  type="button"
                  onClick={() => { if (!currentRules?.length) setConfirmDelete(current.name); }}
                  aria-disabled={!!currentRules?.length || busy.has(`delete-${current.name}`) || undefined}
                  title={currentRules?.length ? 'Delete its rules first: Proxmox only deletes an empty group' : `Delete security group ${current.name}`}
                  className={`${styles.button} ${currentRules?.length ? styles['button-disabled'] : styles['button-red']}`}
                >
                  {busy.has(`delete-${current.name}`) ? <><Spinner /> Deleting…</> : <><FiTrash2 aria-hidden="true" /> Delete group</>}
                </button>}
              </div>
              <GroupRules key={current.name} name={current.name} q={groupQ} refs={refs} addAlert={addAlert} />
            </div>
          ) : (
            <div className="flex items-center justify-center p-6 text-gray-500 text-sm italic border border-dashed border-gray-300 rounded-lg">
              Create a group to add rules to it.
            </div>
          )}
        </div>
      </div>

      {confirmDelete && (
        <ConfirmActionDialog
          title={`Delete security group ${confirmDelete}?`}
          message="Rules elsewhere that use this group stop doing anything. This can't be undone."
          confirmLabel="Delete group"
          icon={FiTrash2}
          tone="danger"
          onConfirm={() => { const n = confirmDelete; setConfirmDelete(null); remove(n); }}
          onCancel={() => setConfirmDelete(null)}
        />
      )}
    </section>
  );
};

export default SecurityGroupsPanel;
