'use client';

import { ErrorText } from '@/components/ui/ErrorText';
import { ShowMore } from '@/components/ui/ShowMore';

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
