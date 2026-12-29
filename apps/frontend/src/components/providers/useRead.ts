'use client';

import { hashKey } from '@tanstack/react-query';
import { useCallback, useEffect, useState } from 'react';

import type { KeptRead } from '@/lib/query/keptRead';

import { useSignedInAccount } from './AuthProvider';

interface Shown<T> {
  /** The last answer, with the changes made here since. A read that fails leaves it. */
  data: T | null;
  /** Why the last read failed, or null. It stays while Retry reads, and its notice with it. */
  error: unknown;
  /** How many have failed since the view opened, so that a view can say the same error again. */
  failures: number;
  /** Whether a read sent with `refresh` is under way. */
  refreshing: boolean;
}

export interface Read<T> extends Shown<T> {
  /** Nothing has been answered yet, neither with data nor with a failure. */
  loading: boolean;
  /**
   * Reads again; a read under way is dropped for this one. The answer, or null where it failed or
   * a change came first. After a change that may be in no answer yet, `forget` the kept one before.
   */
  refresh: () => Promise<T | null>;
  /**
   * `refresh` for a change that needs the newest answer. It ends with that answer or throws, also
   * once the view has gone, since the change is still to be sent.
   */
  refreshOrThrow: () => Promise<T>;
  /**
   * Shows what a change left; a read sent before it is not shown. The answer kept for the next
   * visit changes with it, where there is one.
   */
  replace: (change: (old: T | null) => T) => void;
}

/**
 * A kept read as a view shows it: the last answer at once, and a read behind it. While not
 * `active`, it sends none, and `loading` stays true where nothing is kept.
 *
 * A list may be old for a moment, a choice made from it may not. So what a reader has not touched
 * is not sent as their choice, a selection that could not be read again is not changed, and what a
 * newer list no longer has is not chosen any more, which the form shows.
 */
export function useRead<T, A extends readonly unknown[]>(
  resource: KeptRead<T, A>,
  args: A,
  { active = true }: { active?: boolean } = {},
): Read<T> {
  const account = useSignedInAccount();
  const id = hashKey(resource.keyOf(account ?? '', ...args));
  const opened = () => ({
    // `last` counts reads and changes: only the last read may land, and none sent before a change.
    visit: { id, args, last: 0 },
    data: resource.last(account, ...args),
    error: null as unknown,
    failures: 0,
    refreshing: false,
  });
  const [held, setHeld] = useState(opened);
  // Another account or other arguments: nothing of the ones before is drawn.
  const shown = held.visit.id === id ? held : opened();
  if (shown !== held) setHeld(shown);
  const { visit, data, error, failures, refreshing } = shown;

  useEffect(() => {
    // They can change and make the same key, such as the end of a week that ends now.
    visit.args = args;
  });

  const show = useCallback(
    (part: (old: Shown<T>) => Partial<Shown<T>>) =>
      setHeld((old) => (old.visit === visit ? { ...old, ...part(old) } : old)),
    [visit],
  );

  const send = useCallback(
    async (how: 'read' | 'retry') => {
      const request = ++visit.last;
      try {
        const answer = await resource[how](account, ...visit.args);
        const shown = request === visit.last;
        if (shown) show(() => ({ data: answer, error: null, refreshing: false }));
        return { answer, shown };
      } catch (cause) {
        if (request === visit.last) {
          show((old) => ({ error: cause, failures: old.failures + 1, refreshing: false }));
        }
        throw cause;
      }
    },
    [resource, account, visit, show],
  );

  useEffect(() => {
    if (!active) return;
    send('read').catch(() => undefined);
    return () => {
      visit.last += 1;
    };
  }, [send, visit, active]);

  const reread = useCallback(() => {
    show(() => ({ refreshing: true }));
    return send('retry');
  }, [show, send]);
  const refresh = useCallback(
    () =>
      reread().then(
        ({ answer, shown }) => (shown ? answer : null),
        () => null,
      ),
    [reread],
  );
  const refreshOrThrow = async () => (await reread()).answer;

  const replace = (change: (old: T | null) => T) => {
    visit.last += 1;
    show((old) => ({ data: change(old.data), refreshing: false }));
    const kept = resource.last(account, ...args);
    // Either way a read under way is let go of, and whoever else waits for it gets a newer answer.
    if (kept === null) resource.forget(account, ...args);
    else resource.keep(account, change(kept), ...args);
  };

  const loading = data === null && error === null;
  return { data, error, failures, refreshing, loading, refresh, refreshOrThrow, replace };
}
