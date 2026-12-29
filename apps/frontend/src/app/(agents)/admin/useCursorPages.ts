'use client';

import { useEffect, useRef, useState } from 'react';

import { openedRow } from '@/components/features/admin/list/openedRow';
import { getErrorMessage } from '@/lib/utils/errors';

import { adminChangesSeen, useAgainAfterChange, type AdminView } from './adminKept';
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
 * How many pages after the first are to be read again before the list shows: as many as it was left
 * with, once a change has made those kept outdated, on the way back to a row of it. Another visit
 * shows the first page as soon as it is there.
 */
const awaited = <Page>({ left }: AdminView<Page>) =>
  left && !left.last() && left.later() > 0 && openedRow() ? left.later() : 0;

/**
 * What a list opens with: every page that was on screen when it was left, or the first alone.
 * Nothing yet where the row to return to may be on a page that is `awaited`.
 */
const opening = <Page>(first: AdminView<Page>) =>
  awaited(first) ? null : (first.left?.last()?.page ?? first.last());

/**
 * Keeps the pages on screen when the list is left, so that Back finds the row that was opened from
 * a later one. Once a change has made them outdated only their number is kept, and after a refusal
 * nothing.
 */
function useLeftPages<Page>(shown: { first: AdminView<Page>; page: Page | null }) {
  /** How many later pages are on screen. */
  const later = useRef(0);
  /** `adminChangesSeen` when what is on screen was asked for. */
  const asked = useRef(adminChangesSeen());
  const latest = useRef(shown);
  useEffect(() => {
    latest.current = shown;
  });
  useEffect(
    () => () => {
      const { first, page } = latest.current;
      first.left?.keepLater(later.current);
      if (page && later.current > 0 && asked.current === adminChangesSeen())
        first.left?.keep({ page, later: later.current });
      else first.left?.forget();
    },
    [],
  );
  return { later, asked, latest };
}

/**
 * A list paged with a cursor. It starts from the pages kept from before and reads them again.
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
  const [page, setPage] = useState(() => (unreadable ? null : opening(first)));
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
  const { later: laterPages, asked, latest } = useLeftPages({ first, page });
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
    setPage(opening(first));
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
    if (!same) laterPages.current = first.left?.last()?.later ?? awaited(first);
    const again = same && sent.current?.nonce !== nonce;
    // On a return, after a change made elsewhere, or a failure, the rows on screen are read again,
    // whichever page has them.
    const later = again ? 0 : laterPages.current;
    const changesSeen = adminChangesSeen();
    sent.current = { first, nonce };
    moreRequest.current?.abort();
    const controller = new AbortController();
    async function withLater(firstPage: Page) {
      let all = firstPage;
      let read = 0;
      try {
        for (; read < later && !left && all.next_cursor != null; read += 1) {
          const more = await following.current.next(all.next_cursor, all, controller.signal);
          all = following.current.merge(all, more);
        }
      } catch (e) {
        // With no row on screen yet, those read so far are shown, and the rest can be asked for.
        if (latest.current.page || accessDenied(e)) throw e;
        return { pages: all, count: read, missing: getErrorMessage(e) };
      }
      return { pages: all, count: later, missing: null };
    }
    setMoreLoading(false);
    setReading(true);
    onReading?.(true);
    setError(null);
    setMoreError(null);
    const read = (again ? first.reread() : first.read())
      .then(withLater)
      .then(
        ({ pages, count, missing }) => {
          if (left) return null;
          laterPages.current = count;
          asked.current = changesSeen;
          setPage(pages);
          setMoreError(missing);
          return pages;
        },
        (e: unknown) => {
          if (left) return null;
          if (accessDenied(e)) {
            laterPages.current = 0;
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
  }, [first, unreadable, nonce, changes, onDenied, onReading, laterPages, asked, latest]);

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
