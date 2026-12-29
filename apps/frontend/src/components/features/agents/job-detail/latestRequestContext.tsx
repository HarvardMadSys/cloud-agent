'use client';

import { createContext, useContext, useMemo, useRef, type ReactNode } from 'react';
import type { Trajectory } from '@/lib/trajectory/trajectory';
import { readLatestRequest, type LatestRequest, type RunRow } from './latestRequest';

const Latest = createContext<LatestRequest | null>(null);

function same(a: LatestRequest | null, b: LatestRequest | null): boolean {
  return (
    a?.tokens === b?.tokens &&
    a?.window === b?.window &&
    a?.windowFromEarlierRun === b?.windowFromEarlierRun &&
    a?.compactedAfter === b?.compactedAfter &&
    a?.tools?.count === b?.tools?.count &&
    a?.tools?.tokens === b?.tools?.tokens
  );
}

/**
 * The conversation's latest finished request, read from its trajectory. The value keeps its
 * identity until the numbers change. The trajectory is read in pages, so there is no value until
 * all of it has been read once.
 */
export function LatestRequestProvider({
  trajectory,
  jobs,
  loading,
  failed = false,
  children,
}: {
  trajectory: Trajectory;
  /** The conversation's turns, which say what each ran on. */
  jobs?: readonly RunRow[];
  loading: boolean;
  /** The last read failed, so there may be only some of its pages. */
  failed?: boolean;
  children: ReactNode;
}) {
  const complete = useRef(false);
  if (!loading && !failed) complete.current = true;
  const read = complete.current;
  const next = useMemo(
    () => (read ? readLatestRequest(trajectory, jobs) : null),
    [read, trajectory, jobs],
  );
  const held = useRef(next);
  if (!same(held.current, next)) held.current = next;
  return <Latest.Provider value={held.current}>{children}</Latest.Provider>;
}

/** Null while none is recorded. */
export function useLatestRequest(): LatestRequest | null {
  return useContext(Latest);
}
