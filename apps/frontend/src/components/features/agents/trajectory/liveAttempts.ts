'use client';

// A running attempt's elapsed time, counted up each second. The line under the
// composer and the trajectory's Elapsed both sum the attempts with
// `attemptTotal`. A running attempt has no duration of its own yet, so both
// give it the whole seconds since the start its turn's row records
// (`started_at` of its newest attempt).
// On a conversation page the two read one result of this hook, from
// `ConversationMetricsProvider`, so they show the same second together. A
// running turn whose row does not carry the start is left out of the total,
// and the total's tooltip says that something is left out.

import { useMemo } from 'react';

import type { AgentJobApi } from '@/lib/api/agents';
import { useNow } from '@/lib/useNow';
import { isActiveJobState } from '../conversationJob';
import type { AttemptTiming } from './attemptTimings';

export interface LiveAttempts {
  /** Each attempt, a running one with its time so far. */
  attempts: AttemptTiming[];
  /** Some attempt is running, so the sums count up each second. */
  live: boolean;
}

/** When each running attempt started, by the attempt's key, from the turn rows that say. */
function runningStarts(jobs: AgentJobApi[]): Map<string, number> {
  const starts = new Map<string, number>();
  for (const job of jobs) {
    const attemptId = job.telemetry_attempt_id;
    if (!isActiveJobState(job.state) || job.finished_at || !job.started_at) continue;
    // The row's start belongs to its newest attempt, which must be the running one.
    if (attemptId == null || attemptId !== job.current_attempt_id) continue;
    const at = Date.parse(job.started_at);
    if (Number.isFinite(at)) starts.set(`${job.id}:${attemptId}`, at);
  }
  return starts;
}

/** The attempts, each running one given its whole seconds since it started. */
function withRunning(
  attempts: AttemptTiming[],
  starts: Map<string, number>,
  now: number,
): AttemptTiming[] {
  return attempts.map((attempt) => {
    const start = starts.get(attempt.key);
    if (start === undefined || attempt.durationMs !== null) return attempt;
    return { ...attempt, durationMs: Math.max(0, Math.floor((now - start) / 1000) * 1000) };
  });
}

/** `recorded`, the attempts of `jobs`, with each running one counting up from its start. */
export function useLiveAttempts(jobs: AgentJobApi[], recorded: AttemptTiming[]): LiveAttempts {
  const starts = useMemo(() => runningStarts(jobs), [jobs]);
  const live = recorded.some((attempt) => attempt.durationMs === null && starts.has(attempt.key));
  const now = useNow(live);
  const attempts = useMemo(
    () => (live ? withRunning(recorded, starts, now) : recorded),
    [live, recorded, starts, now],
  );
  return { attempts, live };
}
