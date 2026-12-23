'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import { readPages } from './readPages';

/**
 * A list's first page, and its later pages on request. When `revision` changes, as many pages as
 * are shown are read again and then replace them together. What was read for another `key` is never
 * handed out, and a replaced or unmounted list aborts its reads, so a late answer changes nothing.
 */
export function usePagedRead<P extends { next_cursor: string | null }>(
  key: string,
  revision: string,
  read: (cursor: string | undefined, signal: AbortSignal) => Promise<P | null>,
) {
  const [list, setList] = useState<{ key: string; pages: P[]; error: boolean } | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);
  const [moreError, setMoreError] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const reads = useRef<AbortController | null>(null);
  const readRef = useRef(read);
  readRef.current = read;
  // Ahead of the state, for a page that arrives while the list is read again.
  const held = useRef(list);
  const show = useCallback((next: typeof held.current) => {
    held.current = next;
    setList(next);
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    reads.current = controller;
    setLoadingMore(false);
    setMoreError(false);
    const readPage = readRef.current;
    readPages(
      () => (held.current?.key === key ? held.current.pages.length : 1),
      (cursor) => readPage(cursor ?? undefined, signal),
      (page) => page.next_cursor,
    ).then(
      (pages) => {
        if (!signal.aborted) show({ key, pages, error: false });
      },
      () => {
        if (!signal.aborted) show({ key, pages: [], error: true });
      },
    );
    return () => controller.abort();
  }, [key, revision, attempt, show]);

  const current = list?.key === key ? list : null;
  const pages = current?.pages ?? [];
  const cursor = pages.at(-1)?.next_cursor;

  const loadMore = async () => {
    if (!cursor || loadingMore || !reads.current) return;
    const { signal } = reads.current;
    setLoadingMore(true);
    setMoreError(false);
    try {
      const page = await read(cursor, signal);
      const now = held.current;
      if (page && now && !now.error && !signal.aborted) {
        show({ ...now, pages: [...now.pages, page] });
      }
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
      show(null);
      setAttempt((value) => value + 1);
    },
    hasMore: Boolean(cursor),
    loadMore,
    loadingMore,
    moreError,
  };
}
