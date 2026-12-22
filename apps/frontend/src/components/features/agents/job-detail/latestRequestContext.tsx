'use client';

import { createContext, useContext, useMemo, useRef, type ReactNode } from 'react';
import type { StoredEvent } from '../trajectory/trajectorySteps';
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
 * The conversation's latest finished request, for the header's meter and the
 * composer's context line. It is read from the page's events, so it costs no
 * request and follows the event stream. The value keeps its identity until the
 * numbers change, so a streamed event draws neither of them again.
 *
 * The events of a conversation arrive in pages, oldest first. Until they have
 * all been read once there is no value: an early page's last request is not
 * the latest, whether the next page is on its way or its read failed.
 */
export function LatestRequestProvider({
  threadId,
  events,
  jobs,
  loading,
  failed = false,
  children,
}: {
  threadId: string;
  events: readonly StoredEvent[];
  /** The conversation's turns, which say what each ran on. */
  jobs?: readonly RunRow[];
  /** The page is still reading the conversation's events. */
  loading: boolean;
  /** Its last read failed, so the events may be only the first pages. */
  failed?: boolean;
  children: ReactNode;
}) {
  const complete = useRef<string | null>(null);
  if (!loading && !failed) complete.current = threadId;
  const read = complete.current === threadId;
  const next = useMemo(() => (read ? readLatestRequest(events, jobs) : null), [read, events, jobs]);
  const held = useRef(next);
  if (!same(held.current, next)) held.current = next;
  return <Latest.Provider value={held.current}>{children}</Latest.Provider>;
}

/** The conversation's latest finished request; null while none is recorded. */
export function useLatestRequest(): LatestRequest | null {
  return useContext(Latest);
}
