#!/usr/bin/env node
/*
 * Publishes the user documentation (docs/wiki, the single source) to the GitHub repo's Wiki tab.
 *
 * The wiki is its own git repo (<origin>.wiki.git). This clones it into a temporary folder, replaces its pages
 * and images with docs/wiki, commits and pushes. The wiki must exist first (GitHub creates it when the first page
 * is saved in the web interface).
 *
 *   npm run wiki:publish                  publish (from frontend/)
 *   npm run wiki:publish -- --dry-run     show what would change, push nothing
 *
 * Links: docs/wiki links to other pages as `Page.md#anchor` (works in the app and when browsing the repo). Wiki page
 * addresses have no `.md`, so those links are rewritten to `Page#anchor` in the wiki copy only. Images stay in
 * `images/`. Only Markdown files and images directly under docs/wiki and in docs/wiki/images are published; any other
 * page in the wiki is removed (the wiki mirrors docs/wiki).
 *
 * Optional: WIKI_REMOTE overrides the wiki repo URL.
 */
import { execFileSync } from 'node:child_process';
import { copyFileSync, existsSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, rmSync, statSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const ROOT = resolve(here, '..', '..');
const SRC = join(ROOT, 'docs', 'wiki');
const MD = /\.md$/i;
const IMG = /\.(png|jpe?g|gif|webp|svg)$/i;
const dryRun = process.argv.includes('--dry-run');

const git = (args, cwd = ROOT, opts = {}) =>
  execFileSync('git', args, { cwd, encoding: 'utf8', stdio: ['ignore', 'pipe', 'pipe'], ...opts }).trim();

const wikiRemote = () => {
  if (process.env.WIKI_REMOTE) return process.env.WIKI_REMOTE;
  const origin = git(['remote', 'get-url', 'origin']);
  return origin.replace(/\.git$/, '') + '.wiki.git';
};

/** `](Page.md#x)` -> `](Page#x)` for links to other pages in the same folder; nothing else changes. */
export const toWikiLinks = (md) => md.replace(/\]\(([A-Za-z0-9_-]+)\.md(#[^)\s]*)?\)/g, (_, page, hash = '') => `](${page}${hash})`);

const listSource = () => {
  const files = readdirSync(SRC).filter((n) => MD.test(n) && statSync(join(SRC, n)).isFile());
  const imgDir = join(SRC, 'images');
  const images = existsSync(imgDir) ? readdirSync(imgDir).filter((n) => IMG.test(n)).map((n) => `images/${n}`) : [];
  return { files, images };
};

const main = () => {
  if (!existsSync(SRC)) throw new Error(`No ${SRC}`);
  const remote = wikiRemote();
  const work = mkdtempSync(join(tmpdir(), 'lpve-wiki-'));
  try {
    try {
      git(['clone', '--quiet', '--depth', '1', remote, work]);
    } catch (e) {
      throw new Error(`Couldn't clone ${remote}. Does the wiki exist yet? (Save the first page in the repo's Wiki tab.)\n${e.stderr || e.message}`);
    }

    // Mirror: drop every page and image the wiki has, then write docs/wiki's.
    for (const name of readdirSync(work)) {
      if (name === '.git') continue;
      rmSync(join(work, name), { recursive: true, force: true });
    }
    const { files, images } = listSource();
    for (const name of files) writeFileSync(join(work, name), toWikiLinks(readFileSync(join(SRC, name), 'utf8')));
    if (images.length) mkdirSync(join(work, 'images'), { recursive: true });
    for (const rel of images) copyFileSync(join(SRC, rel), join(work, rel));

    git(['add', '-A'], work);
    const changed = git(['status', '--porcelain'], work);
    if (!changed) {
      console.log(`wiki:publish: the wiki already matches docs/wiki (${files.length} pages, ${images.length} images).`);
      return;
    }
    console.log(changed.split('\n').length + ' file(s) change:\n' + git(['diff', '--cached', '--stat'], work).split('\n').slice(-1)[0]);
    if (dryRun) {
      console.log('wiki:publish --dry-run: nothing pushed.');
      return;
    }
    const ref = `${git(['rev-parse', '--abbrev-ref', 'HEAD'])}@${git(['rev-parse', '--short', 'HEAD'])}`;
    git(['commit', '--quiet', '-m', `Sync from docs/wiki (${ref})`], work);
    git(['push', '--quiet', 'origin', 'HEAD'], work, { stdio: ['ignore', 'pipe', 'inherit'] });
    console.log(`wiki:publish: pushed ${files.length} pages and ${images.length} images to ${remote}`);
  } finally {
    rmSync(work, { recursive: true, force: true });
  }
};

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  try {
    main();
  } catch (e) {
    console.error(String(e.message || e));
    process.exit(1);
  }
}
