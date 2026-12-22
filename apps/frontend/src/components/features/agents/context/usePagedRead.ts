'use client';

import { useEffect, useRef, useState } from 'react';

/**
 * A list's first page, read again when `revision` changes, and its later pages on request. What
 * was read for another `key` is never handed out, and a replaced or unmounted list aborts its
 * reads, so a late answer changes nothing.
 */
export function usePagedRead<P extends { next_cursor: string | null }>(
  key: string,
  revision: string,
  read: (cursor: string | undefined, signal: AbortSignal) => Promise<P | null>,
) {
  const [first, setFirst] = useState<{ key: string; page: P | null; error: boolean } | null>(null);
  const [later, setLater] = useState<P[]>([]);
  const [loadingMore, setLoadingMore] = useState(false);
  const [moreError, setMoreError] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const list = useRef<AbortController | null>(null);
  const readRef = useRef(read);
  readRef.current = read;

  useEffect(() => {
    const controller = new AbortController();
    list.current = controller;
    setLater([]);
    setLoadingMore(false);
    setMoreError(false);
    const show = (page: P | null, error: boolean) => {
      if (!controller.signal.aborted) setFirst({ key, page, error });
    };
    readRef.current(undefined, controller.signal).then(
      (page) => show(page, false),
      () => show(null, true),
    );
    return () => controller.abort();
  }, [key, revision, attempt]);

  const current = first?.key === key ? first : null;
  const pages = current?.page ? [current.page, ...later] : [];
  const cursor = pages.at(-1)?.next_cursor;

  const loadMore = async () => {
    if (!cursor || loadingMore || !list.current) return;
    const { signal } = list.current;
    setLoadingMore(true);
    setMoreError(false);
    try {
      const page = await read(cursor, signal);
      if (page && !signal.aborted) setLater((old) => [...old, page]);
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
      setFirst(null);
      setAttempt((value) => value + 1);
    },
    hasMore: Boolean(cursor),
    loadMore,
    loadingMore,
    moreError,
  };
}
