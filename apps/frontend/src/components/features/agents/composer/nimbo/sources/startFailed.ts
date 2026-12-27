'use client';

import { useEffect, useRef } from 'react';
import { BAND, useNimboMoment, type NimboReaction } from '../reactions';

const SORRY: NimboReaction = {
  id: 'start.failed',
  mood: 'sad',
  moodMs: 4_000,
  priority: BAND.SERVICE + 50,
};

/**
 * Nimbo is sorry when a task could not be started. A start that works leaves the page, so one
 * that ends here has failed. It says nothing: the task box shows what went wrong. In the reader's
 * hand its face is that of its play, and it shows the rest of this once it is let go
 * (`settle` in `useNimbo.ts`).
 */
export function useStartFailed(starting: boolean): NimboReaction | null {
  const [moment, fire] = useNimboMoment();
  const was = useRef(starting);
  useEffect(() => {
    if (was.current && !starting) fire(SORRY);
    was.current = starting;
  }, [starting, fire]);
  return starting ? null : moment;
}
