import Link from 'next/link';
import type { ReactNode } from 'react';
import { BackIcon } from './icons';

const LOOK =
  'ui-focus-ring -my-2.5 inline-flex min-h-11 items-center gap-1 self-start rounded text-sm text-secondary transition-colors hover:text-foreground';

/** What the browser tells of this tab's pages. One that does not follows the link. */
interface Pages {
  currentEntry: { index: number } | null;
  entries: () => { url: string | null }[];
}

/**
 * Whether the tab was at the page of `href` before this one. That page may have filters the link
 * does not name; one that both name has to be the same.
 */
function cameFrom(href: string): boolean {
  const { navigation } = window as { navigation?: Pages };
  const url = navigation?.entries()[(navigation.currentEntry?.index ?? 0) - 1]?.url;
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
    <Link
      href={href}
      onNavigate={(event) => {
        if (!cameFrom(href)) return;
        event.preventDefault();
        window.history.back();
      }}
      className={LOOK}
    >
      {content}
    </Link>
  );
}
