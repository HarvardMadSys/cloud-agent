'use client';

import { useEffect, useState } from 'react';

import { onTick } from './liveClock';

/**
 * The current time, read on every tick of the shared clock while `active`, and on the render where
 * `active` turns on: the last reading can be long past by then.
 */
export function useNow(active: boolean): number {
  const [now, setNow] = useState(() => Date.now());
  const [wasActive, setWasActive] = useState(active);
  if (active !== wasActive) {
    // Set while rendering: React draws again before the stale time is shown.
    setWasActive(active);
    if (active) setNow(Date.now());
  }
  useEffect(() => {
    if (!active) return undefined;
    return onTick(() => setNow(Date.now()));
  }, [active]);
  return now;
}
