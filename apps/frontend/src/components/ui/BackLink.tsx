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
 * Whether the tab was at the page of `href` before this one. That page may have filters the link
 * does not name; one that both name has to be the same.
 */
function cameFrom(href: string): boolean {
  const pages = pagesOfTab();
  const url = pages?.entries()[(pages.currentEntry?.index ?? 0) - 1]?.url;
  if (!url) return false;
  const before = new URL(url);
  const page = new URL(href, window.location.href);
  return (
    before.pathname === page.pathname &&
    [...page.searchParams].every(([name, value]) =>
      [null, value].includes(before.searchParams.get(name)),
    )
  );
}

/** How long the browser has to begin going back. */
const LEAVING_MS = 1_000;

/** Goes back to `href` where the tab came from it, once however often the link is pressed. */
function useWayBack(href: string): LinkProps['onNavigate'] {
  const left = useRef<{ from: number | undefined; at: number } | null>(null);
  return (event) => {
    const from = pagesOfTab()?.currentEntry?.index;
    // This page stays on screen until the one before is drawn.
    const going =
      left.current && (left.current.from !== from || Date.now() - left.current.at < LEAVING_MS);
    if (!going && !cameFrom(href)) return;
    event.preventDefault();
    if (going) return;
    left.current = { from, at: Date.now() };
    window.history.back();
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
