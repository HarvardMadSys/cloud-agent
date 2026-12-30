'use client';

import { useEffect, useRef, useState } from 'react';

import { openedRow } from '@/components/features/admin/list/openedRow';
import { getErrorMessage } from '@/lib/utils/errors';

import { adminChangesSeen, useAgainAfterChange, type AdminView, type LeftPages } from './adminKept';
import { accessDenied } from './shared';

export interface CursorPage {
  next_cursor: string | number | null;
}

interface CursorPagesOptions<Page extends CursorPage> {
  /**
   * The `name` of the `ListTable` with the rows. On the way back to a row of it that a change has
   * outdated, as many pages are read as it was left with. Without it, the first alone.
   */
  name?: string;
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
  onDenied: (cause: unknown) => void;
  /**
   * Whether the first page is being read, told with the change itself, so a parent that keeps it
   * renders once with the rows, not again after them. Memoize it.
   */
  onReading?: (reading: boolean) => void;
}

/** The most pages after the first that are read for a row to return to: ten are 500 rows. */
const MOST_AGAIN = 10;
/** How long the rows wait for all of those pages, so that the list is drawn once. */
const HOLD_MS = 1_000;

/**
 * How many pages after the first to read before the list shows: as many as it was left with, on the
 * way back to a row of it, unless they are kept. Another visit shows the first page as it comes.
 */
function pagesToHold<Page>(name: string | undefined, { left }: AdminView<Page>): number {
  const later = Math.min((name && openedRow(name)?.later) || 0, MOST_AGAIN);
  return (left?.last()?.later ?? 0) < later ? later : 0;
}

/** What a list opens with: every page that was on screen when it was left, or the first alone. */
function opening<Page>(first: AdminView<Page>): LeftPages<Page> | null {
  const page = first.last();
  return first.left?.last() ?? (page && { page, later: 0 });
}

/**
 * Keeps the pages on screen when the list is left, so that Back finds the row that was opened from
 * a later one. Not once a change has made them outdated, nor after a refusal.
 */
function useLeftPages<Page>(on: { first: AdminView<Page>; shown: LeftPages<Page> | null }) {
  /** `adminChangesSeen` when what is on screen was asked for. */
  const asked = useRef(adminChangesSeen());
  const latest = useRef(on);
  useEffect(() => {
    latest.current = on;
  });
  useEffect(
    () => () => {
      const { first, shown } = latest.current;
      if (shown?.later && asked.current === adminChangesSeen()) first.left?.keep(shown);
      else first.left?.forget();
    },
    [],
  );
  return { asked, latest };
}

/**
 * A list paged with a cursor. It starts from the pages kept from before and reads them again.
 * Rows stay on screen until the new first page replaces them, and when a read fails, which sets
 * `error`, or `moreError` for a later page: each is retried its own way. A later page asked for
 * meanwhile is read after the new first page, so its rows stay. Pages read for a row to return to
 * are shown together, or, after `HOLD_MS`, each as it comes.
 */
