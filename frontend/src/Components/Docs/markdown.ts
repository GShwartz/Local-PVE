import MarkdownIt from 'markdown-it';
import { imageUrl } from './wikiContent';

/*
 * Markdown → HTML for the Documentation page (markdown-it, CommonMark + GFM tables).
 *
 * Safety: `html: false` escapes every raw HTML tag in the source, and markdown-it's validateLink drops
 * javascript:/vbscript:/data: (except images) URLs, so the output only holds markup markdown-it made. On top:
 * - links to other pages (`Agents.md`, `Agents.md#files`) become `?doc=Agents#files` with data-doc/data-hash,
 *   which the page handles itself; external links open in a new tab (noopener);
 * - images resolve only to files bundled from docs/wiki/images; anything else is shown as its alt text;
 * - headings get GitHub-style ids, so `#section` links work here and on a GitHub wiki alike;
 * - a `[[TOC]]` line (not GitHub syntax: pages should carry a written "Contents" list) becomes one, as a fallback.
 */

export interface DocHeading {
  id: string;
  text: string;
  level: number;
}

export interface RenderedDoc {
  html: string;
  title: string;
  headings: DocHeading[];
}

/** GitHub's heading anchor: lower case, punctuation dropped, every space a hyphen. */
export const slugify = (text: string) =>
  text.trim().toLowerCase().replace(/[^\p{L}\p{N}\s_-]/gu, '').replace(/\s/g, '-');

const DOC_LINK = /^(?:\.\/)?([A-Za-z0-9_-]+)\.md(?:#([A-Za-z0-9_-]+))?$/;
const EXTERNAL = /^(?:https?:|mailto:)/i;

const md = new MarkdownIt({ html: false, linkify: false, typographer: false });

const escapeHtml = (s: string) => md.utils.escapeHtml(s);

md.renderer.rules.link_open = (tokens, idx, options, _env, self) => {
  const token = tokens[idx];
  const href = token.attrGet('href') ?? '';
  const doc = DOC_LINK.exec(href);
  if (doc) {
    token.attrSet('href', `?doc=${encodeURIComponent(doc[1])}${doc[2] ? `#${doc[2]}` : ''}`);
    token.attrSet('data-doc', doc[1]);
    if (doc[2]) token.attrSet('data-hash', doc[2]);
  } else if (EXTERNAL.test(href)) {
    token.attrSet('target', '_blank');
    token.attrSet('rel', 'noopener noreferrer');
  } else if (!href.startsWith('#')) {
    // A relative link outside docs/wiki (e.g. ../README.md) isn't bundled: keep the text, drop the dead link.
    token.attrs = (token.attrs ?? []).filter(([name]) => name !== 'href');
    token.attrSet('data-outside', href);
    token.attrSet('title', `Not part of the bundled documentation: ${href}`);
  }
  return self.renderToken(tokens, idx, options);
};

md.renderer.rules.image = (tokens, idx) => {
  const token = tokens[idx];
  const alt = token.children?.map((c) => c.content).join('') ?? token.content;
  const url = imageUrl(token.attrGet('src') ?? '');
  if (!url) return `<span class="lp-docs-missing-img">[${escapeHtml(alt)}]</span>`;
  const title = token.attrGet('title');
  return `<img src="${escapeHtml(url)}" alt="${escapeHtml(alt)}"${title ? ` title="${escapeHtml(title)}"` : ''} loading="lazy" decoding="async">`;
};

// Wide tables scroll inside their own box (keyboard-scrollable), never the page.
md.renderer.rules.table_open = () => '<div class="lp-docs-table" tabindex="0" role="region" aria-label="Table"><table>\n';
md.renderer.rules.table_close = () => '</table></div>\n';

const inlineText = (children: { type: string; content: string }[] | null | undefined) =>
  (children ?? []).filter((c) => c.type === 'text' || c.type === 'code_inline').map((c) => c.content).join('');

const render = (source: string): RenderedDoc => {
  const env = {};
  const tokens = md.parse(source, env);
  const used = new Map<string, number>();
  const headings: DocHeading[] = [];
  let title = '';
  tokens.forEach((token, i) => {
    if (token.type !== 'heading_open') return;
    const text = inlineText(tokens[i + 1]?.children);
    const base = slugify(text) || 'section';
    const n = used.get(base) ?? 0;
    used.set(base, n + 1);
    const id = n ? `${base}-${n}` : base;
    token.attrSet('id', id);
    token.attrSet('tabindex', '-1');
    const level = Number(token.tag.slice(1));
    if (level === 1 && !title) title = text;
    if (level === 2 || level === 3) headings.push({ id, text, level });
  });
  return { html: md.renderer.render(tokens, md.options, env), title, headings };
};

const TOC_MARKER = /^\[\[TOC\]\][ \t]*$/m;

/** Backslash-escapes the characters that would turn heading text back into Markdown syntax. */
const escapeInline = (text: string) => text.replace(/[\\`*_[\]<>]/g, (c) => `\\${c}`);

const tocMarkdown =(headings: DocHeading[]) =>
  '**Contents**\n\n' +
  headings.map((h) => `${h.level === 3 ? '  ' : ''}- [${escapeInline(h.text)}](#${h.id})`).join('\n');

export const renderMarkdown = (source: string): RenderedDoc => {
  const doc = render(source);
  return TOC_MARKER.test(source) ? render(source.replace(TOC_MARKER, tocMarkdown(doc.headings))) : doc;
};
