'use client';

import { useEffect, useState } from 'react';

/**
 * The current time, read every second while `active`, and on the render where `active` turns on:
 * the last reading can be long past by then.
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
