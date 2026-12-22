'use client';

import Link from 'next/link';
import { useId, type ReactNode } from 'react';
import { RetryNotice } from '@/components/ui/RetryNotice';

import { Section } from '@/components/ui/Section';

import { DETAIL_LINK, FINE_PRINT, Notice } from '../console';

/** One read behind an area: what it holds, and whether it is still coming or failed. */
export interface AreaRead<T> {
  data: T | null;
  error: string | null;
  loading: boolean;
}

/** Whether a read has answered or failed, so that the area behind it has its height. */
export const settled = ({ data, error }: AreaRead<unknown>) => data !== null || error !== null;

const RETRY = 'ui-focus-ring ml-2 rounded-sm font-medium underline';

/** A line in an area when there is nothing to count. */
export const EMPTY_LINE = 'text-sm leading-6 text-secondary';

/** One row of a list in an area: a name, and what is said of it at the far end. */
export const LIST_ROW =
  'flex items-baseline justify-between gap-6 border-b border-border/60 py-2.5 text-sm leading-5';

/** The heading of a list inside an area. */
export const LIST_HEADING = 'mt-4 text-xs font-medium leading-5 text-secondary';

/**
 * One area of the Overview: its title and, at the far end of the same row,
 * what it counts over and a link to the page
 * where the administrator acts, and its own read's state. An area whose read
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
  onRetry,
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
  onRetry: () => void;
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
      <AreaState read={read} onRetry={onRetry}>
        {children}
      </AreaState>
    </Section>
  );
}

function AreaState<T>({
  read,
  onRetry,
  children,
}: {
  read: AreaRead<T>;
  onRetry: () => void;
  children: (data: T) => ReactNode;
}) {
  if (read.data !== null) {
    return (
      <>
        {read.error && (
          <Notice warning>
            Could not refresh: {read.error}
            <button type="button" onClick={onRetry} className={RETRY}>
              Retry
            </button>
          </Notice>
        )}
        {children(read.data)}
      </>
    );
  }
  if (read.error) {
    return (
      <RetryNotice
        className="text-sm"
        message={`Could not load: ${read.error}`}
        label="Retry"
        onRetry={onRetry}
      />
    );
  }
  return <Notice>Loading…</Notice>;
}
