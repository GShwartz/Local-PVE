/*
 * Cloud-Init template variables (pure: no React, no DOM).
 *
 * A template declares what the user may change in comment lines near the top:
 *
 *   # @var NAME | kind | Label | default | help text
 *
 * and uses each one as ${NAME} (upper case, digits, _). Filling replaces every ${NAME} in one pass.
 * Any ${NAME} without an @var line still becomes a required text field.
 *
 * Kinds (append ? to make a field optional, i.e. it may be left empty):
 *   text, host, ident, int, port, secret, email, cidr, duration, size, url, list, choice:a/b/c
 *
 * The app templates put every ${NAME} inside a single-quoted shell assignment in a YAML block scalar, so the
 * only characters that could break them are newline, quotes and backslash: no value may contain those.
 */

export type VarKind =
  | 'text' | 'host' | 'ident' | 'int' | 'port' | 'secret' | 'email' | 'cidr' | 'duration' | 'size' | 'url' | 'list'
  | 'choice';

export interface TemplateVar {
  name: string;
  kind: VarKind;
  label: string;
  default: string;
  help: string;
  optional: boolean;
  /** For kind 'choice'. */
  choices: string[];
}

export interface TemplateMeta {
  app?: string;
  name?: string;
  description?: string;
  /** Base OS labels the template was written for (as Deploy Application names them); first = default. */
  os: string[];
  vars: TemplateVar[];
}

const PLACEHOLDER = /\$\{([A-Z][A-Z0-9_]*)\}/g;
const VAR_LINE = /^#\s*@var\s+([A-Z][A-Z0-9_]*)\s*\|([^|]*)\|([^|]*)\|([^|]*)\|?(.*)$/;
const META_LINE = /^#\s*@(app|name|description|os)\s+(.+)$/;
const KINDS: VarKind[] = ['text', 'host', 'ident', 'int', 'port', 'secret', 'email', 'cidr', 'duration', 'size', 'url',
  'list', 'choice'];

/** Every ${NAME} in the text, in order of first use. */
export const placeholders = (text: string): string[] => {
  const seen: string[] = [];
  for (const m of text.matchAll(PLACEHOLDER)) if (!seen.includes(m[1])) seen.push(m[1]);
  return seen;
};

const parseKind = (raw: string): { kind: VarKind; optional: boolean; choices: string[] } => {
  let k = raw.trim();
  const optional = k.endsWith('?');
  if (optional) k = k.slice(0, -1).trim();
  if (k.startsWith('choice:')) {
    return { kind: 'choice', optional, choices: k.slice(7).split('/').map((c) => c.trim()).filter(Boolean) };
  }
  return { kind: (KINDS as string[]).includes(k) ? (k as VarKind) : 'text', optional, choices: [] };
};

/** Read the @app/@name/@description/@os/@var header and add a text field for any undeclared ${NAME}. */
export const parseTemplate = (text: string): TemplateMeta => {
  const meta: TemplateMeta = { os: [], vars: [] };
  for (const raw of text.split(/\r?\n/)) {
    const line = raw.trim();
    if (!line.startsWith('#')) continue;
    const v = VAR_LINE.exec(line);
    if (v) {
      const [, name, kindRaw, label, def, help] = v;
      if (meta.vars.some((x) => x.name === name)) continue;
      meta.vars.push({ name, ...parseKind(kindRaw), label: label.trim() || name, default: def.trim(), help: help.trim() });
      continue;
    }
    const m = META_LINE.exec(line);
    if (m) {
      const value = m[2].trim();
      if (m[1] === 'os') meta.os = value.split(',').map((s) => s.trim()).filter(Boolean);
      else if (!meta[m[1] as 'app' | 'name' | 'description']) meta[m[1] as 'app' | 'name' | 'description'] = value;
    }
  }
  // Only placeholders that are actually used become fields; an @var nobody uses is dropped.
  const used = placeholders(text);
  meta.vars = meta.vars.filter((v) => used.includes(v.name));
  for (const name of used) {
    if (!meta.vars.some((v) => v.name === name)) {
      meta.vars.push({ name, kind: 'text', label: name, default: '', help: '', optional: false, choices: [] });
    }
  }
  return meta;
};

