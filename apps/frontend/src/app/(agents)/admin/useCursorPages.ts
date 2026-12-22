'use client';

import { useEffect, useRef, useState } from 'react';

import { getErrorMessage } from '@/lib/utils/errors';

import { accessDenied } from './shared';

interface CursorPage {
  next_cursor: string | number | null;
}

interface CursorPagesOptions<Page extends CursorPage> {
  /** Memoize it on what selects the rows: a new function starts over from the first page. */
  first: (signal: AbortSignal) => Promise<Page>;
  /**
   * Why nothing can be read, such as a broken link: it is shown as the error, and no read starts.
   * Read at mount only, so a caller that changes it must remount the hook.
   */
  unreadable?: string | null;
  next: (
    cursor: NonNullable<Page['next_cursor']>,
    last: Page,
    signal: AbortSignal,
  ) => Promise<Page>;
  merge: (previous: Page, next: Page) => Page;
  /** Called when a read is refused for lack of admin access. Memoize it, as `first`. */
  onDenied: () => void;
  /**
   * Told with the change itself, so a parent that keeps it renders once with the rows, not again
   * after them. Memoize it, as `first`.
   */
  onLoading?: (loading: boolean) => void;
}

/**
 * A list paged with a cursor. Starting over clears the rows and abandons any read in flight; a
 * failed read keeps what is on screen and sets `error`.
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

  useEffect(() => {
    if (unreadable) onLoading?.(false);
  }, [unreadable, onLoading]);

  useEffect(() => {
    if (unreadable) return;
    const controller = new AbortController();
    moreRequest.current?.abort();
    setMoreLoading(false);
    setPage(null);
    setLoading(true);
    onLoading?.(true);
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
        if (controller.signal.aborted) return;
        setLoading(false);
        onLoading?.(false);
      });
    return () => {
      controller.abort();
      moreRequest.current?.abort();
    };
  }, [first, unreadable, revision, onDenied, onLoading]);

  async function loadMore() {
    if (page?.next_cursor == null || moreLoading) return;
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

  function reload() {
    setRevision((value) => value + 1);
  }

  return { page, loading, moreLoading, error, loadMore, reload };
}
