'use client';

import { useEffect, useRef, useState } from 'react';

import { getErrorMessage } from '@/lib/utils/errors';

import type { AdminView } from './adminKept';
import { accessDenied } from './shared';

interface CursorPage {
  next_cursor: string | number | null;
}

interface CursorPagesOptions<Page extends CursorPage> {
  /** The first page. Another view starts over, from the answer kept for it, if there is one. */
  first: AdminView<Page>;
  /** What a Refresh outside the list changes. */
  refreshKey?: number;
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
  /** Called when a read is refused for lack of admin access. Memoize it. */
  onDenied: () => void;
  /**
   * Whether the first page is being read, told with the change itself, so a parent that keeps it
   * renders once with the rows, not again after them. Memoize it.
   */
  onReading?: (reading: boolean) => void;
}

/**
 * A list paged with a cursor. It starts from the first page kept from before and reads that again.
 * Rows stay on screen until the new first page replaces them, and when a read fails, which sets
 * `error`. A later page asked for meanwhile is read after the new first page, so its rows stay.
 */
export function useCursorPages<Page extends CursorPage>({
  first,
  refreshKey = 0,
  unreadable = null,
  next,
  merge,
  onDenied,
  onReading,
}: CursorPagesOptions<Page>) {
  const [view, setView] = useState(first);
  const [page, setPage] = useState(() => (unreadable ? null : first.last()));
  const [reading, setReading] = useState(!unreadable);
  const [moreLoading, setMoreLoading] = useState(false);
  const [error, setError] = useState<string | null>(unreadable);
  /** Whether `error` is of the first page, so that rows on screen are from before it. */
  const [outdated, setOutdated] = useState(false);
  const [revision, setRevision] = useState(0);
  const moreRequest = useRef<AbortController | null>(null);
  const nonce = revision + refreshKey;
  const sent = useRef<{ first: AdminView<Page>; nonce: number } | null>(null);
  /** The read of the first page under way. */
  const firstRead = useRef<Promise<Page | null> | null>(null);
  // From the render that brings another view, no row of the one before is shown.
  if (view !== first && !unreadable) {
    setView(first);
    setPage(first.last());
    setReading(true);
    setMoreLoading(false);
    setError(null);
    setOutdated(false);
  }

  useEffect(() => {
    if (unreadable) onReading?.(false);
  }, [unreadable, onReading]);

  useEffect(() => {
    if (unreadable) return undefined;
    let left = false;
    const again = sent.current?.first === first && sent.current.nonce !== nonce;
    sent.current = { first, nonce };
    moreRequest.current?.abort();
    setMoreLoading(false);
    setReading(true);
    onReading?.(true);
    setError(null);
    setOutdated(false);
    const read = (again ? first.reread() : first.read())
      .then(
        (firstPage) => {
          if (left) return null;
          setPage(firstPage);
          return firstPage;
        },
        (e: unknown) => {
          if (left) return null;
          if (accessDenied(e)) {
            setPage(null);
            onDenied();
          } else {
            setError(getErrorMessage(e));
            setOutdated(true);
          }
          return null;
        },
      )
      .finally(() => {
        if (left) return;
        firstRead.current = null;
        setReading(false);
        onReading?.(false);
      });
    firstRead.current = read;
    return () => {
      left = true;
      moreRequest.current?.abort();
    };
  }, [first, unreadable, nonce, onDenied, onReading]);

  async function loadMore() {
    if (page?.next_cursor == null || moreLoading) return;
    moreRequest.current?.abort();
    const controller = new AbortController();
    moreRequest.current = controller;
    setMoreLoading(true);
    if (!outdated) setError(null);
    try {
      const last = firstRead.current ? ((await firstRead.current) ?? page) : page;
      if (controller.signal.aborted || last.next_cursor == null) return;
      const nextPage = await next(last.next_cursor, last, controller.signal);
      if (!controller.signal.aborted)
        setPage((previous) => (previous ? merge(previous, nextPage) : nextPage));
    } catch (e) {
      if (!controller.signal.aborted) {
        if (accessDenied(e)) onDenied();
        else {
          setError(getErrorMessage(e));
          setOutdated(false);
        }
      }
    } finally {
      if (!controller.signal.aborted) setMoreLoading(false);
    }
  }

  function reload() {
    setRevision((value) => value + 1);
  }

  return {
    page,
    /** Whether there is nothing to show yet. */
    loading: reading && page === null,
    /** Whether the first page is being read, also behind the rows on screen. */
    reading,
    moreLoading,
    error,
    /** Whether the rows on screen are from before a read that failed. */
    stale: outdated && page !== null,
    loadMore,
    reload,
  };
}
