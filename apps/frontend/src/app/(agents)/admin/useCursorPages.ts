'use client';

import { useEffect, useRef, useState } from 'react';

import { getErrorMessage } from '@/lib/utils/errors';

import { useAgainAfterChange, type AdminView } from './adminKept';
import { accessDenied } from './shared';

export interface CursorPage {
  next_cursor: string | number | null;
}

interface CursorPagesOptions<Page extends CursorPage> {
  /** The first page. Another view starts over, from the answer kept for it, if there is one. */
  first: AdminView<Page>;
  /** What a Refresh outside the list changes. */
  refreshKey?: number;
  /**
   * Why nothing can be read, such as a broken link: it is the error, and no read starts.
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
 * `error`, or `moreError` for a later page: each is retried its own way. A later page asked for
 * meanwhile is read after the new first page, so its rows stay.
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
  const [moreError, setMoreError] = useState<string | null>(null);
  const [revision, setRevision] = useState(0);
  const moreRequest = useRef<AbortController | null>(null);
  const nonce = revision + refreshKey;
  const sent = useRef<{ first: AdminView<Page>; nonce: number } | null>(null);
  /** The read of the first page under way. */
  const firstRead = useRef<Promise<Page | null> | null>(null);
  /** The read of a later page under way. */
  const moreRead = useRef<Promise<void> | null>(null);
  /** How many later pages are on screen. */
  const laterPages = useRef(0);
  const following = useRef({ next, merge });
  useEffect(() => {
    following.current = { next, merge };
  });
  const [changes, setChanges] = useState(0);
  /** Reads every page on screen again, once a later page on its way is among them. */
  const readAgain = () =>
    void Promise.resolve(moreRead.current).then(() => setChanges((value) => value + 1));
  useAgainAfterChange(readAgain, !unreadable);
  // From the render that brings another view, no row of the one before is shown.
  if (view !== first && !unreadable) {
    setView(first);
    setPage(first.last());
    setReading(true);
    setMoreLoading(false);
    setError(null);
    setMoreError(null);
  }

  useEffect(() => {
    if (unreadable) onReading?.(false);
  }, [unreadable, onReading]);

  useEffect(() => {
    if (unreadable) return undefined;
    let left = false;
    const same = sent.current?.first === first;
    if (!same) laterPages.current = 0;
    const again = same && sent.current?.nonce !== nonce;
    // After a change made elsewhere, or a failure, the rows on screen are read again, whichever
    // page has them.
    const later = same && !again ? laterPages.current : 0;
    sent.current = { first, nonce };
    moreRequest.current?.abort();
    const controller = new AbortController();
    async function withLater(firstPage: Page): Promise<Page> {
      let all = firstPage;
      for (let read = 0; read < later && !left && all.next_cursor != null; read += 1) {
        const more = await following.current.next(all.next_cursor, all, controller.signal);
        all = following.current.merge(all, more);
      }
      return all;
    }
    setMoreLoading(false);
    setReading(true);
    onReading?.(true);
    setError(null);
    setMoreError(null);
    const read = (again ? first.reread() : first.read())
      .then(withLater)
      .then(
        (pages) => {
          if (left) return null;
          laterPages.current = later;
          setPage(pages);
          return pages;
        },
        (e: unknown) => {
          if (left) return null;
          if (accessDenied(e)) {
            setPage(null);
            onDenied();
          } else setError(getErrorMessage(e));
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
      controller.abort();
      moreRequest.current?.abort();
    };
  }, [first, unreadable, nonce, changes, onDenied, onReading]);

  function loadMore() {
    const read = readMore();
    moreRead.current = read;
    return read;
  }

  async function readMore() {
    if (page?.next_cursor == null || moreLoading) return;
    moreRequest.current?.abort();
    const controller = new AbortController();
    moreRequest.current = controller;
    setMoreLoading(true);
    setMoreError(null);
    try {
      const last = firstRead.current ? ((await firstRead.current) ?? page) : page;
      if (controller.signal.aborted || last.next_cursor == null) return;
      const nextPage = await next(last.next_cursor, last, controller.signal);
      if (controller.signal.aborted) return;
      laterPages.current += 1;
      setPage((previous) => (previous ? merge(previous, nextPage) : nextPage));
    } catch (e) {
      if (!controller.signal.aborted) {
        if (accessDenied(e)) onDenied();
        else setMoreError(getErrorMessage(e));
      }
    } finally {
      if (!controller.signal.aborted) setMoreLoading(false);
    }
  }

  return {
    page,
    /** Whether there is nothing to show yet. */
    loading: reading && page === null,
    /** Whether the first page is being read, also behind the rows on screen. */
    reading,
    error,
    /** Whether the rows on screen are from before a read that failed. */
    stale: error !== null && page !== null,
    /** Reads every page on screen again. Without it there is nothing a retry could change. */
    retry: unreadable ? undefined : readAgain,
    /** Starts over from the newest rows. */
    reload: () => setRevision((value) => value + 1),
    hasMore: page?.next_cursor != null,
    moreLoading,
    /** Why the page after those on screen could not be read. */
    moreError,
    loadMore,
  };
}

export type CursorPages<Page extends CursorPage> = ReturnType<typeof useCursorPages<Page>>;
