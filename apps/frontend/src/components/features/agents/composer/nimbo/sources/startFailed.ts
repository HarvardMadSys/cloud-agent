'use client';

import { useEffect, useRef, useState } from 'react';
import { BAND, useNimboMoment, type NimboReaction } from '../reactions';

const SORRY: NimboReaction = {
  id: 'start.failed',
  mood: 'sad',
  moodMs: 4_000,
  priority: BAND.SERVICE + 50,
};

/**
 * Whether a task is being started, read off Nimbo itself: it cheers from Run until the task has
 * started (`useNimbo.ts`), and that is in its `data-mood`. Asking the page instead would add to
 * what every reader downloads first.
 */
export function useStarting(): boolean {
  const [starting, setStarting] = useState(false);
  useEffect(() => {
    const nimbo = document.querySelector('button.ui-nimbo');
    if (!nimbo) return undefined;
    const read = () => setStarting(nimbo.getAttribute('data-mood') === 'cheering');
    read();
    const watch = new MutationObserver(read);
    watch.observe(nimbo, { attributes: true, attributeFilter: ['data-mood'] });
    return () => watch.disconnect();
  }, []);
  return starting;
}

/**
 * Nimbo is sorry when a task could not be started. A start that works leaves the page, so one
 * that ends here has failed. It says nothing: the task box shows what went wrong.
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
