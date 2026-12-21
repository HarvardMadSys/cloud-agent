'use client';

// The time breakdown's numbers, for the overview's full card and its strip.
//
// They are the attempts `attemptTimings` reads, written by `attemptTotal`, so
// they say what the line under the composer says. One thing is added: while
// an attempt runs, Recorded execution counts its time up from the attempt's
// recorded start, read again every second, rather than leaving the attempt out
// until it ends. The start is the one the turn's own row carries
// (`started_at` of its newest attempt); a running turn whose row does not
// carry it is left out of the total, which then starts with "≥" as before.

import { useMemo, useState } from 'react';

import type { AgentJobApi } from '@/lib/api/agents';
import { useNow } from '@/lib/useNow';
import { isActiveJobState } from '../conversationJob';
import { useConversationAttempts } from '../job-detail/conversationMetrics';
import { attemptTotal, useAttemptTimings, type AttemptTiming } from './attemptTimings';

const NO_JOBS: AgentJobApi[] = [];

export interface TimeBreakdown {
  /** Each attempt, a running one with its time so far. */
  attempts: AttemptTiming[];
  /** The steps hold turns whose rows are not loaded, so every sum is a floor. */
  partial: boolean;
  /** Some attempt's tool time came from message timing. */
  approximate: boolean;
  /** Some attempt has no remainder: it is running, or its timing is missing. */
  incomplete: boolean;
  execution: string;
  tools: string;
  other: string;
  /** Recorded execution is counting up because an attempt is still running. */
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

/**
 * The current time while an attempt runs. `useNow` keeps the time of its last
 * tick, which is long past when an attempt starts running after the card was
 * drawn, so the clock is read again on the render where `live` turns on.
 */
function useLiveNow(live: boolean): number {
  const ticked = useNow(live);
  const [since, setSince] = useState<number | null>(() => (live ? Date.now() : null));
  if (live && since === null) setSince(Date.now());
  if (!live && since !== null) setSince(null);
  return Math.max(ticked, since ?? 0);
}

export function useTimeBreakdown(jobs: AgentJobApi[]): TimeBreakdown {
  // On a conversation page the line under the composer has read these turns'
  // timing already; reading it here too would send every request twice.
  const conversation = useConversationAttempts();
  const shared = conversation?.jobs === jobs ? conversation : null;
  const own = useAttemptTimings(shared ? NO_JOBS : jobs);
  const recorded = shared ? shared.attempts : own;
  const partial = shared?.partial ?? false;
  const starts = useMemo(() => runningStarts(jobs), [jobs]);
  const live = recorded.some((attempt) => attempt.durationMs === null && starts.has(attempt.key));
  const now = useLiveNow(live);
  const attempts = live ? withRunning(recorded, starts, now) : recorded;
  return {
    attempts,
    partial,
    approximate: attempts.some((attempt) => attempt.approximate),
    incomplete: attempts.some((attempt) => attempt.otherMs === null),
    execution: attemptTotal(attempts, 'durationMs', partial),
    tools: attemptTotal(attempts, 'toolsMs', partial),
    other: attemptTotal(attempts, 'otherMs', partial),
    live,
  };
}
