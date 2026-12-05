import { useEffect, useMemo, useRef, useState } from 'react';
import { fillTemplate, initialValues, parseTemplate, previewTemplate, validateAll } from './templateVars';

/**
 * The variables of one template script and the values the user typed. Values reset to the template's
 * defaults when the script changes. fill() returns the script with the values in, or null when a value is
 * missing or wrong (then it shows the errors and focuses the first bad field, if the form is on screen).
 */
export const useTemplateVars = (text: string) => {
  const meta = useMemo(() => parseTemplate(text), [text]);
  const [values, setValues] = useState<Record<string, string>>(() => initialValues(meta.vars));
  useEffect(() => { setValues(initialValues(meta.vars)); }, [meta]);
  const formRef = useRef<HTMLFormElement>(null);

  const setValue = (name: string, value: string) => setValues((prev) => ({ ...prev, [name]: value }));
  const errors = useMemo(() => validateAll(meta.vars, values), [meta, values]);
  const ok = Object.keys(errors).length === 0;

  const fill = (): string | null => {
    if (!ok) {
      // A submit attempt (not reportValidity) is what makes :user-invalid match every bad field; the browser
      // also focuses the first one. The form's own submit handler does nothing.
      formRef.current?.requestSubmit();
      return null;
    }
    return fillTemplate(text, values);
  };
  const preview = () => previewTemplate(text, meta.vars, values);

  return { meta, values, setValue, errors, ok, formRef, fill, preview };
};
