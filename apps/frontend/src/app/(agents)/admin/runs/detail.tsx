import Link from 'next/link';
import type { ReactNode } from 'react';

import { EMPTY_VALUE, FINE_PRINT, HEAD_ACTIONS, PAGE_HEAD } from '../console';

// What the session page and the turn page share beyond `console.tsx`: the way
// back above the heading, the head that names the session or turn with its
// state, and a fact row whose value explains itself on hover.

/** A link in a fact's value or a table cell, to the page of what it names. */
export const DETAIL_LINK = 'ui-focus-ring rounded-sm text-accent hover:underline';
/** The same, for an ID. */
export const ID_LINK = `font-mono text-xs ${DETAIL_LINK}`;

/** A line of a section that says there is nothing to show, or what a figure covers. */
export const SECTION_TEXT = 'text-sm leading-6 text-secondary';
/** A caveat about the figures beside it. */
export const CAVEAT = 'text-xs leading-5 text-status-warning';

/** The way back to the list or the session, above the page's heading. */
export function BackLink({ href, children }: { href: string; children: ReactNode }) {
  return (
    <Link
      href={href}
      className="ui-focus-ring -my-2 inline-flex min-h-11 items-center self-start rounded-lg text-sm text-secondary transition-colors hover:text-foreground"
    >
      {children}
    </Link>
  );
}

/**
 * A detail page's head: the session's or turn's name as the page's heading
 * with its state beside it, what identifies it (its ID, a note about its
 * name), what the page is for on one line, and the page's action at the far
 * end. The heading is set in the type of `AdminPageHeader`'s.
 */
export function DetailHead({
  name,
  status,
  description,
  actions,
  children,
}: {
  name: string;
  /** The state, and anything said beside it. */
  status?: ReactNode;
  description: string;
  actions: ReactNode;
  children?: ReactNode;
}) {
  return (
    <div className={PAGE_HEAD}>
      <header className="min-w-0 flex-1 basis-64">
        <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-sm leading-6">
          <h1 className="min-w-0 break-words text-[1.375rem] font-semibold leading-7 tracking-[-0.02em] text-foreground">
            {name}
          </h1>
          {status}
        </div>
        {children}
        <p className={`mt-1 ${FINE_PRINT}`}>{description}</p>
      </header>
      <div className={HEAD_ACTIONS}>{actions}</div>
    </div>
  );
}

/**
 * One measured value as a fact row, its figure at the far end. `detail` is
 * what the figure covers or why it is missing: on hover, and read after the
 * value by a screen reader.
 */
export function Reading({
  label,
  value,
  detail,
}: {
  label: string;
  value: string;
  detail?: string | null;
}) {
  return (
    <div className="flex items-baseline justify-between gap-x-6 border-b border-border/60 py-2.5 text-sm leading-5">
      <dt className="min-w-0 text-secondary">{label}</dt>
      <dd
        className={`shrink-0 text-right tabular-nums ${value === 'Unavailable' ? EMPTY_VALUE : 'text-foreground'}`}
        title={detail ?? undefined}
        aria-label={detail ? `${value}. ${detail}` : undefined}
      >
        {value}
      </dd>
    </div>
  );
}
