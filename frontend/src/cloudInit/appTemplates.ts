/*
 * Built-in example Cloud-Init templates, one per app in Deploy Application.
 *
 * The YAML files in ./templates are the only source: Vite bundles them as text, and each file's header
 * (@app, @name, @description, @os, @var) says what it is and which variables the user fills in
 * (see templateVars.ts). They show up as read-only examples in the Cloud-Init Template Builder and in every
 * template picker; "Copy to my templates" makes an editable copy in localStorage.
 */
import { parseTemplate, type TemplateMeta } from './templateVars';

const files = import.meta.glob<string>('./templates/*.yaml', { eager: true, query: '?raw', import: 'default' });

/** Same shape as the Template Builder's templates in localStorage. */
export interface CiTemplate {
  id: string;
  name: string;
  description: string;
  targetOS: string;
  deployMode?: 'user_data' | 'ci_drive';
  phases: { phase: number; label: string; userData: string }[];
  /** Built-in example (read-only; not in localStorage). */
  example?: boolean;
}

export interface AppTemplate {
  /** Deploy Application's app id, such as 'nginx'. */
  appId: string;
  /** Template id used by the pickers: 'example-<appId>'. */
  id: string;
  name: string;
  description: string;
  text: string;
  meta: TemplateMeta;
}

/** Deploy Application's order. */
const ORDER = ['nginx', 'caddy', 'postgresql', 'mysql', 'redis', 'mariadb', 'docker', 'k3s', 'gitlab-runner', 'grafana',
  'prometheus', 'pihole', 'nextcloud'];

export const APP_TEMPLATES: AppTemplate[] = Object.entries(files)
  .map(([path, text]) => {
    const meta = parseTemplate(text);
    const appId = meta.app ?? path.replace(/^.*\//, '').replace(/\.yaml$/, '');
    return {
      appId,
      id: `example-${appId}`,
      name: meta.name ?? appId,
      description: meta.description ?? '',
      text,
      meta,
    };
  })
  .sort((a, b) => {
    const ia = ORDER.indexOf(a.appId), ib = ORDER.indexOf(b.appId);
    return (ia < 0 ? 999 : ia) - (ib < 0 ? 999 : ib) || a.name.localeCompare(b.name);
  });

export const appTemplateFor = (appId: string): AppTemplate | undefined => APP_TEMPLATES.find((t) => t.appId === appId);

/** The examples in the Template Builder's format. */
export const EXAMPLE_CI_TEMPLATES: CiTemplate[] = APP_TEMPLATES.map((t) => ({
  id: t.id,
  name: `${t.name} (example)`,
  description: t.description,
  targetOS: 'Linux',
  deployMode: 'user_data',
  phases: [{ phase: 1, label: 'Phase 1', userData: t.text }],
  example: true,
}));

export const CI_TEMPLATES_KEY = 'local-pve-ci-templates';

/** The user's own templates (Template Builder, localStorage). */
export const loadUserCiTemplates = (): CiTemplate[] => {
  try {
    const raw = localStorage.getItem(CI_TEMPLATES_KEY);
    const parsed = raw ? JSON.parse(raw) : [];
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
};

/** A template by id: the user's own first, then the built-in examples. */
export const findCiTemplate = (id: string): CiTemplate | undefined =>
  id ? loadUserCiTemplates().find((t) => t.id === id) ?? EXAMPLE_CI_TEMPLATES.find((t) => t.id === id) : undefined;

/** The script a template delivers (phase 1). */
export const templateScript = (t: CiTemplate | undefined): string => t?.phases?.[0]?.userData ?? '';
