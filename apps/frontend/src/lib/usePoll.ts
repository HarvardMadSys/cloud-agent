'use client';

import { useEffect, useRef } from 'react';

import { pollWhileVisible, type PollOptions } from './visiblePolling';

/** How long a poll waits for the read before it. The API client has no timeout of its own. */
export const STALLED_READ_MS = 60_000;

/**
 * Calls `read` every `everyMs` while the page is shown, first after that long; null stops it.
 *
 * One read is out at a time, so `read` returns its promise. One with no answer after
 * `STALLED_READ_MS` is given up and sent again, and `read` drops an answer older than the last it
 * sent. Showing the page sends only a read that fell due meanwhile, or was cut short by hiding it.
 *
 * It keeps no answer and shows no failure: both are `read`'s. The read of a page that opens is the
 * page's own, since a tab opened in the background needs it too. For a pace that each answer sets,
 * use `pollWhileVisible`.
 */
export function usePoll(
  read: (signal: AbortSignal) => Promise<unknown> | void,
  everyMs: number | null,
  { everyReturn }: PollOptions = {},
): void {
  const latest = useRef(read);
  useEffect(() => {
    latest.current = read;
  });
  useEffect(() => {
    if (everyMs === null) return undefined;
    return pollWhileVisible(
      async (signal) => {
        const answered = (async () => latest.current(signal))().then(
          () => everyMs,
          () => everyMs,
        );
        let timer: ReturnType<typeof setTimeout> | undefined;
        const stalled = new Promise<number>((resolve) => {
          timer = setTimeout(resolve, STALLED_READ_MS, 0);
        });
        const wait = await Promise.race([answered, stalled]);
        clearTimeout(timer);
        return wait;
      },
      everyMs,
      { everyReturn },
    );
  }, [everyMs, everyReturn]);
}

const startedAt = new WeakMap<AbortController, number>();

/** The controller of a read that starts now. */
export function startRead(): AbortController {
  const controller = new AbortController();
  startedAt.set(controller, performance.now());
  return controller;
}

/**
 * Whether a poll should leave `read` to answer: one the page sent itself, such as when it opened,
 * and that is still out. One that may never settle must not end the polling.
 */
export function awaitsRead(read: AbortController | null): boolean {
  const started = read === null ? undefined : startedAt.get(read);
  return started !== undefined && performance.now() - started < STALLED_READ_MS;
}
