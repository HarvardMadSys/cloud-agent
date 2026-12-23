'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import {
  getThreadContextCommands,
  type CommandFilter,
  type CommandSort,
  type ThreadCommandsApi,
} from '@/lib/api/agents';
import { failure, type Message } from '@/lib/i18n/translate';
import { readPages } from '../readPages';

export interface CommandQuery {
  filter: CommandFilter;
  sort: CommandSort;
  q: string;
  program: string | null;
}

const COMMANDS_REFRESH_MS = 5_000;

/**
 * The pages read for `query`, which start over with it. A refresh reads as many pages as are shown
 * again and then replaces them together: on a cadence while a turn runs, and once more when it
 * settles. It never overlaps another read, and one that is due while a read is in flight or the
 * page is hidden waits.
 */
export function useCommandPages(
  jobId: string,
  conversationKey: string,
  query: CommandQuery,
  active: boolean,
) {
  const [pages, setPages] = useState<ThreadCommandsApi[]>([]);
  // Translated as it is shown: a read that depended on `t` would run again at a change of language.
  const [error, setError] = useState<Message | null>(null);
  const [moreError, setMoreError] = useState(false);
  const [loading, setLoading] = useState(false);
  // Ahead of the state: a refresh can follow a read before the page it added is drawn.
  const held = useRef(pages);
  const show = useCallback((next: ThreadCommandsApi[]) => {
    held.current = next;
    setPages(next);
  }, []);
  const inFlight = useRef<AbortController | null>(null);
  const refreshDue = useRef(false);
  const runRefresh = useRef(() => {});

  const load = useCallback(
    async (cursor: string | null) => {
      if (inFlight.current) return;
      const controller = new AbortController();
      const { signal } = controller;
      inFlight.current = controller;
      setLoading(true);
      if (cursor) setMoreError(false);
      const read = (from: string | null) =>
        getThreadContextCommands(jobId, { ...query, cursor: from }, signal);
      try {
        let next: ThreadCommandsApi[];
        if (cursor) {
          const page = await read(cursor);
          next = page ? [...held.current, page] : [];
        } else {
          next = await readPages(
            () => held.current.length,
            read,
            ({ page }) => page.next_cursor,
          );
        }
        if (signal.aborted) return;
        setError(null);
        show(next);
      } catch (cause) {
        if (signal.aborted) return;
        if (cursor) setMoreError(true);
        else setError(failure(cause, 'executions.loadError'));
      } finally {
        if (inFlight.current === controller) {
          inFlight.current = null;
          setLoading(false);
          runRefresh.current();
        }
      }
    },
    [jobId, query, show],
  );
  runRefresh.current = () => {
    if (!refreshDue.current || inFlight.current || document.visibilityState !== 'visible') return;
    refreshDue.current = false;
    void load(null);
  };

  useEffect(() => {
    show([]);
    setMoreError(false);
    void load(null);
    return () => {
      inFlight.current?.abort();
      inFlight.current = null;
    };
  }, [load, show, conversationKey]);

  useEffect(() => {
    const onVisible = () => runRefresh.current();
    document.addEventListener('visibilitychange', onVisible);
    return () => document.removeEventListener('visibilitychange', onVisible);
  }, []);

  const wasActive = useRef(active);
  useEffect(() => {
    const refresh = () => {
      refreshDue.current = true;
      runRefresh.current();
    };
    // A command that finished since the last read must not stay "Running" once the turn settles.
    if (wasActive.current && !active) refresh();
    wasActive.current = active;
    if (!active) return undefined;
    const timer = window.setInterval(() => {
      if (document.visibilityState === 'visible') refresh();
    }, COMMANDS_REFRESH_MS);
    return () => window.clearInterval(timer);
  }, [active]);

  const more = pages.at(-1)?.page.next_cursor ?? null;
  return { pages, error, moreError, loading, more, showMore: () => void load(more) };
}