export function useCursorPages<Page extends CursorPage>({
  name,
  first,
  refreshKey = 0,
  unreadable = null,
  next,
  merge,
  onDenied,
  onReading,
}: CursorPagesOptions<Page>) {
  const [view, setView] = useState(first);
  const [awaited] = useState(() => (unreadable ? 0 : pagesToHold(name, first)));
  /** The pages to read before any row shows: only for the view that the page opens with. */
  const hold = useRef(awaited);
  const [shown, setShown] = useState(() => (unreadable || awaited ? null : opening(first)));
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
  const { asked, latest } = useLeftPages({ first, shown });
  const following = useRef({ next, merge });
  useEffect(() => {
    following.current = { next, merge };
  });
  const [changes, setChanges] = useState(0);
  /** Reads every page on screen again, once a later page on its way is among them. */
  const readAgain = () =>
    void Promise.resolve(moreRead.current).then(() => setChanges((value) => value + 1));
  useAgainAfterChange(readAgain, !unreadable);
  // From the render that brings another view, no row of the one before is shown, nor what became
  // of its read.
  const isNew = view !== first && !unreadable;
  const page = isNew ? null : (shown?.page ?? null);
  if (isNew) {
    setView(first);
    setShown(opening(first));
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
    if (sent.current && !same) hold.current = 0;
    const again = same && sent.current?.nonce !== nonce;
    const before = latest.current.shown;
    // On a return, after a change made elsewhere, or a failure, the rows on screen are read again,
    // whichever page has them.
    const later = again ? 0 : hold.current || (before?.later ?? 0);
    const changesSeen = adminChangesSeen();
    sent.current = { first, nonce };
    moreRequest.current?.abort();
    const controller = new AbortController();
    let soFar: LeftPages<Page> | null = null;
    let held = !before && hold.current > 0;
    const showSoFar = () => {
      held = false;
      if (!soFar) return;
      setShown(soFar);
      setMoreLoading(true);
    };
    const holding = held ? setTimeout(showSoFar, HOLD_MS) : undefined;
    async function withLater(firstPage: Page) {
      let all = firstPage;
      let count = 0;
      try {
        while (count < later && !left && all.next_cursor != null) {
          soFar = { page: all, later: count };
          if (!held && !before) showSoFar();
          const more = await following.current.next(all.next_cursor, all, controller.signal);
          all = following.current.merge(all, more);
          count += 1;
        }
      } catch (e) {
        // Rows from before stay. Without them those read so far are shown, and the rest can be
        // asked for.
        if (before || accessDenied(e)) throw e;
        return { pages: { page: all, later: count }, missing: getErrorMessage(e) };
      }
      return { pages: { page: all, later: count }, missing: null };
    }
    setMoreLoading(false);
    setReading(true);
    onReading?.(true);
    setError(null);
    setMoreError(null);
    const read = (again ? first.reread() : first.read())
      .then(withLater)
      .then(
        ({ pages, missing }) => {
          if (left) return null;
          hold.current = 0;
          asked.current = changesSeen;
          setShown(pages);
          setMoreError(missing);
          return pages.page;
        },
        (e: unknown) => {
          if (left) return null;
          if (accessDenied(e)) {
            setShown(null);
            onDenied(e);
          } else setError(getErrorMessage(e));
          return null;
        },
      )
      .finally(() => {
        if (left) return;
        clearTimeout(holding);
        firstRead.current = null;
        setReading(false);
        if (!before) setMoreLoading(false);
        onReading?.(false);
      });
    firstRead.current = read;
    return () => {
      left = true;
      clearTimeout(holding);
      controller.abort();
      moreRequest.current?.abort();
    };
  }, [first, unreadable, nonce, changes, onDenied, onReading, asked, latest]);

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
      setShown((previous) => ({
        page: previous ? merge(previous.page, nextPage) : nextPage,
        later: previous ? previous.later + 1 : 0,
      }));
    } catch (e) {
      if (!controller.signal.aborted) {
        if (accessDenied(e)) onDenied(e);
        else setMoreError(getErrorMessage(e));
      }
    } finally {
      if (moreRequest.current === controller) moreRequest.current = null;
      if (!controller.signal.aborted) setMoreLoading(false);
    }
  }

  /**
   * Reads every page on screen again, for a poll: nothing says that it reads, and its answer is
   * dropped where another read has begun or more rows have come meanwhile. One that fails is read
   * as by `retry`, which says why. Answers with what it put on screen, or null.
   */
  async function readBehind(signal: AbortSignal): Promise<Page | null> {
    const { first: view, shown: before } = latest.current;
    const last = sent.current;
    const isAlone = () =>
      !signal.aborted &&
      sent.current === last &&
      latest.current.shown === before &&
      firstRead.current === null &&
      moreRequest.current === null;
    if (before === null || !isAlone()) return null;
    const changesSeen = adminChangesSeen();
    try {
      let all = await view.read();
      let count = 0;
      while (count < before.later && all.next_cursor != null && isAlone()) {
        const more = await following.current.next(all.next_cursor, all, signal);
        all = following.current.merge(all, more);
        count += 1;
      }
      if (!isAlone()) return null;
      asked.current = changesSeen;
      setShown({ page: all, later: count });
      setError(null);
      return all;
    } catch (e) {
      if (!isAlone()) return null;
      if (accessDenied(e)) {
        setShown(null);
        onDenied(e);
      } else if (error === null) readAgain();
      return null;
    }
  }

  return {
    page,
    /** How many pages after the first are on screen. */
    later: shown?.later ?? 0,
    /** Whether there is nothing to show yet. */
    loading: reading && page === null,
    /** Whether the first page is being read, also behind the rows on screen. */
    reading,
    error: isNew ? null : error,
    /** Whether the rows on screen are from before a read that failed. */
    stale: error !== null && page !== null,
    /** Reads every page on screen again. Without it there is nothing a retry could change. */
    retry: unreadable ? undefined : readAgain,
    readBehind,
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
