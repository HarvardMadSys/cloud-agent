'use client';

import { useEffect, useRef, useState } from 'react';

interface Shown<P> {
  key: string;
  pages: P[];
  error: boolean;
}

/**
 * A list's first page, and its later pages on request. When `revision` changes, as many pages as
 * are shown are read again, and the old ones stay until those land, or for good when that read
 * fails. What was read for another `key` is never handed out, and a replaced or unmounted list
 * aborts its reads, so a late answer changes nothing.
 */
export function usePagedRead<P extends { next_cursor: string | null }>(
  key: string,
  revision: string,
  read: (cursor: string | undefined, signal: AbortSignal) => Promise<P | null>,
) {
  const [shown, setShown] = useState<Shown<P> | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);
  const [moreError, setMoreError] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const list = useRef<AbortController | null>(null);
  /** How many pages the read of the whole list under way fetches; null when there is none. */
  const depth = useRef<number | null>(null);
  const readRef = useRef(read);
  readRef.current = read;
  const current = shown?.key === key ? shown : null;
  const held = useRef(0);
  held.current = current?.pages.length ?? 0;

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    const readPage = readRef.current;
    const before = Math.max(1, held.current);
    list.current = controller;
    depth.current = before;
    setShown((old) => (old?.key === key ? old : null));
    setLoadingMore(false);
    setMoreError(false);
    const readAll = async () => {
      const pages: P[] = [];
      let cursor: string | undefined;
      do {
        const page = await readPage(cursor, signal);
        if (signal.aborted) return;
        if (page) pages.push(page);
        cursor = page?.next_cursor ?? undefined;
      } while (cursor && pages.length < (depth.current ?? 0));
      setShown({ key, pages, error: false });
    };
    void readAll()
      .catch(() => {
        if (signal.aborted) return;
        setShown((old) => (old?.key === key ? old : { key, pages: [], error: true }));
        // The page asked for during this read did not come either.
        if ((depth.current ?? 0) > before) setMoreError(true);
      })
      .finally(() => {
        if (signal.aborted) return;
        depth.current = null;
        setLoadingMore(false);
      });
    return () => controller.abort();
  }, [key, revision, attempt]);

  const pages = current?.pages ?? [];
  const cursor = pages.at(-1)?.next_cursor;

  const loadMore = async () => {
    if (!cursor || loadingMore || !list.current) return;
    const { signal } = list.current;
    setLoadingMore(true);
    setMoreError(false);
    if (depth.current !== null) {
      // The read under way replaces these rows, so it brings the next page too.
      depth.current += 1;
      return;
    }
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
    error: current?.error ?? false,
    retry: () => {
      setShown(null);
      setAttempt((value) => value + 1);
    },
    hasMore: Boolean(cursor),
    loadMore,
    loadingMore,
    moreError,
  };
}
