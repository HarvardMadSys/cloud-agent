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

/** The server's page when none is asked for, and the largest it gives. */
const COMMANDS_PAGE = 50;
const COMMANDS_PAGE_MAX = 200;

type ReadCommands = (cursor: string | null, limit?: number) => Promise<ThreadCommandsApi | null>;

/** The list again from its top, as far down as the `shown` rows reach, in whole pages. */
async function readShown(read: ReadCommands, shown: number): Promise<ThreadCommandsApi[]> {
  const pages: ThreadCommandsApi[] = [];
  let left = Math.max(1, Math.ceil(shown / COMMANDS_PAGE)) * COMMANDS_PAGE;
  let cursor: string | null = null;
  do {
    const limit = Math.min(left, COMMANDS_PAGE_MAX);
    const page = await read(cursor, limit === COMMANDS_PAGE ? undefined : limit);
    if (!page) return [];
    pages.push(page);
    left -= page.executions.length;
    cursor = page.executions.length > 0 ? page.page.next_cursor : null;
  } while (cursor && left > 0);
  return pages;
}

/**
 * The pages read for `query`, which start over with it. A refresh reads every shown row again: on a
 * cadence while a turn runs, and once more when it settles. It never overlaps another read, and
 * one that is due while a read is in flight or the page is hidden waits. So does a next page asked
 * for during a refresh, which then follows the refreshed rows.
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
  // The first page or the next one is on its way; a refresh of what is shown is not announced.
  const [loading, setLoading] = useState(false);
  const shown = useRef(pages);
  const inFlight = useRef<AbortController | null>(null);
  const refreshDue = useRef(false);
  const moreDue = useRef(false);
  const runDue = useRef(() => {});
  const show = useCallback((next: ThreadCommandsApi[]) => {
    shown.current = next;
    setPages(next);
  }, []);

  const load = useCallback(
    async (cursor: string | null) => {
      if (inFlight.current) return;
      const controller = new AbortController();
      const { signal } = controller;
      inFlight.current = controller;
      const read: ReadCommands = (from, limit) => {
        signal.throwIfAborted();
        return getThreadContextCommands(jobId, { ...query, cursor: from, limit }, signal);
      };
      const before = shown.current;
      setLoading(cursor !== null || before.length === 0);
      try {
        let next: ThreadCommandsApi[];
        if (cursor) {
          const page = await read(cursor);
          next = page ? [...before, page] : [];
        } else {
          const rows = before.reduce((count, page) => count + page.executions.length, 0);
          next = await readShown(read, rows);
        }
        if (signal.aborted) return;
        setError(null);
        show(next);
      } catch (cause) {
        if (!signal.aborted) setError(failure(cause, 'executions.loadError'));
      } finally {
        if (inFlight.current === controller) {
          inFlight.current = null;
          setLoading(false);
          runDue.current();
        }
      }
    },
    [jobId, query, show],
  );
  const showMore = () => {
    if (inFlight.current) {
      moreDue.current = true;
      setLoading(true);
      return;
    }
    const cursor = shown.current.at(-1)?.page.next_cursor;
    if (cursor) void load(cursor);
  };
  const runRefresh = () => {
    if (!refreshDue.current || inFlight.current || document.visibilityState !== 'visible') return;
    refreshDue.current = false;
    void load(null);
  };
  runDue.current = () => {
    if (moreDue.current) {
      moreDue.current = false;
      showMore();
    }
    runRefresh();
  };

  useEffect(() => {
    show([]);
    moreDue.current = false;
    void load(null);
    return () => {
      inFlight.current?.abort();
      inFlight.current = null;
    };
  }, [load, conversationKey, show]);

  useEffect(() => {
    const onVisible = () => runDue.current();
    document.addEventListener('visibilitychange', onVisible);
    return () => document.removeEventListener('visibilitychange', onVisible);
  }, []);

  const wasActive = useRef(active);
  useEffect(() => {
    const refresh = () => {
      refreshDue.current = true;
      runDue.current();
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
  return { pages, error, loading, more, showMore };
}
