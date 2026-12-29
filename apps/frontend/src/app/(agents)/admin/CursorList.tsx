'use client';

import type { ReactNode } from 'react';

import { ErrorText } from '@/components/ui/ErrorText';
import { LoadingLine } from '@/components/ui/LoadingLine';
import { ShowMore } from '@/components/ui/ShowMore';

import { ReadNotice } from './ReadNotice';
import type { CursorPage, CursorPages } from './useCursorPages';

/**
 * The end of a list paged with a cursor: the button that reads its next page, or, when that failed,
 * why, and the same button as Retry. Nothing on the last page.
 */
export function LoadMore({
  list: { hasMore, moreLoading, moreError, loadMore },
  what,
  words = { more: `Show more ${what}`, loading: 'Loading…', retry: 'Retry' },
  className = '',
}: {
  list: Pick<CursorPages<CursorPage>, 'hasMore' | 'moreLoading' | 'moreError' | 'loadMore'>;
  /** What the list has, such as `sessions`. */
  what: string;
  /** For a page in the administrator's language. */
  words?: { more: string; loading: string; retry: string };
  className?: string;
}) {
  if (!hasMore) return null;
  return (
    <div className={`flex flex-wrap items-center gap-x-3 gap-y-2 text-sm ${className}`}>
      {moreError !== null && (
        <ErrorText role="alert" className="min-w-0 break-words">
          {moreError}
        </ErrorText>
      )}
      <ShowMore
        look="button"
        busy={moreLoading}
        onClick={() => void loadMore()}
        className="shrink-0"
      >
        {moreLoading ? words.loading : moreError === null ? words.more : words.retry}
      </ShowMore>
    </div>
  );
}

/**
 * A list paged with `useCursorPages`: why it could not be read, its rows once there are some, and
 * the button for more.
 */
export function CursorList<Page extends CursorPage>({
  list,
  what,
  count,
  outline,
  empty,
  children,
}: {
  list: CursorPages<Page>;
  /** What the list has, such as `sessions`. */
  what: string;
  /** How many rows `children` draw. */
  count: number;
  /** Stands in for the rows until the first read ends, in place of a line that says so. */
  outline?: ReactNode;
  /** Stands in for the rows when there are none. */
  empty: ReactNode;
  children: ReactNode;
}) {
  const { page, loading, error, stale, retry } = list;
  return (
    <>
      <ReadNotice error={error} stale={stale} what={what} onRetry={retry} />
      {loading && (outline ?? <LoadingLine>{`Loading ${what}…`}</LoadingLine>)}
      {page && (count > 0 ? children : empty)}
      {page && <LoadMore list={list} what={what} />}
    </>
  );
}
