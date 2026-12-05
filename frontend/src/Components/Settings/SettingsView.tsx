import { useState, type ReactNode } from 'react';
import { Server, ShieldAlert, Save, RefreshCw, Check, Network, Plus, Trash2, Download, Palette, Sun, Moon, Monitor, type LucideIcon } from 'lucide-react';
import { setSchemePreference, useColorScheme, type SchemePreference } from '../../theme';
import AddNodeModal from './AddNodeModal';
import AddDatastoreModal from './AddDatastoreModal';
import { isAgentsOnly } from '../../mode';
import { useAccess } from '../../access';
import Locked from '../common/Locked';
import ReadOnlyNote from '../common/ReadOnlyNote';
import AgentsSettings from './AgentsSettings';
import DatabaseSettings from './DatabaseSettings';

interface SettingsViewProps {
  addAlert: (message: string, type: string) => void;
  auth?: any;
}

/** `locked`: read-only for someone who isn't an admin (shared settings; Appearance stays personal). */
const Section = ({ title, icon: Icon, locked = false, children }: { title: string; icon: LucideIcon; locked?: boolean; children: ReactNode }) => (
  <div className="bg-white rounded-xl border border-gray-200 shadow-sm overflow-hidden mb-5">
    <div className="flex items-center gap-2.5 px-5 py-3.5 border-b border-gray-200 bg-gray-50">
      <Icon size={16} className="text-blue-500" />
      <h3 className="text-sm font-semibold text-gray-700">{title}</h3>
    </div>
    <div className="px-5 py-4"><Locked locked={locked} reason="Only an administrator can change this.">{children}</Locked></div>
  </div>
);

/**
 * Label left, control right; the control wraps under the label when the card is too narrow
 * for both. `stacked` always puts it under the label at full width (for content that wraps,
 * like chip lists).
 */
const Field = ({
  label, description, stacked = false, children,
}: { label: string; description?: string; stacked?: boolean; children: ReactNode }) => (
  <div className={`py-3 border-b border-gray-100 last:border-0 ${stacked ? 'space-y-2' : 'flex flex-wrap items-start justify-between gap-x-6 gap-y-2'}`}>
    <div className={stacked ? 'min-w-0' : 'min-w-[8rem] flex-1'}>
      <p className="text-sm font-medium text-gray-800">{label}</p>
      {description && <p className="text-xs text-gray-400 mt-0.5">{description}</p>}
    </div>
    <div className={stacked ? '' : 'max-w-full flex-shrink-0'}>{children}</div>
  </div>
);

const SCHEME_OPTIONS: { value: SchemePreference; label: string; icon: LucideIcon }[] = [
  { value: 'light',  label: 'Light',  icon: Sun },
  { value: 'dark',   label: 'Dark',   icon: Moon },
  { value: 'system', label: 'System', icon: Monitor },
];

const AppearanceField = () => {
  const { preference, system } = useColorScheme();
  return (
    <Field
      label="Theme"
      description={`System follows your OS setting (currently ${system}).`}
    >
      <div role="radiogroup" aria-label="Theme" className="inline-flex rounded-lg border border-gray-300 bg-gray-100 p-0.5">
        {SCHEME_OPTIONS.map(({ value, label, icon: Icon }) => {
          const active = preference === value;
          return (
            <button
              key={value}
              type="button"
              role="radio"
              aria-checked={active}
              onClick={() => setSchemePreference(value)}
              className={`flex items-center gap-1.5 px-3 py-1 rounded-md text-xs font-semibold transition-colors
                          ${active
                            ? 'bg-white text-gray-900 border border-gray-300 shadow-sm'
                            : 'text-gray-500 border border-transparent hover:text-gray-800'}`}
            >
              <Icon size={13} /> {label}
            </button>
          );
        })}
      </div>
    </Field>
  );
};

interface PVENode { name: string; host: string; port: string; username: string; }
interface Datastore { id: string; name: string; path: string; type: string; node: string; }

const NODES_KEY      = 'local-pve-nodes';
const DATASTORES_KEY = 'local-pve-datastores';

const loadNodes = (): PVENode[] => {
  try { const raw = localStorage.getItem(NODES_KEY); if (raw) return JSON.parse(raw); } catch { /**/ }
  return [];
};
const saveNodes = (nodes: PVENode[]) => {
  try { localStorage.setItem(NODES_KEY, JSON.stringify(nodes)); } catch { /**/ }
};

