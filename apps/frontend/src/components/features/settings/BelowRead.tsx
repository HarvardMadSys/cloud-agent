'use client';

import { useEffect, useState, type ReactNode } from 'react';

/** How long what is below waits for a slow answer above it. */
export const ABOVE_WAIT_MS = 4000;

/**
 * What is laid out below a list still being read, whose length nobody knows yet. It is mounted at
 * once, so its own reads start with the list's, and drawn when the list is `ready` (answered or
 * failed), where it then stays: the answer never pushes it down. A slow answer holds it back for
 * `ABOVE_WAIT_MS` at most.
 */
export function BelowRead({ ready, children }: { ready: boolean; children: ReactNode }) {
  const [drawn, setDrawn] = useState(ready);
  if (ready && !drawn) setDrawn(true);

  useEffect(() => {
    if (drawn) return undefined;
    const timer = window.setTimeout(() => setDrawn(true), ABOVE_WAIT_MS);
    return () => window.clearTimeout(timer);
  }, [drawn]);

  return <div hidden={!drawn}>{children}</div>;
}
