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
/** The rows Show more adds, and the most one request may ask for: the server's default and limit. */
const PAGE_ROWS = 50;
const MAX_ROWS = 200;

/** `more` adds a page; `refresh` reads again all that is shown, and `first` starts the list. */
type Load = 'first' | 'more' | 'refresh';

/**
 * The pages read for `query`, which start over with it. A refresh reads all the rows shown again,
 * in as few requests as they fit, and then replaces them together: some seconds after the last
 * read while a turn runs, and once more when it settles. One that is due while a read is in flight
 * or the page is hidden waits, and Show more goes ahead of one that is running.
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
  /** How many pages the reader asked for. */
  const wanted = useRef(1);
  const inFlight = useRef<{ controller: AbortController; kind: Load } | null>(null);
  const refreshDue = useRef(false);
  const runRefresh = useRef(() => {});
  const timer = useRef<number>();
  const scheduleRefresh = useRef(() => {});

  const load = useCallback(
    async (kind: Load) => {
      const running = inFlight.current;
      if (running) {
        if (kind !== 'more' || running.kind !== 'refresh') return;
        running.controller.abort();
        refreshDue.current = true;
      }
      window.clearTimeout(timer.current);
      const cursor = kind === 'more' ? (held.current.at(-1)?.page.next_cursor ?? null) : null;
      const controller = new AbortController();
      const { signal } = controller;
      inFlight.current = { controller, kind };
      // A refresh nobody asked for takes no control away.
      setLoading(kind !== 'refresh');
      if (kind === 'more') setMoreError(false);
      const read = (from: string | null, limit: number) =>
        getThreadContextCommands(jobId, { ...query, cursor: from, limit }, signal);
      try {
        let next: ThreadCommandsApi[];
        if (cursor) {
          const page = await read(cursor, PAGE_ROWS);
          next = page ? [...held.current, page] : [];
        } else {
          let rows = wanted.current * PAGE_ROWS;
          const requests = Math.ceil(rows / MAX_ROWS);
          next = await readPages(
            () => requests,
            (from) => {
              const limit = Math.min(rows, MAX_ROWS);
              rows -= limit;
              return read(from, limit);
            },
            ({ page }) => page.next_cursor,
          );
        }
        if (signal.aborted) return;
        if (cursor) wanted.current += 1;
        setError(null);
        show(next);
      } catch (cause) {
        if (signal.aborted) return;
        if (cursor) setMoreError(true);
        else setError(failure(cause, 'executions.loadError'));
      } finally {
        if (inFlight.current?.controller === controller) {
          inFlight.current = null;
          setLoading(false);
          scheduleRefresh.current();
          runRefresh.current();
        }
      }
    },
    [jobId, query, show],
  );
  runRefresh.current = () => {
    if (!refreshDue.current || inFlight.current || document.visibilityState !== 'visible') return;
    refreshDue.current = false;
    void load('refresh');
  };
  // Counted from the end of a read, so that slow ones do not follow each other without a pause.
  scheduleRefresh.current = () => {
    window.clearTimeout(timer.current);
    if (!active) return;
    timer.current = window.setTimeout(() => {
      refreshDue.current = true;
      runRefresh.current();
    }, COMMANDS_REFRESH_MS);
  };

  useEffect(() => {
    show([]);
    wanted.current = 1;
    refreshDue.current = false;
    setMoreError(false);
    void load('first');
    return () => {
      inFlight.current?.controller.abort();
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
    // A command that finished since the last read must not stay "Running" once the turn settles.
    if (wasActive.current && !active) {
      refreshDue.current = true;
      runRefresh.current();
    }
    wasActive.current = active;
    scheduleRefresh.current();
    return () => window.clearTimeout(timer.current);
  }, [active]);

  const more = pages.at(-1)?.page.next_cursor ?? null;
  return { pages, error, moreError, loading, more, showMore: () => void load('more') };
}
