'use client';

import { useEffect, useState } from 'react';

/** How long a run of diff additions must go quiet before the tree reloads. */
const DIFF_SETTLE_MS = 1500;

/**
 * The diff count, but only once it stops moving.
 *
 * The agent adds files to the diff one at a time, and this count is part of
 * the workspace refresh key — so every single addition used to reload the
 * root, every expanded directory and the open file, each its own request over
 * a link where one round trip is several hundred milliseconds. A turn touching
 * twenty files with four directories open issued around a hundred and twenty.
 *
 * Collapsing a burst into one reload leaves the tree briefly stale while the
 * agent is mid-write, which is the right trade: `job.state` is also in the key,
 * so a settled turn still reloads immediately regardless of this delay.
 */
export function useSettledCount(value: number, delayMs: number = DIFF_SETTLE_MS): number {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    if (settled === value) return;
    const timer = setTimeout(() => setSettled(value), delayMs);
    return () => clearTimeout(timer);
  }, [value, delayMs, settled]);
  return settled;
}
