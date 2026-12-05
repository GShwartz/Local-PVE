import { useEffect, useId, useRef, useState, type RefObject } from 'react';
import { Eye, EyeOff } from 'lucide-react';
import '../CSS/ci-vars.css';
import { useUserInvalidAria } from '../Components/Settings/AgentsSettings';
import { validateValue, type TemplateVar } from './templateVars';

/*
 * One field per template variable (see templateVars.ts). Each field's rule is set with setCustomValidity, so the
 * browser's own :user-invalid shows the error only after the user leaves the field or the caller runs
 * formRef.current.requestSubmit() (which also focuses the first bad field). Mount it with a key per template so
 * a new template starts without errors.
 */

interface Props {
  vars: TemplateVar[];
  values: Record<string, string>;
  onChange: (name: string, value: string) => void;
  /** The caller checks the fields with formRef.current?.requestSubmit() before it deploys (useTemplateVars.fill). */
  formRef: RefObject<HTMLFormElement>;
  title?: string;
  /** Shown under the title. */
  intro?: string;
}

const NO_SPELLCHECK = new Set(['host', 'ident', 'secret', 'email', 'cidr', 'duration', 'size', 'url', 'list']);
const INPUT_TYPE: Record<string, string> = { email: 'email', url: 'url' };

const Field = ({ v, id, value, onChange }: { v: TemplateVar; id: string; value: string; onChange: (s: string) => void }) => {
  const ref = useRef<HTMLInputElement & HTMLSelectElement>(null);
  const [shown, setShown] = useState(false);
  const error = validateValue(v, value);
  useEffect(() => { ref.current?.setCustomValidity(error ?? ''); }, [error]);

  const hintId = v.help ? `${id}-hint` : undefined;
  const errId = `${id}-err`;
  const common = {
    id,
    name: v.name,
    required: !v.optional,
    'aria-describedby': hintId,
    'data-error': errId,
    className: 'lp-civ-input',
  };

  let control;
  if (v.kind === 'choice') {
    control = (
      <select ref={ref} {...common} value={value} onChange={(e) => onChange(e.target.value)}>
        {v.choices.map((c) => <option key={c} value={c}>{c}</option>)}
      </select>
    );
  } else if (v.kind === 'secret') {
    control = (
      <span className="lp-civ-secret">
        <input
          ref={ref}
          {...common}
          type={shown ? 'text' : 'password'}
          autoComplete="new-password"
          spellCheck={false}
          autoCapitalize="off"
          value={value}
          onChange={(e) => onChange(e.target.value)}
        />
        <button
          type="button"
          className="lp-civ-show"
          aria-pressed={shown}
          aria-controls={id}
          title={shown ? 'Hide' : 'Show'}
          onClick={() => setShown((s) => !s)}
        >
          {shown ? <EyeOff size={14} aria-hidden="true" /> : <Eye size={14} aria-hidden="true" />}
          <span className="sr-only">Show {v.label}</span>
        </button>
      </span>
    );
  } else {
    control = (
      <input
        ref={ref}
        {...common}
        type={INPUT_TYPE[v.kind] ?? 'text'}
        inputMode={v.kind === 'int' || v.kind === 'port' ? 'numeric' : undefined}
        autoComplete="off"
        spellCheck={NO_SPELLCHECK.has(v.kind) ? false : undefined}
        autoCapitalize={NO_SPELLCHECK.has(v.kind) ? 'off' : undefined}
        placeholder={v.optional ? 'Optional' : undefined}
        value={value}
        onChange={(e) => onChange(e.target.value)}
      />
    );
  }

  return (
    <div className="lp-civ-field">
      <label htmlFor={id} className="lp-civ-label">
        {v.label}
        {v.optional && <span className="lp-civ-opt"> (optional)</span>}
      </label>
      {/* Hint above the field, so autofill pop-ups and keyboards don't cover it. */}
      {v.help && <span id={hintId} className="lp-civ-hint">{v.help}</span>}
      {control}
      <span id={errId} className="lp-civ-err">Error: {error ?? ''}</span>
    </div>
  );
};

const TemplateVariablesForm = ({ vars, values, onChange, formRef, title = 'App settings', intro }: Props) => {
  const base = useId();
  const announcerRef = useRef<HTMLDivElement>(null);
  useUserInvalidAria(formRef, announcerRef);

  return (
    <form ref={formRef} className="lp-civ" onSubmit={(e) => e.preventDefault()} aria-labelledby={`${base}-title`}>
      <p id={`${base}-title`} className="lp-civ-title">{title}</p>
      {intro && <p className="lp-civ-intro">{intro}</p>}
      <div className="lp-civ-grid">
        {vars.map((v) => (
          <Field
            key={v.name}
            v={v}
            id={`${base}-${v.name}`}
            value={values[v.name] ?? ''}
            onChange={(s) => onChange(v.name, s)}
          />
        ))}
      </div>
      <div ref={announcerRef} className="sr-only" aria-live="polite" />
    </form>
  );
};

export default TemplateVariablesForm;
