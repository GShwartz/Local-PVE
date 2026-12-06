// NumberField.tsx — a whole-number input that lets you type freely. The text is kept as typed; the value is
// passed up only while it is a whole number inside [min, max], and leaving the field puts it back in range.
// (Clamping on every keystroke turned "4096" into 512 → 5120 → 51209 …)
import React, { useEffect, useState } from 'react';

interface NumberFieldProps extends Omit<React.InputHTMLAttributes<HTMLInputElement>, 'value' | 'onChange' | 'min' | 'max' | 'type'> {
  value: number;
  onChange: (v: number) => void;
  min: number;
  max: number;
}

const NumberField = ({ value, onChange, min, max, onBlur, onKeyDown, ...rest }: NumberFieldProps) => {
  const [text, setText] = useState(String(value));
  // Follow changes made elsewhere (preset buttons, a form reset) unless the text already means that value.
  useEffect(() => {
    if (Number(text) !== value || text.trim() === '') setText(String(value));
  }, [value]);

  const parsed = /^\d+$/.test(text.trim()) ? Number(text.trim()) : NaN;
  const inRange = Number.isInteger(parsed) && parsed >= min && parsed <= max;

  const commit = () => {
    const v = Number.isFinite(parsed) ? Math.min(max, Math.max(min, Math.round(parsed))) : value;
    setText(String(v));
    if (v !== value) onChange(v);
  };

  return (
    <input
      {...rest}
      type="number"
      inputMode="numeric"
      min={min}
      max={max}
      step={1}
      value={text}
      aria-invalid={!inRange || undefined}
      onChange={(e) => {
        setText(e.target.value);
        const v = /^\d+$/.test(e.target.value.trim()) ? Number(e.target.value.trim()) : NaN;
        if (Number.isInteger(v) && v >= min && v <= max) onChange(v);
      }}
      onBlur={(e) => {
        commit();
        onBlur?.(e);
      }}
      onKeyDown={(e) => {
        // Enter would submit the form with the last in-range value while the field shows another: fix it first.
        if (e.key === 'Enter' && !inRange) { e.preventDefault(); commit(); }
        onKeyDown?.(e);
      }}
    />
  );
};

export default NumberField;
