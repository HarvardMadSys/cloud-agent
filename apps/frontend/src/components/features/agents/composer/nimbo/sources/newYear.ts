'use client';

import { useLocalClock, type LocalTime } from '../localClock';
import { BAND } from '../reactions';
import { useDated, type Dated } from './dated';
import type { NimboRoom } from '.';

/** The hat goes on at the first of these on New Year's Eve; the year turns at the second. */
const TURNS: readonly LocalTime[] = [
  [23, 0],
  [0, 0],
];

/** The year that has just begun on 1 January, `eve` in the last hour before it, or else null. */
export function newYearOf(now: Date): number | 'eve' | null {
  if (now.getMonth() === 0 && now.getDate() === 1) return now.getFullYear();
  const eve = now.getMonth() === 11 && now.getDate() === 31 && now.getHours() >= TURNS[0]![0];
  return eve ? 'eve' : null;
}

function turnOf(turn: number | 'eve'): Dated {
  // Over the nightcap, when the year is half an hour old.
  const wear = {
    id: `time.newYear.${turn}`,
    wears: 'partyHat',
    keepsOn: true,
    priority: BAND.AMBIENT + 10,
  };
  if (turn === 'eve') return { key: turn, wear };
  return {
    key: String(turn),
    wear,
    line: {
      says: () => 'nimbo.time.newYear',
      wasSaid: (seen) => seen.newYear === turn,
      said: (seen) => ({ ...seen, newYear: turn }),
    },
  };
}

/**
 * Nimbo wears a party hat from the last hour of the year to the end of 1 January. On that day it
 * wishes each account a happy new year once.
 */
export function useNewYear({ account }: NimboRoom) {
  const turn = newYearOf(useLocalClock(TURNS));
  return useDated(account, turn === null ? null : turnOf(turn));
}
