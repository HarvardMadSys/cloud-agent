import Link from 'next/link';
import type { ReactNode } from 'react';

const LOOK =
  'ui-focus-ring -my-2.5 inline-flex min-h-11 items-center gap-1 self-start rounded text-sm text-secondary transition-colors hover:text-foreground';

/**
 * The quiet way back, over a heading: a link to the page above, or, with `onClick`, a button to the
 * view this one was opened from. Its target is taller than its line and overhangs it.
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
      <svg
        aria-hidden="true"
        viewBox="0 0 16 16"
        fill="none"
        stroke="currentColor"
        strokeWidth={1.6}
        className="h-3.5 w-3.5 shrink-0"
      >
        <path d="m10 4-4 4 4 4" strokeLinecap="round" strokeLinejoin="round" />
      </svg>
      {children}
    </>
  );
  return href === undefined ? (
    <button type="button" onClick={onClick} className={LOOK}>
      {content}
    </button>
  ) : (
    <Link href={href} className={LOOK}>
      {content}
    </Link>
  );
}
