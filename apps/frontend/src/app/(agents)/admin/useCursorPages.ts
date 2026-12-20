'use client';

import { useEffect, useRef, useState } from 'react';

import { getErrorMessage } from '@/lib/utils/errors';

import { accessDenied } from './shared';

interface CursorPage {
  next_cursor: string | null;
}

interface CursorPagesOptions<Page extends CursorPage> {
  /**
   * Reads the first page. A new function starts over from the first page, so
   * memoize it on what selects the rows.
   */
  first: (signal: AbortSignal) => Promise<Page>;
  /**
   * Why nothing can be read, such as a broken link. It is the error on screen,
   * and no read starts. It is read when the hook mounts: a caller that changes
   * it must remount the hook, as the session details page does with its key.
   */
  unreadable?: string | null;
  /** Reads the page that `cursor`, the last page's `next_cursor`, continues. */
  next: (cursor: string, last: Page, signal: AbortSignal) => Promise<Page>;
  /** The page already on screen with the rows of the page after it appended. */
  merge: (previous: Page, next: Page) => Page;
  /** Told when a read is refused for lack of admin access. A new function starts over. */
  onDenied: () => void;
  /** Told whenever the first page starts or stops loading. */
  onLoading?: (loading: boolean) => void;
}

/**
 * A list an admin pages through with a cursor: the first page, then "Load
 * more" appending the next one.
 *
 * Starting over clears the rows and abandons any read in flight, so a response
 * for a previous selection never lands. A failed read keeps what is on screen
 * and sets `error`; a refused one calls `onDenied` instead.
 */
export function useCursorPages<Page extends CursorPage>({
  first,
  unreadable = null,
  next,
  merge,
  onDenied,
  onLoading,
}: CursorPagesOptions<Page>) {
  const [page, setPage] = useState<Page | null>(null);
  const [loading, setLoading] = useState(!unreadable);
  const [moreLoading, setMoreLoading] = useState(false);
  const [error, setError] = useState<string | null>(unreadable);
  const [revision, setRevision] = useState(0);
  const moreRequest = useRef<AbortController | null>(null);

  useEffect(() => onLoading?.(loading), [loading, onLoading]);

  useEffect(() => {
    if (unreadable) return;
    const controller = new AbortController();
    moreRequest.current?.abort();
    setMoreLoading(false);
    setPage(null);
    setLoading(true);
    setError(null);
    first(controller.signal)
      .then((firstPage) => {
        if (!controller.signal.aborted) setPage(firstPage);
      })
      .catch((e: unknown) => {
        if (!controller.signal.aborted) {
          if (accessDenied(e)) onDenied();
          else setError(getErrorMessage(e));
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => {
      controller.abort();
      moreRequest.current?.abort();
    };
  }, [first, unreadable, revision, onDenied]);

  async function loadMore() {
    if (!page?.next_cursor || moreLoading) return;
    moreRequest.current?.abort();
    const controller = new AbortController();
    moreRequest.current = controller;
    setMoreLoading(true);
    setError(null);
    try {
      const nextPage = await next(page.next_cursor, page, controller.signal);
      if (!controller.signal.aborted)
        setPage((previous) => (previous ? merge(previous, nextPage) : nextPage));
    } catch (e) {
      if (!controller.signal.aborted) {
        if (accessDenied(e)) onDenied();
        else setError(getErrorMessage(e));
      }
    } finally {
      if (!controller.signal.aborted) setMoreLoading(false);
    }
  }

  /** Reads the first page again, as Retry and Refresh do. */
  function reload() {
    setRevision((value) => value + 1);
  }

  return { page, loading, moreLoading, error, loadMore, reload };
}
