import { useState } from 'react';
import { ChevronRight, Plus, RefreshCw, Trash2 } from 'lucide-react';
import { runActionResult } from '../agentsApi';
import { useAgentRunner } from '../useAgentJob';
import {
  CardButton, CardHead, ErrorNote, HelpList, HelpP, OfflineNote, Spinner, type AgentCardProps,
} from './common';

const HIVES = ['HKLM', 'HKCU', 'HKCR', 'HKU', 'HKCC'];
const TYPES = ['string', 'expand', 'dword', 'qword', 'multi', 'binary'];
interface RegValue { name: string; type: string; value: unknown }
interface RegKey { hive: string; path: string; values: RegValue[]; subkeys: string[] }

/*
 * Registry editor (info.txt, admin): read a key (values + subkeys, navigable), set a value, delete a value.
 * registry.get / registry.set / registry.delete. Writes change the machine — handle with care.
 */
const RegistryCard = ({ agent, isAdmin, addAlert }: AgentCardProps) => {
  const [hive, setHive] = useState('HKLM');
  const [path, setPath] = useState('SOFTWARE\\Microsoft\\Windows\\CurrentVersion');
  const [data, setData] = useState<RegKey | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [adding, setAdding] = useState(false);
  const [nv, setNv] = useState({ name: '', type: 'string', value: '' });
  const { busy, run } = useAgentRunner(addAlert);
  const titleId = `ag-reg-${agent.id}`;
  const can = isAdmin && agent.online;

  const read = async (h: string, pth: string) => {
    setLoading(true); setErr(null);
    try {
      const res = await runActionResult<RegKey>(agent.id, 'registry.get', { hive: h, path: pth }, { waitS: 15 });
      setHive(res.hive); setPath(res.path); setData(res);
    } catch (e) { setErr((e as Error)?.message || 'Could not read the key.'); setData(null); }
    finally { setLoading(false); }
  };

  const addValue = () =>
    run('reg-add', async () => {
      const value = nv.type === 'dword' || nv.type === 'qword' ? Number(nv.value)
        : nv.type === 'multi' ? nv.value.split('\n') : nv.value;
      await runActionResult(agent.id, 'registry.set', { hive, path, name: nv.name, type: nv.type, value }, { waitS: 15 });
      setAdding(false); setNv({ name: '', type: 'string', value: '' });
      await read(hive, path);
    }, { success: `Set ${nv.name || '(default)'}` });

  const delValue = (name: string) =>
    run(`reg-del-${name}`, async () => {
      await runActionResult(agent.id, 'registry.delete', { hive, path, name }, { waitS: 15 });
      await read(hive, path);
    }, { success: `Deleted ${name}` });

  const show = (v: unknown) => Array.isArray(v) ? v.join(' | ') : String(v);

  return (
    <section aria-labelledby={titleId} className="w-full text-left">
      <CardHead id={titleId} title="Registry"
        help={<>
          <HelpP>Read a registry key's values and subkeys, set a value, or delete one (<code>registry.get</code>, <code>registry.set</code>, <code>registry.delete</code>).</HelpP>
          <HelpList items={[
            'Writes run as SYSTEM and apply at once, with no undo and no confirmation. A wrong value can break Windows or a program.',
            <><strong>HKCU</strong> here is the SYSTEM account's own hive, not the signed-in user's. For a user, open <code>HKU</code> and their SID.</>,
            'Click a subkey to open it. Types: string, expand (with %variables%), dword and qword (numbers), multi (one string per line) and binary.',
          ]} />
        </>}
        badge={<span className="text-xs text-amber-700">Changes affect the machine</span>} />
      {!agent.online && <div className="mb-3"><OfflineNote what="The registry" /></div>}

      <form onSubmit={(e) => { e.preventDefault(); void read(hive, path.trim()); }} className="flex items-center gap-2 mb-2">
        <select value={hive} onChange={(e) => setHive(e.target.value)} disabled={!can} aria-label="Registry hive"
          title="Hive: HKLM machine, HKCU the SYSTEM account, HKCR file types, HKU every user, HKCC hardware profile" 
          className="px-2 py-1.5 text-sm border border-gray-300 rounded-md">{HIVES.map((h) => <option key={h}>{h}</option>)}</select>
        <input value={path} onChange={(e) => setPath(e.target.value)} disabled={!can} spellCheck={false} aria-label="Registry key path"
          title="Key path under the hive, with backslashes; Enter reads it"
          className="flex-1 min-w-0 px-3 py-1.5 font-mono text-sm border border-gray-300 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-500/30 focus:border-blue-500" />
        <button type="submit" disabled={!can || loading} title="Read this key (values and subkeys)" aria-label="Read key"
          className="p-2 rounded-lg text-gray-500 hover:bg-gray-200 disabled:opacity-40">
          <RefreshCw size={15} className={loading ? 'animate-spin' : ''} aria-hidden="true" />
        </button>
      </form>
      {err && <ErrorNote>{err}</ErrorNote>}

      {data && (
        <div className="space-y-2">
          {data.subkeys.length > 0 && (
            <div className="flex flex-wrap gap-1.5">
              {data.subkeys.slice(0, 60).map((sk) => (
                <button key={sk} type="button" onClick={() => void read(hive, `${path}\\${sk}`)}
                  className="inline-flex items-center gap-0.5 px-2 py-0.5 text-xs border border-gray-200 rounded-md text-blue-700 hover:bg-blue-50">
                  <ChevronRight size={11} aria-hidden="true" />{sk}
                </button>
              ))}
            </div>
          )}
          <div className="border border-gray-200 rounded-lg">
            <table className="w-full text-sm text-left">
              <thead className="text-xs text-gray-500 bg-gray-50"><tr><th className="text-left px-3 py-1.5">Name</th><th className="text-left px-2 py-1.5">Type</th><th className="text-left px-2 py-1.5">Value</th><th></th></tr></thead>
              <tbody className="divide-y divide-gray-100">
                {data.values.length === 0 && <tr><td colSpan={4} className="px-3 py-2 text-gray-500">No values.</td></tr>}
                {data.values.map((v) => (
                  <tr key={v.name || '(default)'} className="hover:bg-gray-50">
                    <td className="text-left px-3 py-1 font-mono text-xs truncate max-w-[12rem]" title={v.name}>{v.name || '(Default)'}</td>
                    <td className="text-left px-2 py-1 text-xs text-gray-500">{v.type}</td>
                    <td className="text-left px-2 py-1 font-mono text-xs truncate max-w-[16rem]" title={show(v.value)}>{show(v.value)}</td>
                    <td className="px-2 py-1 text-right">
                      <button type="button" onClick={() => delValue(v.name)} disabled={!can || busy.has(`reg-del-${v.name}`)}
                        title={`Delete ${v.name || '(default)'} now (no confirmation, no undo)`} aria-label={`Delete ${v.name || 'default value'}`}
                        className="p-1 rounded text-red-600 hover:bg-red-50 disabled:opacity-40">
                        {busy.has(`reg-del-${v.name}`) ? <Spinner /> : <Trash2 size={13} aria-hidden="true" />}
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {adding ? (
            <div className="flex flex-wrap items-end gap-2 border border-gray-200 rounded-lg p-2">
              <input value={nv.name} onChange={(e) => setNv({ ...nv, name: e.target.value })} placeholder="Name"
                className="px-2 py-1 text-sm border border-gray-300 rounded-md w-32" aria-label="Value name" />
              <select value={nv.type} onChange={(e) => setNv({ ...nv, type: e.target.value })}
                className="px-2 py-1 text-sm border border-gray-300 rounded-md">{TYPES.map((t) => <option key={t}>{t}</option>)}</select>
              <input value={nv.value} onChange={(e) => setNv({ ...nv, value: e.target.value })} placeholder="Value"
                className="px-2 py-1 text-sm border border-gray-300 rounded-md flex-1 min-w-24 font-mono" aria-label="Value data" />
              <CardButton onClick={addValue} busy={busy.has('reg-add')} disabled={busy.has('reg-add')}
                title="Create the value, or overwrite it if it exists">Set</CardButton>
              <CardButton tone="gray" onClick={() => setAdding(false)}>Cancel</CardButton>
            </div>
          ) : (
            <CardButton tone="gray" onClick={() => setAdding(true)} disabled={!can} title="Create or change a value in this key"><Plus size={13} aria-hidden="true" /> Set a value</CardButton>
          )}
        </div>
      )}
    </section>
  );
};

export default RegistryCard;
