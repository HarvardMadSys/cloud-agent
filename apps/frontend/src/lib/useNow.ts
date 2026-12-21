'use client';

import { useEffect, useState } from 'react';

/**
 * The current time, read again every second while `active`.
 *
 * It is also read on the render where `active` turns on. The last reading is
 * from the last tick, or from the first render, which can be long past by
 * then: a turn that starts on a page left open for an hour would otherwise
 * count from an hour ago, and show no time at all until the next tick.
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
    if (!active) return;
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [active]);
  return now;
}
