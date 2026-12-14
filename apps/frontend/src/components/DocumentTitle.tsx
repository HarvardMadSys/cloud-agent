'use client';

// What a page is called in the browser's tab, history and bookmarks, and what a
// screen reader announces when it opens (WCAG 2.4.2): the page's own name, then
// the site's, as in `Memory · Cloud Agent`.
//
// The root layout's metadata gives every document the site's name alone
// (`app/layout.tsx`), and a page that names nothing, such as the signed-out
// home page, keeps it. Pages name themselves here, in the browser, rather than
// in Next's metadata: metadata is rendered on the server, in English, and the
// reader's language is only known in the browser (`LocaleProvider`). A name
// given as a dictionary key is said again when the language changes.
//
// The name is kept, not only set. Next renders the metadata's own `<title>`
// afresh for every navigation (keyed by the request), and streamed metadata can
// arrive after the page has named itself; the observer below puts the page's
// name back. Next's route announcer reads `document.title` once a navigation
// has rendered, so the page's name is also what a screen reader hears.

import { useEffect, useState } from 'react';

import { useT } from '@/components/providers/LocaleProvider';
import { useSiteConfig } from '@/components/providers/SiteConfigProvider';
import { say, type Message } from '@/lib/i18n/translate';

/** Between a page's name and the site's. */
const SEPARATOR = ' · ';

/**
 * A page's name: a dictionary key, said in the reader's language, or text
 * shown as it is, such as a chat's own title. None leaves the site's name alone.
 */
export type PageTitle = Message | string | null | undefined;

interface Claim {
  title: string;
  site: string;
  order: number;
}

// The names of the mounted components that name the page. The one rendered last
// shows: React renders a page before what it contains, so a frame inside a page
// that names itself too wins, and so does a component that mounts after the
// others. When it goes, the one before it shows again.
const claims = new Set<Claim>();
let rendered = 0;
let keeper: MutationObserver | null = null;

// Another script that insists on a title of its own would trade it with this
// one forever, and the page would stop responding. After a few restores in one
// task, the keeper lets it be until the next.
const RESTORES_PER_TASK = 5;
let restores = 0;

/** As `document.title` reads it back: ASCII whitespace stripped and collapsed. */
function asRead(text = ''): string {
  return text.replace(/[\t\n\f\r ]+/g, ' ').trim();
}

function shown(): Claim | undefined {
  let top: Claim | undefined;
  for (const claim of claims) if (!top || claim.order > top.order) top = claim;
  return top;
}

function apply(title: string) {
  if (document.title !== title) document.title = title;
}

function restore() {
  const title = shown()?.title;
  if (title === undefined || document.title === title) return;
  if (restores === 0) setTimeout(() => (restores = 0));
  if (++restores <= RESTORES_PER_TASK) document.title = title;
}

/** Name the page in the browser's tab while the calling component is mounted. */
export function useDocumentTitle(title: PageTitle): void {
  const t = useT();
  const { branding } = useSiteConfig();
  const [order] = useState(() => ++rendered);
  const page = asRead(typeof title === 'string' ? title : title ? say(t, title) : '');
  const site = asRead(branding.appName);
  const full = [page, site].filter(Boolean).join(SEPARATOR);

  useEffect(() => {
    const claim = { title: full, site, order };
    claims.add(claim);
    apply(shown()?.title ?? full);
    if (!keeper && document.head) {
      keeper = new MutationObserver(restore);
      keeper.observe(document.head, { childList: true, subtree: true, characterData: true });
    }
    return () => {
      claims.delete(claim);
      const next = shown();
      if (next) return apply(next.title);
      keeper?.disconnect();
      keeper = null;
      // The page is gone: until the next one names itself, the tab names the site.
      apply(claim.site);
    };
  }, [full, site, order]);
}

/** `useDocumentTitle` for a page that is a server component, which cannot call a hook. */
export function DocumentTitle({ title }: { title: PageTitle }) {
  useDocumentTitle(title);
  return null;
}
