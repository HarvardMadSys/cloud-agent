'use client';

import { dayOf, useLocalClock, type LocalTime } from '../localClock';
import { BAND } from '../reactions';
import { oneOf } from '../seen';
import { useDated, type Dated } from './dated';
import type { NimboRoom } from '.';

/** The night, by the reader's clock: from the first of these to the second. */
const NIGHT: readonly LocalTime[] = [
  [0, 30],
  [5, 0],
];

const LINES = ['nimbo.time.late.light', 'nimbo.time.late.stars', 'nimbo.time.late.fluff'] as const;

export function isLateNight(now: Date): boolean {
  const [[fromHour, fromMinute], [toHour, toMinute]] = NIGHT as [LocalTime, LocalTime];
  const minute = now.getHours() * 60 + now.getMinutes();
  return minute >= fromHour * 60 + fromMinute && minute < toHour * 60 + toMinute;
}

function nightOf(night: string): Dated {
  return {
    key: night,
    wear: { id: `time.late.${night}`, wears: 'nightcap', priority: BAND.AMBIENT },
    line: {
      says: () => oneOf(LINES),
      wasSaid: (seen) => seen.late === night,
      said: (seen) => ({ ...seen, late: night }),
    },
  };
}

/**
 * Late at night Nimbo wears its nightcap, which goes on and off at the hour. It says one line a
 * night for each account, also over a reload.
 */
export function useLateNight({ account }: NimboRoom) {
  const now = useLocalClock(NIGHT);
  const night = isLateNight(now) ? dayOf(now) : null;
  return useDated(account, night === null ? null : nightOf(night), !document.hidden);
}
