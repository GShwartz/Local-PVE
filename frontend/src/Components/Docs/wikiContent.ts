/*
 * The bundled user documentation. src/wiki is a copy of docs/wiki made by scripts/sync-wiki.mjs (predev/prebuild);
 * edit docs/wiki, never src/wiki.
 *
 * Pages load on demand (one small chunk each); images are bundled assets (hashed URLs).
 */

const pageLoaders = import.meta.glob<string>('../../wiki/*.md', { query: '?raw', import: 'default' });
const imageUrls = import.meta.glob<string>('../../wiki/images/*', { eager: true, query: '?url', import: 'default' });

const baseName = (path: string) => path.slice(path.lastIndexOf('/') + 1);

/** Page name (file name without .md, e.g. "Home", "_Sidebar") → loader. */
const pages = new Map<string, () => Promise<string>>(
  Object.entries(pageLoaders).map(([path, load]) => [baseName(path).replace(/\.md$/i, ''), load]),
);

/** "images/x.png" → bundled URL. */
const images = new Map<string, string>(
  Object.entries(imageUrls).map(([path, url]) => [`images/${baseName(path)}`, url]),
);

export const HOME_PAGE = 'Home';
export const SIDEBAR_PAGE = '_Sidebar';

export const hasPage = (name: string) => pages.has(name);

export const loadPage = async (name: string): Promise<string | null> => {
  const load = pages.get(name);
  return load ? load() : null;
};

export const imageUrl = (src: string): string | undefined => images.get(src.replace(/^\.\//, ''));
