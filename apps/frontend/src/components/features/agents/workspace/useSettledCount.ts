'use client';

import { useEffect, useState } from 'react';

/** How long a run of diff additions must go quiet before the tree reloads. */
const DIFF_SETTLE_MS = 1500;

/**
 * The diff count once it stops moving. It is part of the workspace refresh key,
 * and the agent adds files one at a time: reloading the tree for each addition
 * cost over a hundred requests in a twenty-file turn. `job.state` is in the key
 * too, so a settled turn still reloads at once.
 */
export function useSettledCount(value: number): number {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    if (settled === value) return;
    const timer = setTimeout(() => setSettled(value), DIFF_SETTLE_MS);
    return () => clearTimeout(timer);
  }, [value, settled]);
  return settled;
}
