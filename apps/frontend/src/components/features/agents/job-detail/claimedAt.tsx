'use client';

// When a host claimed each run of the conversation, which is where the time of its sandbox's setup
// begins. The row of the turn on the page says it for the newest run; for the others it comes with
// the attempts' timing, since the rows a conversation lists its turns by do not say it.

import { createContext, useContext, useState, type ReactNode } from 'react';

import type { AgentJobApi } from '@/lib/api/agents';
import type { AttemptTiming } from '../trajectory/attemptTimings';

/** The claims of each turn the page has loaded, by its job id, in ms; null until they are read. */
type Claims = ReadonlyMap<string, readonly number[] | null>;

const ClaimsContext = createContext<Claims>(new Map());

function sameClaims(one: readonly number[] | null, other: readonly number[] | null | undefined) {
  if (!one || !other) return one === other;
  return one.length === other.length && one.every((at, index) => at === other[index]);
}

/**
 * The claims `attempts` say, and those of `known` for a turn whose timing is being read again or
 * could not be. `known` itself when nothing changed.
 */
export function readClaims(
  known: Claims,
  jobs: readonly AgentJobApi[],
  attempts: readonly AttemptTiming[],
): Claims {
  const read = new Map<string, number[]>();
  for (const { key, startedAt } of attempts) {
    if (startedAt === undefined) continue;
    const at = Date.parse(startedAt ?? '');
    const jobId = key.slice(0, key.lastIndexOf(':'));
    read.set(jobId, [...(read.get(jobId) ?? []), ...(Number.isFinite(at) ? [at] : [])]);
  }
  const next = new Map(
    jobs.map(({ id }) => {
      const claims = read.get(id);
      return [id, claims?.length ? claims : (known.get(id) ?? claims ?? null)];
    }),
  );
  const same =
    next.size === known.size &&
    [...next].every(([id, claims]) => sameClaims(claims, known.get(id)));
  return same ? known : next;
}

export function ClaimsProvider({
  jobs,
  attempts,
  children,
}: {
  jobs: readonly AgentJobApi[];
  attempts: readonly AttemptTiming[];
  children: ReactNode;
}) {
  const [known, setKnown] = useState<Claims>(() => new Map());
  const claims = readClaims(known, jobs, attempts);
  if (claims !== known) setKnown(claims);
  return <ClaimsContext.Provider value={claims}>{children}</ClaimsContext.Provider>;
}

/**
 * When the run of turn `jobId` that recorded something at `recordedAt` was claimed, in ms.
 * `rowStart` is the start the turn's own row says, which is its newest run's. Null while the page
 * may still learn it, and undefined where nothing will say it.
 */
export function useClaimedAt(
  jobId: string,
  rowStart: string | null | undefined,
  recordedAt: string | null | undefined,
): number | null | undefined {
  const claims = useContext(ClaimsContext).get(jobId);
  const recorded = Date.parse(recordedAt ?? '');
  // A turn's runs follow one another, so the last claim before the record is its own.
  const before = [...(claims ?? []), Date.parse(rowStart ?? '')].filter((at) => at <= recorded);
  if (before.length > 0) return Math.max(...before);
  return claims === null ? null : undefined;
}
