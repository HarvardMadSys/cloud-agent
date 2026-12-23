'use client';

import { useCallback, useEffect, useRef, useState } from 'react';

import { UNANSWERED_READ_MS } from '../unansweredRead';
import { readPages } from './readPages';

interface Shown<P> {
  key: string;
  pages: P[];
  /** The last read of the whole list failed; `pages` are what an earlier one brought. */
  error: boolean;
}

/** A read of the whole list under way. */
interface Reading {
  controller: AbortController;
  revision: string;
  /** How many pages it fetches. */
  depth: number;
  /** When it last heard from the server, or began. */
  heardAt: number;
}

/**
 * A list's first page, and its later pages on request. When `revision` changes, as many pages as
 * are shown are read again, and the old ones stay until those land; when that read fails they stay
 * beside `error`. A revision that changes during a read waits for it and is then read once,
 * however often it changed. What was read for another `key` is never handed out, and a replaced or
 * unmounted list aborts its reads, so a late answer changes nothing.
 */
export function usePagedRead<P extends { next_cursor: string | null }>(
  key: string,
  revision: string,
  read: (cursor: string | undefined, signal: AbortSignal) => Promise<P | null>,
) {
  const [shown, setShown] = useState<Shown<P> | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);
  const [moreError, setMoreError] = useState(false);
  const reading = useRef<Reading | null>(null);
  const more = useRef<AbortController | null>(null);
  const latest = useRef({ read, revision });
  latest.current = { read, revision };
  const current = shown?.key === key ? shown : null;
  const held = useRef(0);
  held.current = current?.pages.length ?? 0;

  const start = useCallback(
    (depth: number) => {
      reading.current?.controller.abort();
      more.current?.abort();
      const controller = new AbortController();
      const { signal } = controller;
      const { read: readPage, revision: from } = latest.current;
      const run: Reading = { controller, revision: from, depth, heardAt: Date.now() };
      reading.current = run;
      setLoadingMore(depth > Math.max(1, held.current));
      setMoreError(false);
      const readAll = async () => {
        const pages = await readPages(
          () => run.depth,
          async (cursor) => {
            const page = await readPage(cursor ?? undefined, signal);
            signal.throwIfAborted();
            run.heardAt = Date.now();
            return page;
          },
          (page) => page.next_cursor,
        );
        setShown({ key, pages, error: false });
        held.current = pages.length;
        run.depth = Math.max(1, pages.length);
      };
      const settle = (failed: boolean) => {
        if (signal.aborted) return;
        reading.current = null;
        if (latest.current.revision !== run.revision) {
          start(run.depth);
          return;
        }
        setLoadingMore(false);
        if (!failed) return;
        setShown((old) => ({ key, pages: old?.key === key ? old.pages : [], error: true }));
        // The page asked for during this read did not come either.
        if (run.depth > Math.max(1, held.current)) setMoreError(true);
      };
      void readAll().then(
        () => settle(false),
        () => settle(true),
      );
    },
    [key],
  );

  useEffect(() => {
    setShown((old) => (old?.key === key ? old : null));
    start(1);
    return () => {
      reading.current?.controller.abort();
      reading.current = null;
      more.current?.abort();
    };
  }, [key, start]);

  useEffect(() => {
    const run = reading.current;
    if (!run) start(Math.max(1, held.current));
    else if (run.revision !== revision && Date.now() - run.heardAt >= UNANSWERED_READ_MS)
      start(run.depth);
  }, [revision, start]);

  const pages = current?.pages ?? [];
  const cursor = pages.at(-1)?.next_cursor;

  const loadMore = async () => {
    if (!cursor || loadingMore) return;
    setLoadingMore(true);
    setMoreError(false);
    if (reading.current) {
      // The read under way replaces these rows, so it brings the next page too.
      reading.current.depth += 1;
      return;
    }
    const controller = new AbortController();
    const { signal } = controller;
    more.current = controller;
    try {
      const page = await read(cursor, signal);
      if (page && !signal.aborted)
        setShown((old) => old && { ...old, pages: [...old.pages, page] });
    } catch {
      if (!signal.aborted) setMoreError(true);
    } finally {
      if (!signal.aborted) setLoadingMore(false);
    }
  };

  return {
    pages,
    loading: current === null,
    /** The last read of the list failed; any `pages` are from before it. */
    error: current?.error ?? false,
    retry: () => {
      setShown((old) =>
        old?.key === key && old.pages.length > 0 ? { ...old, error: false } : null,
      );
      start(Math.max(1, held.current));
    },
    hasMore: Boolean(cursor),
    loadMore,
    loadingMore,
    moreError,
  };
}
