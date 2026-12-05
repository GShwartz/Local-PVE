import { useCallback, useId, useState } from 'react';
import { Bot, Monitor } from 'lucide-react';

export type DashboardView = 'vms' | 'agents';

const STORAGE_KEY = 'lpve-dashboard-view';

const read = (): DashboardView => {
  try { return localStorage.getItem(STORAGE_KEY) === 'agents' ? 'agents' : 'vms'; } catch { return 'vms'; }
};

/** The dashboard's view ("Virtual machines" | "Agents"), persisted in localStorage. */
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
    { id: 'agents', label: 'Agents', icon: Bot },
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
