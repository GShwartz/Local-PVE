import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type MouseEvent } from 'react';
import { BookOpen, ChevronDown } from 'lucide-react';
import { HOME_PAGE, SIDEBAR_PAGE, hasPage, loadPage } from './wikiContent';
import { renderMarkdown, type DocHeading } from './markdown';
import '../../CSS/docs.css';

/*
 * Documentation page: renders the bundled copy of docs/wiki (see wikiContent.ts). Visible to every role and in
 * every login mode; it needs no backend.
 *
 * - The page list comes from docs/wiki/_Sidebar.md (the same file a GitHub wiki shows as its sidebar).
 * - The URL carries the page (`?doc=Agents#files`), so links open in a new tab, Back/Forward work and a
 *   reload stays on the page. The param is removed when you leave the Documentation page.
 * - "On this page" highlights the section in view: CSS scroll-target-group + :target-current where supported,
 *   an IntersectionObserver otherwise; aria-current mirrors it.
 */

const pageFromUrl = () => {
  const name = new URLSearchParams(window.location.search).get('doc');
  return name && hasPage(name) ? name : HOME_PAGE;
};
const hashFromUrl = () => decodeURIComponent(window.location.hash.replace(/^#/, ''));
const docUrl = (name: string, hash?: string) => `${window.location.pathname}?doc=${encodeURIComponent(name)}${hash ? `#${hash}` : ''}`;

type Loaded = { name: string; source: string | null };

function useDocSource(name: string): Loaded | null {
  const [loaded, setLoaded] = useState<Loaded | null>(null);
  useEffect(() => {
    let live = true;
    loadPage(name).then(
      (source) => { if (live) setLoaded({ name, source }); },
      () => { if (live) setLoaded({ name, source: null }); },
    );
    return () => { live = false; };
  }, [name]);
  return loaded && loaded.name === name ? loaded : null;
}

/** A modified or non-primary click opens the link the browser's way (new tab, …). */
const plainClick = (e: MouseEvent) => e.button === 0 && !e.metaKey && !e.ctrlKey && !e.shiftKey && !e.altKey;

const findTarget = (root: HTMLElement | null, id: string) =>
  id ? root?.querySelector<HTMLElement>(`#${CSS.escape(id)}`) ?? null : null;

function OnThisPage({ headings, articleRef }: { headings: DocHeading[]; articleRef: React.RefObject<HTMLElement> }) {
  const navRef = useRef<HTMLElement>(null);

  useEffect(() => {
    const nav = navRef.current;
    const article = articleRef.current;
    if (!nav || !article || !headings.length) return;
    const links = [...nav.querySelectorAll<HTMLAnchorElement>('a[href^="#"]')];
    const mark = (id: string | null) => links.forEach((a) => {
      const on = a.getAttribute('href') === `#${id}`;
      a.classList.toggle('is-current', on);
      if (on) a.setAttribute('aria-current', 'true'); else a.removeAttribute('aria-current');
    });

    if (CSS.supports('scroll-target-group: auto')) {
      // Native scroll-spy: the browser styles the link (:target-current); we only mirror it for assistive tech.
      const sync = () => {
        const current = nav.querySelector<HTMLAnchorElement>('a:target-current');
        links.forEach((a) => { if (a === current) a.setAttribute('aria-current', 'true'); else a.removeAttribute('aria-current'); });
      };
      sync();
      document.addEventListener('scrollend', sync, true);
      return () => document.removeEventListener('scrollend', sync, true);
    }

    const targets = headings.map((h) => findTarget(article, h.id)).filter((x): x is HTMLElement => !!x);
    const observer = new IntersectionObserver((entries) => {
      const hit = entries.filter((e) => e.isIntersecting).sort((a, b) => a.boundingClientRect.top - b.boundingClientRect.top)[0];
      if (hit) mark(hit.target.id);
    }, { rootMargin: '0px 0px -70% 0px', threshold: 0 });
    targets.forEach((t) => observer.observe(t));
    mark(headings[0].id);
    return () => observer.disconnect();
  }, [headings, articleRef]);

  if (headings.length < 2) return null;
  return (
    <nav ref={navRef} className="lp-docs-toc" aria-labelledby="lp-docs-toc-title">
      <p id="lp-docs-toc-title" className="lp-docs-toc-title">On this page</p>
      <ul>
        {headings.map((h) => (
          <li key={h.id} data-level={h.level}><a href={`#${h.id}`}>{h.text}</a></li>
        ))}
      </ul>
    </nav>
  );
}

export default function DocsPage() {
  const [page, setPage] = useState(pageFromUrl);
  // Where to scroll after the page renders: a heading id, '' = the top, null = leave the scroll alone.
  const pendingHash = useRef<string | null>(hashFromUrl() || null);
  const focusTitle = useRef(false);
  const [pagesOpen, setPagesOpen] = useState(false);
  const articleRef = useRef<HTMLElement>(null);
  const sidebarRef = useRef<HTMLDivElement>(null);

  const doc = useDocSource(page);
  const sidebar = useDocSource(SIDEBAR_PAGE);
  const rendered = useMemo(() => (doc?.source != null ? renderMarkdown(doc.source) : null), [doc]);
  const sidebarHtml = useMemo(() => (sidebar?.source != null ? renderMarkdown(sidebar.source).html : ''), [sidebar]);

  // Keep the page in the URL while the Documentation page is open; drop it when leaving.
  useEffect(() => {
    if (new URLSearchParams(window.location.search).get('doc') !== page) {
      window.history.replaceState(window.history.state, '', docUrl(page, hashFromUrl()));
    }
    const onPop = () => {
      pendingHash.current = hashFromUrl();
      setPage(pageFromUrl());
    };
    window.addEventListener('popstate', onPop);
    return () => window.removeEventListener('popstate', onPop);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  useEffect(() => () => {
    if (new URLSearchParams(window.location.search).has('doc')) {
      window.history.replaceState(window.history.state, '', window.location.pathname);
    }
  }, []);

  const goTo = useCallback((name: string, hash = '') => {
    setPagesOpen(false);
    if (name === page) {
      const el = findTarget(articleRef.current, hash);
      if (el) { el.scrollIntoView({ block: 'start' }); el.focus({ preventScroll: true }); }
      window.history.replaceState(window.history.state, '', docUrl(name, hash));
      return;
    }
    pendingHash.current = hash;
    focusTitle.current = !hash;
    window.history.pushState({ doc: name }, '', docUrl(name, hash));
    setPage(name);
  }, [page]);

  // After a page renders: scroll to the requested heading (or the top) and move focus there.
  useLayoutEffect(() => {
    if (!rendered) return;
    const article = articleRef.current;
    const hash = pendingHash.current;
    pendingHash.current = null;
    if (hash === null) return;
    const target = findTarget(article, hash);
    if (target) {
      target.scrollIntoView({ block: 'start' });
      target.focus({ preventScroll: true });
    } else {
      article?.closest('main')?.scrollTo({ top: 0 });
      if (focusTitle.current) article?.querySelector<HTMLElement>('h1')?.focus({ preventScroll: true });
    }
    focusTitle.current = false;
  }, [rendered]);

  // Mark the current page in the page list.
  useLayoutEffect(() => {
    sidebarRef.current?.querySelectorAll<HTMLAnchorElement>('a[data-doc]').forEach((a) => {
      if (a.dataset.doc === page) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current');
    });
  }, [page, sidebarHtml]);

  // Links inside rendered Markdown and the TOC: other pages and in-page anchors stay in the app.
  const onLinkClick = (e: MouseEvent<HTMLElement>) => {
    const a = (e.target as HTMLElement).closest('a');
    if (!a || !plainClick(e)) return;
    if (a.dataset.doc) {
      e.preventDefault();
      goTo(a.dataset.doc, a.dataset.hash ?? '');
      return;
    }
    const href = a.getAttribute('href') ?? '';
    if (href.startsWith('#')) {
      e.preventDefault();
      goTo(page, decodeURIComponent(href.slice(1)));
    }
  };

  const loading = !doc;
  const missing = doc && doc.source == null;
  const title = rendered?.title || page.replace(/-/g, ' ');

  return (
    <div className="lp-docs-wrap">
    <div className="lp-docs">
      <div className="lp-docs-pages" ref={sidebarRef}>
        <button
          type="button"
          className="lp-docs-pages-toggle"
          aria-expanded={pagesOpen}
          aria-controls="lp-docs-pages-list"
          onClick={() => setPagesOpen((v) => !v)}
        >
          <BookOpen size={16} aria-hidden="true" />
          <span>All pages</span>
          <ChevronDown size={16} aria-hidden="true" className="lp-docs-chevron" />
        </button>
        <nav
          id="lp-docs-pages-list"
          className={`lp-docs-pages-list${pagesOpen ? ' is-open' : ''}`}
          aria-label="Documentation pages"
          onClick={onLinkClick}
          // Our own Markdown, rendered with raw HTML escaped (see markdown.ts).
          dangerouslySetInnerHTML={{ __html: sidebarHtml }}
        />
      </div>

      <article
        ref={articleRef}
        className="lp-docs-article"
        aria-busy={loading || undefined}
        aria-label={title}
        onClick={onLinkClick}
      >
        {loading && <p className="lp-docs-status" role="status">Loading…</p>}
        {missing && (
          <div className="lp-docs-status">
            <h1 tabIndex={-1}>Page not found</h1>
            <p>“{page}” isn’t in the documentation bundled with this version of the app.</p>
            <p><a href={docUrl(HOME_PAGE)} data-doc={HOME_PAGE}>Go to the documentation home</a></p>
          </div>
        )}
        {rendered && (
          // Our own Markdown, rendered with raw HTML escaped (see markdown.ts).
          <div className="lp-docs-body" dangerouslySetInnerHTML={{ __html: rendered.html }} />
        )}
      </article>

      {rendered && (
        <aside className="lp-docs-aside" onClick={onLinkClick}>
          <OnThisPage key={page} headings={rendered.headings} articleRef={articleRef} />
        </aside>
      )}
    </div>
    </div>
  );
}
