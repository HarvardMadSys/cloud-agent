'use client';

import { useEffect, useReducer } from 'react';

/** An hour and a minute of the local day. */
export type LocalTime = readonly [hour: number, minute: number];

/** A timer cannot wait longer than this. */
const LONGEST_WAIT_MS = 2 ** 31 - 1;

/** The local date of `time`, e.g. 2027-01-01. */
export function dayOf(time: Date): string {
  const two = (part: number) => String(part).padStart(2, '0');
  return `${time.getFullYear()}-${two(time.getMonth() + 1)}-${two(time.getDate())}`;
}

/** The next of `times` after `from`, today or tomorrow by the local clock. */
export function nextLocalTime(from: Date, times: readonly LocalTime[]): number {
  const [year, month, date] = [from.getFullYear(), from.getMonth(), from.getDate()];
  const coming = [0, 1]
    .flatMap((day) =>
      times.map(([hour, minute]) => new Date(year, month, date + day, hour, minute).getTime()),
    )
    .filter((at) => at > from.getTime());
  return Math.min(...coming);
}

/**
 * The time now by the browser's clock. The caller is drawn again at each of `times`, which must be
 * the same list at every call, and when the tab is shown again, since a sleeping computer keeps no
 * timer. It asks the clock again each time, so a changed time zone or a shifted hour is followed.
 */
export function useLocalClock(times: readonly LocalTime[]): Date {
  const [, again] = useReducer((count: number) => count + 1, 0);
  useEffect(() => {
    let timer = 0;
    const wait = () => {
      const now = new Date();
      // A timer that rings early is set again for what is left.
      const left = Math.max(1, nextLocalTime(now, times) - now.getTime());
      timer = window.setTimeout(
        () => {
          again();
          wait();
        },
        Math.min(left, LONGEST_WAIT_MS),
      );
    };
    const shown = () => {
      if (document.hidden) return;
      window.clearTimeout(timer);
      again();
      wait();
    };
    wait();
    document.addEventListener('visibilitychange', shown);
    return () => {
      window.clearTimeout(timer);
      document.removeEventListener('visibilitychange', shown);
    };
  }, [times]);
  return new Date();
}