const loadDatastores = (): Datastore[] => {
  try { const raw = localStorage.getItem(DATASTORES_KEY); if (raw) return JSON.parse(raw); } catch { /**/ }
  return [];
};
const saveDatastores = (ds: Datastore[]) => {
  try { localStorage.setItem(DATASTORES_KEY, JSON.stringify(ds)); } catch { /**/ }
};

const SettingsView = ({ addAlert }: SettingsViewProps) => {
  const pve = !isAgentsOnly(); // an agents-only session hides the Proxmox-only sections
  const { isAdmin } = useAccess(); // everyone may look; only admins change the shared settings
  const [proxmoxHost, setProxmoxHost] = useState(
    typeof window !== 'undefined' ? localStorage.getItem('proxmox_host') || 'pve.home.lab' : 'pve.home.lab'
  );
  const [proxmoxPort, setProxmoxPort] = useState(
    typeof window !== 'undefined' ? localStorage.getItem('proxmox_port') || '8006' : '8006'
  );
  const [verifySSL,        setVerifySSL]        = useState(false);
  const [refetchInterval,  setRefetchInterval]  = useState('2000');
  const [saved,            setSaved]            = useState(false);

  // PVE Nodes
  const [pveNodes,      setPveNodes]      = useState<PVENode[]>(loadNodes);
  const [nodeModalOpen, setNodeModalOpen] = useState(false);

  // Datastores
  const [datastores,  setDatastores]  = useState<Datastore[]>(loadDatastores);
  const [dsModalOpen, setDsModalOpen] = useState(false);

  const handleAddNode = (node: PVENode) => {
    const updated = [...pveNodes, node];
    setPveNodes(updated);
    saveNodes(updated);
    addAlert(`Node "${node.name}" added.`, 'success');
  };

  const handleRemoveNode = (name: string) => {
    const updated = pveNodes.filter(n => n.name !== name);
    setPveNodes(updated);
    saveNodes(updated);
    addAlert(`Node "${name}" removed.`, 'info');
  };

  const handleAddDatastore = (ds: Datastore) => {
    const updated = [...datastores, ds];
    setDatastores(updated);
    saveDatastores(updated);
    addAlert(`Datastore "${ds.name}" added.`, 'success');
  };

  const handleRemoveDatastore = (id: string) => {
    const ds = datastores.find(d => d.id === id);
    const updated = datastores.filter(d => d.id !== id);
    setDatastores(updated);
    saveDatastores(updated);
    if (ds) addAlert(`Datastore "${ds.name}" removed.`, 'info');
  };

  const handleSave = () => {
    localStorage.setItem('proxmox_host', proxmoxHost);
    localStorage.setItem('proxmox_port', proxmoxPort);
    addAlert('Settings saved to local storage. Restart the app to apply.', 'info');
    setSaved(true);
    setTimeout(() => setSaved(false), 2500);
  };

  const handleExportSettings = () => {
    const payload = {
      proxmox_host:           localStorage.getItem('proxmox_host') ?? proxmoxHost,
      proxmox_port:           localStorage.getItem('proxmox_port') ?? proxmoxPort,
      'local-pve-nodes':      pveNodes,
      'local-pve-datastores': datastores,
    };
    const blob = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' });
    const url  = URL.createObjectURL(blob);
    const a    = document.createElement('a');
    a.href = url; a.download = 'local-pve-settings.json'; a.click();
    URL.revokeObjectURL(url);
  };

  // All node options (local + extra) for datastore node dropdown
  const allNodeOptions = [
    { id: proxmoxHost, label: `${proxmoxHost} (local)` },
    ...pveNodes.map(n => ({ id: n.name, label: `${n.name} — ${n.host}` })),
  ];

  return (
    <div className="animate-fade-in-up max-w-4xl">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-3 mb-6">
        <div>
          <h2 className="text-xl font-bold text-gray-900">Settings</h2>
          <p className="text-sm text-gray-500 mt-0.5">Application and connection configuration</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button
            onClick={handleExportSettings}
            className="flex items-center gap-2 whitespace-nowrap px-4 py-2 border border-gray-300 rounded-lg text-sm font-medium text-gray-700 hover:bg-gray-50 transition-colors"
          >
            <Download size={15} /> Export Settings
          </button>
          <button
            onClick={handleSave}
            disabled={!isAdmin}
            title={isAdmin ? undefined : 'Only an administrator can change settings.'}
            className="flex items-center gap-2 whitespace-nowrap px-4 py-2 bg-blue-600 hover:bg-blue-700
                       text-white rounded-lg text-sm font-semibold transition-colors
                       shadow-sm shadow-blue-200 focus:outline-none focus:ring-2 focus:ring-blue-400 focus:ring-offset-1
                       disabled:opacity-50 disabled:cursor-not-allowed disabled:hover:bg-blue-600"
          >
            {saved ? <><Check size={15} /> Saved</> : <><Save size={15} /> Save Changes</>}
          </button>
        </div>
      </div>

      {!isAdmin && <ReadOnlyNote>Read-only: only an administrator can change these settings. Appearance is yours to set.</ReadOnlyNote>}

      {/* Two columns when there is room for both at ≥ 22rem, else one. */}
      <div className="grid gap-4 grid-cols-[repeat(auto-fit,minmax(min(100%,22rem),1fr))]">

        {/* Left column */}
        <div>
          <Section title="Appearance" icon={Palette}>
            <AppearanceField />
          </Section>

          {/* Proxmox connection */}
          {pve && <Section title="Proxmox Connection" icon={Server} locked={!isAdmin}>
            <Field label="Proxmox Host" description="Hostname or IP address of the Proxmox server">
              <input
                type="text"
                value={proxmoxHost}
                onChange={e => setProxmoxHost(e.target.value)}
                className="border border-gray-300 rounded-lg px-3 py-1.5 text-sm text-gray-800 w-48
                           focus:outline-none focus:ring-2 focus:ring-blue-500/30 focus:border-blue-500 transition-colors"
              />
            </Field>
            <Field label="Proxmox Port" description="API port (default: 8006)">
              <input
                type="text"
                value={proxmoxPort}
                onChange={e => setProxmoxPort(e.target.value)}
                className="border border-gray-300 rounded-lg px-3 py-1.5 text-sm text-gray-800 w-28
                           focus:outline-none focus:ring-2 focus:ring-blue-500/30 focus:border-blue-500 transition-colors"
              />
            </Field>
            <Field label="Verify SSL Certificate" description="Disable for self-signed certificates">
              <button
                onClick={() => setVerifySSL(v => !v)}
                className={`relative inline-flex h-6 w-11 items-center rounded-full transition-colors
                            ${verifySSL ? 'bg-blue-600' : 'bg-gray-200'}`}
              >
                <span className={`inline-block h-4 w-4 transform rounded-full bg-[#fff] shadow transition-transform
                                  ${verifySSL ? 'translate-x-6' : 'translate-x-1'}`} />
              </button>
            </Field>
          </Section>}
        </div>

        {/* Right column */}
        <div>
          {/* Dashboard */}
          {pve && <Section title="Dashboard" icon={RefreshCw} locked={!isAdmin}>
            <Field label="VM Refresh Interval" description="How often to poll Proxmox for VM status (milliseconds)">
              <select
                value={refetchInterval}
                onChange={e => setRefetchInterval(e.target.value)}
                className="border border-gray-300 rounded-lg px-3 py-1.5 text-sm text-gray-800 bg-white
                           focus:outline-none focus:ring-2 focus:ring-blue-500/30 focus:border-blue-500 transition-colors"
              >
                <option value="1000">1 second</option>
                <option value="2000">2 seconds</option>
                <option value="5000">5 seconds</option>
                <option value="10000">10 seconds</option>
              </select>
            </Field>
          </Section>}

          {/* Infrastructure */}
          {pve && <Section title="Infrastructure" icon={Network} locked={!isAdmin}>
            {/* PVE Nodes */}
            <Field label="PVE Nodes" description="Proxmox VE nodes managed by this application">
              <button
                onClick={() => setNodeModalOpen(true)}
                className="flex items-center gap-1.5 px-3 py-1.5 bg-blue-600 hover:bg-blue-700 text-white rounded-lg text-xs font-semibold transition-colors shadow-sm"
              >
                <Plus size={13} /> Add Node
              </button>
            </Field>
            <div className="mt-3 space-y-2 mb-4">
              {/* Local node — non-removable */}
              <div className="flex items-center justify-between px-3 py-2 bg-blue-50 rounded-lg border border-blue-100">
                <div>
                  <div className="flex items-center gap-2">
                    <p className="text-sm font-medium text-gray-800">{proxmoxHost}</p>
                    <span className="text-[10px] font-semibold text-blue-600 bg-blue-100 px-1.5 py-0.5 rounded uppercase tracking-wide">local</span>
                  </div>
                  <p className="text-xs text-gray-400 font-mono">{proxmoxHost}:{proxmoxPort}</p>
                </div>
              </div>
              {/* Additional nodes */}
              {pveNodes.map(n => (
                <div key={n.name} className="flex items-center justify-between px-3 py-2 bg-gray-50 rounded-lg border border-gray-100">
                  <div>
                    <p className="text-sm font-medium text-gray-800">{n.name}</p>
                    <p className="text-xs text-gray-400 font-mono">{n.host}:{n.port}{n.username && ` · ${n.username}`}</p>
                  </div>
                  <button
                    onClick={() => handleRemoveNode(n.name)}
                    className="p-1.5 text-gray-400 hover:text-red-600 hover:bg-red-50 rounded-md transition-colors"
                    title="Remove node"
                  >
                    <Trash2 size={14} />
                  </button>
                </div>
              ))}
            </div>

            {/* Datastores */}
            <Field label="Datastores" description="Storage locations managed by this application">
              <button
                onClick={() => setDsModalOpen(true)}
                className="flex items-center gap-1.5 px-3 py-1.5 bg-blue-600 hover:bg-blue-700 text-white rounded-lg text-xs font-semibold transition-colors shadow-sm"
              >
                <Plus size={13} /> Add Datastore
              </button>
            </Field>
            <div className="mt-3 space-y-2">
              {datastores.length === 0 ? (
                <p className="text-xs text-gray-400 italic px-1">No datastores configured</p>
              ) : (
                datastores.map(ds => (
                  <div key={ds.id} className="flex items-center justify-between px-3 py-2 bg-gray-50 rounded-lg border border-gray-100">
                    <div>
                      <div className="flex items-center gap-2">
                        <p className="text-sm font-medium text-gray-800">{ds.name}</p>
                        <span className="text-[10px] font-semibold text-gray-500 bg-gray-200 px-1.5 py-0.5 rounded uppercase tracking-wide">{ds.type}</span>
                      </div>
                      <p className="text-xs text-gray-400 font-mono">{ds.path} · {ds.node}</p>
                    </div>
                    <button
                      onClick={() => handleRemoveDatastore(ds.id)}
                      className="p-1.5 text-gray-400 hover:text-red-600 hover:bg-red-50 rounded-md transition-colors"
                      title="Remove datastore"
                    >
                      <Trash2 size={14} />
                    </button>
                  </div>
                ))
              )}
            </div>
          </Section>}

          {/* About */}
          <Section title="About" icon={ShieldAlert}>
            <Field label="Version">
              <span className="text-xs font-mono bg-gray-100 text-gray-600 px-2 py-1 rounded border border-gray-200">
                v1.0.0
              </span>
            </Field>
          </Section>
        </div>
      </div>

      {/* Database: sizing estimate, backend pool, history clean-up, PostgreSQL settings (DatabaseSettings.tsx) */}
      {/* Admin-only on the backend too (pool, retention, clean-up). */}
      {isAdmin && <DatabaseSettings addAlert={addAlert} />}

      {/* Agents: action defaults, global and per agent (AgentsSettings.tsx) */}
      <AgentsSettings addAlert={addAlert} />

      {nodeModalOpen && (
        <AddNodeModal
          onClose={() => setNodeModalOpen(false)}
          onAdd={handleAddNode}
          addAlert={addAlert}
        />
      )}

      {dsModalOpen && (
        <AddDatastoreModal
          onClose={() => setDsModalOpen(false)}
          onAdd={handleAddDatastore}
          addAlert={addAlert}
          nodeOptions={allNodeOptions}
          defaultNode={pveNodes[0]?.name ?? proxmoxHost}
        />
      )}
    </div>
  );
};

export default SettingsView;
