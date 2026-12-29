import Link, { type LinkProps } from 'next/link';
import { useRef, type ReactNode } from 'react';
import { BackIcon } from './icons';

const LOOK =
  'ui-focus-ring -my-2.5 inline-flex min-h-11 items-center gap-1 self-start rounded text-sm text-secondary transition-colors hover:text-foreground';

/** What the browser tells of this tab's pages. One that does not follows the link. */
interface Pages {
  currentEntry: { index: number } | null;
  entries: () => { url: string | null }[];
}

const pagesOfTab = () => (window as { navigation?: Pages }).navigation;

/**
 * The path of the whole page at `path`: one that lies under the page the link leads to can have
 * parts with paths of their own, as a server has its tabs.
 */
function wholePage(path: string, above: string): string {
  if (!path.startsWith(`${above}/`)) return path;
  const end = path.indexOf('/', above.length + 1);
  return end < 0 ? path : path.slice(0, end);
}

/**
 * Whether a list has the filter that the link names. The link names days by their dates, in the
 * server's writing, and may name a part of them; the list may have only how many days they are.
 */
function hasFilter(list: URL, name: string, value: string): boolean {
  const own = list.searchParams.get(name);
  if (name === 'since') return own === null || Date.parse(own) <= Date.parse(value);
  if (name === 'until') return own === null || Date.parse(own) >= Date.parse(value);
  return own === value;
}

/**
 * How many entries back the tab was at the page of `href`, where that was the page before this one,
 * and otherwise 0. This page can have several entries: a tab, or on a phone what was open over it.
 * The page before may have filters that the link does not name.
 */
function stepsBackTo(href: string): number {
  const pages = pagesOfTab();
  const at = pages?.currentEntry?.index ?? 0;
  const entries = pages?.entries() ?? [];
  const target = new URL(href, window.location.href);
  const here = wholePage(window.location.pathname, target.pathname);
  for (let index = at - 1; index >= 0; index -= 1) {
    const url = entries[index]?.url;
    if (!url) return 0;
    const before = new URL(url);
    if (wholePage(before.pathname, target.pathname) === here) continue;
    const isTarget =
      before.pathname === target.pathname &&
      [...target.searchParams].every(([name, value]) => hasFilter(before, name, value));
    return isTarget ? at - index : 0;
  }
  return 0;
}

/** How long the browser has to begin going back. */
const LEAVING_MS = 1_000;

/** Goes back to `href` where the tab came from it, once however often the link is pressed. */
function useWayBack(href: string): LinkProps['onNavigate'] {
  const left = useRef<{ to: number; at: number } | null>(null);
  return (event) => {
    const from = pagesOfTab()?.currentEntry?.index ?? 0;
    // This page stays on screen until the one before is drawn.
    const going =
      left.current && (left.current.to === from || Date.now() - left.current.at < LEAVING_MS);
    const steps = going ? 0 : stepsBackTo(href);
    if (!going && !steps) return;
    event.preventDefault();
    if (going) return;
    left.current = { to: from - steps, at: Date.now() };
    window.history.go(-steps);
  };
}

/**
 * The quiet way back, over a heading: a link to the page above, or, with `onClick`, a button to the
 * view this one was opened from. Its target is taller than its line and overhangs it. Where the tab
 * came from the page above, the link is the browser's Back, so that a list is as it was left.
 */
export function BackLink({
  href,
  onClick,
  children,
}: { children: ReactNode } & (
  | { href: string; onClick?: undefined }
  | { href?: undefined; onClick: () => void }
)) {
  const goBack = useWayBack(href ?? '');
  const content = (
    <>
      <BackIcon size={14} />
      {children}
    </>
  );
  return href === undefined ? (
    <button type="button" onClick={onClick} className={LOOK}>
      {content}
    </button>
  ) : (
    <Link href={href} onNavigate={goBack} className={LOOK}>
      {content}
    </Link>
  );
}
