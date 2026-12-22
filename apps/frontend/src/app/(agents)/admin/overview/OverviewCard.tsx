'use client';

import Link from 'next/link';
import { useId, type ReactNode } from 'react';

import { CARD } from '../shared';

/** One read behind a card: what it holds, and whether it is still coming or failed. */
export interface CardRead<T> {
  data: T | null;
  error: string | null;
  loading: boolean;
}

/**
 * A card on the Overview: its title, what it counts, a link to the page where
 * the administrator acts, and its own read's state. A card whose read failed
 * says so and offers Retry; the other cards are unaffected. A card whose rows
 * each link to their own page has no link of its own.
 */
export function OverviewCard<T>({
  title,
  scope,
  scopeTitle,
  href,
  action,
  read,
  onRetry,
  className = '',
  children,
}: {
  title: string;
  /** What the card counts over, such as "Last 24 hours". */
  scope?: string;
  /** More about the scope, for its tooltip. */
  scopeTitle?: string;
  href?: string;
  /** The link's text; its accessible name adds the card's title. */
  action?: string;
  read: CardRead<T>;
  onRetry: () => void;
  className?: string;
  children: (data: T) => ReactNode;
}) {
  const id = useId();
  return (
    <section aria-labelledby={id} className={`${CARD} flex min-w-0 flex-col p-4 ${className}`}>
      <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
        <div className="min-w-0">
          <h2 id={id} className="text-sm font-semibold text-foreground">
            {title}
          </h2>
          {scope && (
            <p className="text-xs text-secondary" title={scopeTitle}>
              {scope}
            </p>
          )}
        </div>
        {href && action && (
          <Link
            href={href}
            prefetch={false}
            aria-label={`${action}: ${title}`}
            className="ui-focus-ring shrink-0 rounded text-[13px] font-medium text-accent hover:underline"
          >
            {action}
          </Link>
        )}
      </div>
      <CardState read={read} onRetry={onRetry}>
        {children}
      </CardState>
    </section>
  );
}

function CardState<T>({
  read,
  onRetry,
  children,
}: {
  read: CardRead<T>;
  onRetry: () => void;
  children: (data: T) => ReactNode;
}) {
  if (read.data !== null) {
    return (
      <>
        {read.error && (
          <p role="status" className="mt-3 text-xs text-amber-700 dark:text-amber-300">
            Could not refresh: {read.error}{' '}
            <button type="button" onClick={onRetry} className="font-medium underline">
              Retry
            </button>
          </p>
        )}
        {children(read.data)}
      </>
    );
  }
  if (read.error) {
    return (
      <div
        role="alert"
        className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-[13px] text-red-700 dark:border-red-500/25 dark:bg-red-500/10 dark:text-red-400"
      >
        <span className="min-w-0 [overflow-wrap:anywhere]">Could not load: {read.error}</span>
        <button type="button" onClick={onRetry} className="shrink-0 font-medium underline">
          Retry
        </button>
      </div>
    );
  }
  return (
    <p role="status" className="mt-3 text-[13px] text-muted">
      Loading…
    </p>
  );
}

/** A card's headline number. */
export function Headline({ children }: { children: ReactNode }) {
  return (
    <p className="mt-3 text-3xl font-semibold tabular-nums tracking-[-0.02em] text-foreground">
      {children}
    </p>
  );
}

/** A card's line when there is nothing to count. */
export function Empty({ children }: { children: ReactNode }) {
  return <p className="mt-3 text-[13px] text-secondary">{children}</p>;
}
