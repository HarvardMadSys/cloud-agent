'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import {
  getThreadContextCommands,
  type CommandFilter,
  type CommandSort,
  type ThreadCommandsApi,
} from '@/lib/api/agents';
import { failure, type Message } from '@/lib/i18n/translate';

export interface CommandQuery {
  filter: CommandFilter;
  sort: CommandSort;
  q: string;
  program: string | null;
}

const COMMANDS_REFRESH_MS = 5_000;

/**
 * The pages read for `query`, which start over with it. A refresh reads the first page again: on a
 * cadence while a turn runs, and once more when it settles. It never overlaps another read, and
 * one that is due while a read is in flight or the page is hidden waits.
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
  const [loading, setLoading] = useState(false);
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
      try {
        const page = await getThreadContextCommands(jobId, { ...query, cursor }, signal);
        if (signal.aborted) return;
        setError(null);
        if (!page) setPages([]);
        else setPages((previous) => (cursor ? [...previous, page] : [page]));
      } catch (cause) {
        if (!signal.aborted) setError(failure(cause, 'executions.loadError'));
      } finally {
        if (inFlight.current === controller) {
          inFlight.current = null;
          setLoading(false);
          runRefresh.current();
        }
      }
    },
    [jobId, query],
  );
  runRefresh.current = () => {
    if (!refreshDue.current || inFlight.current || document.visibilityState !== 'visible') return;
    refreshDue.current = false;
    void load(null);
  };

  useEffect(() => {
    setPages([]);
    void load(null);
    return () => {
      inFlight.current?.abort();
      inFlight.current = null;
    };
  }, [load, conversationKey]);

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
  return { pages, error, loading, more, showMore: () => void load(more) };
}
