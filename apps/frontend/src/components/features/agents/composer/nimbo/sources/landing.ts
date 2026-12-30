'use client';

import { useEffect } from 'react';
import { LANDS_MS } from '../Nimbo';
import { BAND, useNimboMoment, type NimboReaction } from '../reactions';

const GLAD: NimboReaction = {
  id: 'setup.landed',
  mood: 'happy',
  // Also while it drops, which it does as it appears.
  moodMs: LANDS_MS + 1_800,
  priority: BAND.GREETING,
};

/**
 * Nimbo is glad as it drops onto the task box once the models are set up. It says nothing: the
 * notice that made way for it has just said that they are ready.
 */
export function useLanding(landed: boolean): NimboReaction | null {
  const [moment, fire] = useNimboMoment();
  useEffect(() => {
    if (landed) fire(GLAD);
  }, [landed, fire]);
  return moment;
}
