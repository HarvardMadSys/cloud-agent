'use client';

import { hashKey } from '@tanstack/react-query';
import { useEffect, useId, useMemo, useRef, useState, useSyncExternalStore } from 'react';

import { appQueryClient } from '@/lib/query/appQueryClient';
import type { KeptRead } from '@/lib/query/keptRead';

import { useSignedInAccount } from './AuthProvider';

interface Shown<T> {
  /** The last answer. A refresh that fails leaves it. */
  data: T | null;
  /**
   * Why the last read since the view opened failed, or null. It stays while the read is sent again,
   * and its Retry with it.
   */
  error: unknown;
  /** How many have failed since then, so that a view can say the same error again. */
  failures: number;
  /** Nothing has been answered yet, neither with data nor with a failure. */
  loading: boolean;
}

export interface Read<T> extends Shown<T> {
  /** Whether a read this view asked for with `refresh` is under way. */
  refreshing: boolean;
  /** Reads again, for a Retry or after a change. The answer, or null where it failed. */
  refresh: () => Promise<T | null>;
  /**
   * Shows what a change left, ahead of a read under way. Where `next` is made from the answer
   * before and there is none, it reads instead. Made from one that could not be read again, it is
   * shown until the view closes, and not kept.
   */
  replace: (next: T | ((old: T) => T)) => void;
}

const UNREAD = { data: null, error: null, failures: 0, loading: true };

/**
 * A kept read as a view shows it: the last answer at once, and a read behind it. The views of one
 * read share its answer. Without an account it lasts as long as the view.
 *
 * With `keepShown`, `data` stays the answer to the arguments before while others are first read.
 */
export function useRead<T, A extends readonly unknown[]>(
  resource: KeptRead<T, A>,
  args: A,
  { keepShown = false }: { keepShown?: boolean } = {},
): Read<T> {
  const own = useId();
  const account = useSignedInAccount() ?? own;
  const id = hashKey(resource.keyOf(account, ...args));
  /** The read `refresh` has sent, by its key. */
  const [refreshing, setRefreshing] = useState<string | null>(null);

  const view = useMemo(() => {
    const answers = appQueryClient.getQueryCache();
    let failedBefore = answers.get(id)?.state.errorUpdateCount ?? 0;
    let shown: Shown<T> = UNREAD;
    let changed = () => {};
    const refresh = async () => {
      setRefreshing(id);
      try {
        return await resource.reread(account, ...args);
      } catch {
        return null;
      } finally {
        setRefreshing((current) => (current === id ? null : current));
      }
    };
    return {
      subscribe: (listener: () => void) => {
        changed = listener;
        return answers.subscribe(({ query }) => {
          if (query.queryHash === id) changed();
        });
      },
      state: () => {
        const state = answers.get(id)?.state;
        // The cache tells of a removal at once, so one made again after it counts from nothing.
        if (!state) {
          failedBefore = 0;
          return UNREAD;
        }
        // Once a refresh has failed, the answer before it is no longer the resource's last one. It
        // stays on screen until the view closes, unless the cache has been emptied.
        const left = state.data === undefined ? null : shown.data;
        const data = resource.last(account, ...args) ?? left;
        const failures = state.errorUpdateCount - failedBefore;
        let error: unknown = null;
        // The cache clears an error when the next read starts.
        if (failures > 0) error = state.fetchStatus === 'idle' ? state.error : shown.error;
        if (data !== shown.data || error !== shown.error || failures !== shown.failures) {
          shown = { data, error, failures, loading: data === null && error === null };
        }
        return shown;
      },
      open: () => {
        void resource.read(account, ...args).catch(() => undefined);
        return () => {
          if (account !== own) return;
          appQueryClient.removeQueries({ queryKey: resource.keyOf(own, ...args) });
        };
      },
      refresh,
      replace: (next: T | ((old: T) => T)) => {
        const old = resource.last(account, ...args);
        if (!(next instanceof Function)) resource.keep(account, next, ...args);
        else if (old !== null) resource.keep(account, next(old), ...args);
        else if (shown.data === null) void refresh();
        else {
          resource.forget(account, ...args);
          shown = { ...shown, data: next(shown.data) };
          changed();
        }
      },
    };
    // `id` stands for the resource, the account and the arguments.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id]);
  const state = useSyncExternalStore(view.subscribe, view.state, view.state);
  useEffect(() => view.open(), [view]);

  const { data, loading } = state;
  const before = useRef({ account, id, data });
  const waits =
    keepShown && loading && id !== before.current.id && account === before.current.account;
  useEffect(() => {
    if (!waits) before.current = { account, id, data };
  });
  return {
    ...state,
    data: waits ? before.current.data : data,
    refreshing: refreshing === id,
    refresh: view.refresh,
    replace: view.replace,
  };
}
