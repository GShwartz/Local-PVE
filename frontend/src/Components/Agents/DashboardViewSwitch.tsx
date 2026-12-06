import { useCallback, useId, useState } from 'react';
import { Bot, Box, LayoutGrid, Monitor } from 'lucide-react';

/** 'all' shows the VM, container and agent tables together (sessions with Proxmox only). */
export type DashboardView = 'vms' | 'containers' | 'agents' | 'all';

const STORAGE_KEY = 'lpve-dashboard-view';

const read = (): DashboardView => {
  try {
    const v = localStorage.getItem(STORAGE_KEY);
    return v === 'agents' || v === 'all' || v === 'containers' ? v : 'vms';
  } catch {
    return 'vms';
  }
};

/** The dashboard's view ("Virtual machines" | "LXC Containers" | "Agents" | "All"), persisted in localStorage. */
export const useDashboardView = () => {
  const [view, setViewState] = useState<DashboardView>(read);
  const setView = useCallback((v: DashboardView) => {
    setViewState(v);
    try { localStorage.setItem(STORAGE_KEY, v); } catch { /* private mode: not persisted */ }
  }, []);
  return [view, setView] as const;
};

/*
 * Segmented control: native radio buttons in a fieldset, so the browser gives radio-group
 * semantics and keyboard behaviour (Tab into the group, arrow keys move and select). The
 * labels are styled as segments (agents.css .lp-seg); the inputs stay in the accessibility tree.
 */
const DashboardViewSwitch = ({ value, onChange }: { value: DashboardView; onChange: (v: DashboardView) => void }) => {
  const name = useId();
  const options: { id: DashboardView; label: string; icon: typeof Monitor }[] = [
    { id: 'vms', label: 'Virtual machines', icon: Monitor },
    { id: 'containers', label: 'LXC Containers', icon: Box },
    { id: 'agents', label: 'Agents', icon: Bot },
    { id: 'all', label: 'All', icon: LayoutGrid },
  ];
  return (
    <fieldset className="lp-seg">
      <legend className="sr-only">Dashboard view</legend>
      {options.map(({ id, label, icon: Icon }) => (
        <label key={id}>
          <input type="radio" name={name} value={id} checked={value === id} onChange={() => onChange(id)} />
          <span><Icon size={15} aria-hidden="true" />{label}</span>
        </label>
      ))}
    </fieldset>
  );
};

export default DashboardViewSwitch;