export const initialValues = (vars: TemplateVar[]): Record<string, string> =>
  Object.fromEntries(vars.map((v) => [v.name, v.kind === 'choice' && !v.default ? v.choices[0] ?? '' : v.default]));

const FORBIDDEN = /[\r\n'"\\`]/;
const RULES: Partial<Record<VarKind, [RegExp, string]>> = {
  host: [/^[A-Za-z0-9._%*:-]+$/, 'Use letters, digits and . _ - % * : only (no spaces).'],
  ident: [/^[A-Za-z_][A-Za-z0-9_]{0,62}$/, 'Start with a letter or _, then letters, digits or _ (at most 63).'],
  int: [/^\d{1,9}$/, 'Enter a whole number.'],
  email: [/^[^\s@]+@[^\s@]+\.[^\s@]+$/, 'Enter an email address in the format you@example.com.'],
  cidr: [/^(\d{1,3}\.){3}\d{1,3}\/\d{1,2}$|^[0-9A-Fa-f:]+\/\d{1,3}$/, 'Enter a network such as 10.0.0.0/24.'],
  duration: [/^\d+(ms|s|m|h|d|w|y)$/, 'Enter a number and a unit, such as 15s, 30m or 15d.'],
  size: [/^\d+(b|k|kb|m|mb|g|gb)$/i, 'Enter a number and a unit, such as 10m, 256mb or 1gb.'],
  url: [/^https?:\/\/[^\s]+$/, 'Enter a URL that starts with http:// or https://.'],
  list: [/^[A-Za-z0-9._:/-]+(,[A-Za-z0-9._:/-]+)*$/, 'Separate items with commas, without spaces.'],
};

/** The problem with one value, or null when it is fine. */
export const validateValue = (v: TemplateVar, value: string): string | null => {
  if (value === '') return v.optional ? null : 'Required.';
  if (FORBIDDEN.test(value)) return 'Quotes, backslashes, backticks and line breaks are not allowed.';
  if (value !== value.trim()) return 'Remove the spaces at the start or end.';
  if (v.kind === 'secret') {
    if (/\s/.test(value)) return 'No spaces.';
    if (value.length < 8) return 'At least 8 characters.';
    return null;
  }
  if (v.kind === 'port') {
    const n = /^\d{1,5}$/.test(value) ? Number(value) : NaN;
    return n >= 1 && n <= 65535 ? null : 'Enter a port from 1 to 65535.';
  }
  if (v.kind === 'choice') return v.choices.includes(value) ? null : `Choose one of: ${v.choices.join(', ')}.`;
  const rule = RULES[v.kind];
  return rule && !rule[0].test(value) ? rule[1] : null;
};

export const validateAll = (vars: TemplateVar[], values: Record<string, string>): Record<string, string> => {
  const errors: Record<string, string> = {};
  for (const v of vars) {
    const err = validateValue(v, values[v.name] ?? '');
    if (err) errors[v.name] = err;
  }
  return errors;
};

/** Replace every ${NAME} (one pass, so a value is never substituted again). Check validateAll first. */
export const fillTemplate = (text: string, values: Record<string, string>): string =>
  text.replace(PLACEHOLDER, (whole, name: string) => (name in values ? values[name] : whole));

/** The filled text with every secret replaced by •••, for previews. */
export const previewTemplate = (text: string, vars: TemplateVar[], values: Record<string, string>): string => {
  const shown = { ...values };
  for (const v of vars) if (v.kind === 'secret' && shown[v.name]) shown[v.name] = '••••••••';
  return fillTemplate(text, shown);
};
