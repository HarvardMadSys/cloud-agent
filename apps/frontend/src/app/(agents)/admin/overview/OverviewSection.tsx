'use client';

import Link from 'next/link';
import { useId, type ReactNode } from 'react';
import { LoadingLine } from '@/components/ui/LoadingLine';

import { Section } from '@/components/ui/Section';

import { ReadNotice } from '../ReadNotice';
import { DETAIL_LINK, FINE_PRINT } from '../console';

/** One read behind an area: what it holds, and whether it is still coming or failed. */
export interface AreaRead<T> {
  data: T | null;
  error: string | null;
  loading: boolean;
  stale: boolean;
  retry: () => void;
}

/** Whether a read has answered or failed, so that the area behind it has its height. */
export const settled = ({ data, error }: Pick<AreaRead<unknown>, 'data' | 'error'>) =>
  data !== null || error !== null;

/** One row of a list in an area: a name, and what is said of it at the far end. */
export const LIST_ROW =
  'flex items-baseline justify-between gap-6 border-b border-border/60 py-2.5 text-sm leading-5';

/** The heading of a list inside an area. */
export const LIST_HEADING = 'mt-4 text-xs font-medium leading-5 text-secondary';

/**
 * One area of the Overview: its title and, at the far end of the same row,
 * what it counts over and a link to the page
 * where the administrator acts, and its read's state. An area whose own read
 * failed says so and offers Retry; the other areas are unaffected. An area
 * whose rows each link to their own page has no link of its own.
 */
export function OverviewSection<T>({
  id,
  title,
  scope,
  scopeTitle,
  href,
  action,
  read,
  shared = false,
  children,
}: {
  /** An id for the heading, when a link on the page points at the area. */
  id?: string;
  title: string;
  /** What the area counts over, such as "Last 24 hours". */
  scope?: string;
  /** More about the scope, for its tooltip. */
  scopeTitle?: string;
  href?: string;
  /** The link's text; its accessible name adds the area's title. */
  action?: string;
  read: AreaRead<T>;
  /** Other areas show the same read, and the page says once, above them, why it failed. */
  shared?: boolean;
  children: (data: T) => ReactNode;
}) {
  const ownId = useId();
  return (
    <Section
      id={id ?? ownId}
      title={title}
      actions={
        scope || (href && action) ? (
          <>
            {scope && (
              <span className={FINE_PRINT} title={scopeTitle}>
                {scope}
              </span>
            )}
            {href && action && (
              <Link
                href={href}
                prefetch={false}
                aria-label={`${action}: ${title}`}
                className={`text-sm ${DETAIL_LINK}`}
              >
                {action}
              </Link>
            )}
          </>
        ) : undefined
      }
    >
      {!shared && <ReadNotice error={read.error} stale={read.stale} onRetry={read.retry} />}
      {read.data !== null ? (
        children(read.data)
      ) : !read.error ? (
        <LoadingLine className="text-sm leading-6">Loading…</LoadingLine>
      ) : (
        shared && <p className={FINE_PRINT}>Could not be read.</p>
      )}
    </Section>
  );
}
