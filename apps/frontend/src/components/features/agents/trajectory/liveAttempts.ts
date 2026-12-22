'use client';

// A running attempt's elapsed time, counted up each second from the start its turn's row records. A
// running turn whose row does not carry the start is left out of the total.

import { useMemo } from 'react';

import type { AgentJobApi } from '@/lib/api/agents';
import { useNow } from '@/lib/useNow';
import { isActiveJobState } from '../conversationJob';
import type { AttemptTiming } from './attemptTimings';

interface LiveAttempts {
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
