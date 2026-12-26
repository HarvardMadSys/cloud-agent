'use client';

import { useEffect } from 'react';
import { BAND, useNimboMoment, type NimboReaction } from '../reactions';

/** A tab hidden for this long was left. */
export const AWAY_MS = 5 * 60_000;

const GLAD: NimboReaction = {
  id: 'visit.back',
  mood: 'happy',
  moodMs: 1_800,
  priority: BAND.GREETING,
};

/** Nimbo is glad when the reader comes back to a tab they left. It says nothing. */
export function useBackAfterAway(): NimboReaction | null {
  const [moment, fire] = useNimboMoment();
  useEffect(() => {
    let hiddenAt = document.hidden ? Date.now() : null;
    const changed = () => {
      if (document.hidden) {
        hiddenAt ??= Date.now();
        return;
      }
      if (hiddenAt !== null && Date.now() - hiddenAt >= AWAY_MS) fire(GLAD);
      hiddenAt = null;
    };
    document.addEventListener('visibilitychange', changed);
    return () => document.removeEventListener('visibilitychange', changed);
  }, [fire]);
  return moment;
}
