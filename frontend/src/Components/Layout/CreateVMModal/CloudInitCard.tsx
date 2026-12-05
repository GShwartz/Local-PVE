import React, { useMemo } from 'react';
import { FileCode, Plus } from 'lucide-react';
import { EXAMPLE_CI_TEMPLATES, loadUserCiTemplates } from '../../../cloudInit/appTemplates';
import TemplateVariablesForm from '../../../cloudInit/TemplateVariablesForm';
import type { useTemplateVars } from '../../../cloudInit/useTemplateVars';

interface CloudInitCardProps {
  value: string;
  onChange: (id: string) => void;
  onNavigateToCloudInit: () => void;
  /** When set, the script picker is disabled and this explains why. */
  disabledReason?: string;
  /** The chosen template's variables and values (kept by the Create VM form, so they survive this dialog closing). */
  templateVars?: ReturnType<typeof useTemplateVars>;
}

const CloudInitCard: React.FC<CloudInitCardProps> = ({ 
  value, 
  onChange, 
  onNavigateToCloudInit,
  disabledReason,
  templateVars: tv,
}) => {
  // The user's templates (Integrations → Cloud-Init, localStorage); the built-in examples are listed after them.
  const ciTemplates = useMemo(() => loadUserCiTemplates(), []);

  const cardCls = 'bg-white rounded-2xl border border-gray-200 p-5 space-y-4 shadow-sm hover:shadow-md transition-shadow duration-300';
  const cardTitle = 'text-[11px] font-bold text-gray-400 uppercase tracking-widest flex items-center gap-2';
  const fieldBase = 'w-full border rounded-xl px-4 py-2.5 text-sm text-gray-800 bg-white focus:outline-none focus:ring-4 focus:ring-blue-500/10 focus:border-blue-500 transition-all border-gray-300 shadow-sm';

  return (
    <div className={cardCls}>
      <div className="flex items-center justify-between mb-1">
        <p className={cardTitle}>
          <FileCode size={12} /> Cloud-Init
        </p>
        <button
          type="button"
          onClick={onNavigateToCloudInit}
          className="flex items-center gap-1 text-[10px] font-black text-blue-600 hover:bg-blue-50 px-2 py-1 rounded-lg transition-colors"
        >
          <Plus size={12} strokeWidth={3} /> NEW TEMPLATE
        </button>
      </div>

      <select
        value={value}
        onChange={(e) => onChange(e.target.value)}
        disabled={!!disabledReason}
        className={`${fieldBase} disabled:bg-gray-50 disabled:cursor-not-allowed`}
      >
        <option value="">Standard OS provisioning</option>
        {ciTemplates.length > 0 && (
          <optgroup label="My templates">
            {ciTemplates.map((t) => (
              <option key={t.id} value={t.id}>
                {t.name} {t.targetOS && `(${t.targetOS})`}
              </option>
            ))}
          </optgroup>
        )}
        <optgroup label="Examples">
          {EXAMPLE_CI_TEMPLATES.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
        </optgroup>
      </select>
      
      {disabledReason && (
        <p className="text-[10px] text-amber-700 font-medium px-1">{disabledReason}</p>
      )}
      {value && !disabledReason && (
        <p className="text-[10px] text-gray-400 font-medium px-1">
          Custom configuration will be applied via user-data.
        </p>
      )}
      {value && !disabledReason && tv && tv.meta.vars.length > 0 && (
        <TemplateVariablesForm
          key={value}
          vars={tv.meta.vars}
          values={tv.values}
          onChange={tv.setValue}
          formRef={tv.formRef}
          title="Script settings"
          intro="The template's variables: only these values change."
        />
      )}
    </div>
  );
};

export default CloudInitCard;
