'use client';

// What the line under the composer says about the whole conversation: how long
// its turns ran, and how many steps the trajectory lists. Each comes from the
// function the Trajectory tab uses for the same number, so the two tabs never
// disagree:
//
// - the elapsed time is every attempt's time from its start to its end, summed
//   and written by `attemptTotal`, as the trajectory's time breakdown writes
//   "Recorded execution";
// - the steps are `executionSteps` of the trajectory's own projection, as the
//   trajectory's overview counts them.
//
// Everything else (tokens, cache hits, output speed, where the time went) is
// in the Context tab, which the line opens.

import {
  createContext,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import type { AgentJobApi } from '@/lib/api/agents';
import { isActiveConversationState, isActiveJobState } from '../conversationJob';
import { attemptTotal, useAttemptTimings } from '../trajectory/attemptTimings';
import type { TrajectoryStep } from '../trajectory/trajectorySteps';
import { executionSteps } from '../trajectory/trajectoryStepText';
import type { AgentJob } from '../types';

/**
 * The longest a running turn's step count waits to catch up with its events.
 *
 * Counting builds the trajectory's projection of the running turn again, which
 * is what the Trajectory tab does only while it is open. Once a window is
 * cheap; once an event is not, for a turn that streams many.
 */
export const STEP_COUNT_WINDOW_MS = 15_000;
/** A count follows the event that asked for it by at least this, to see the rest of its burst. */
export const STEP_COUNT_SETTLE_MS = 2_000;

export interface ConversationMetrics {
  /** Every attempt's elapsed time summed, as the trajectory writes it; null before any has one. */
  elapsed: string | null;
  /** The steps the trajectory lists; null until counted. */
  steps: number | null;
}

const Metrics = createContext<ConversationMetrics | null>(null);

/**
 * The number of steps `getSteps` lists, counted off the render path.
 *
 * A settled conversation is counted at once whenever its steps change. While a
 * turn runs, a throttle (not a debounce) counts at most once a window, so a
 * steady flow of events is counted once a window instead of being put off by
 * each one; the turn's end counts at once.
 */
export function useStepCount(getSteps: () => TrajectoryStep[], live: boolean): number | null {
  const [count, setCount] = useState<number | null>(null);
  const latest = useRef(getSteps);
  latest.current = getSteps;
  const pending = useRef<{ timer: ReturnType<typeof setTimeout>; live: boolean } | null>(null);
  const lastCount = useRef(-Infinity);

  useEffect(() => {
    // A count already due while the turn runs reads the newest steps when it fires.
    if (pending.current?.live && live) return;
    if (pending.current) clearTimeout(pending.current.timer);
    const wait = live
      ? Math.max(STEP_COUNT_SETTLE_MS, lastCount.current + STEP_COUNT_WINDOW_MS - Date.now())
      : 0;
    const timer = setTimeout(() => {
      pending.current = null;
      lastCount.current = Date.now();
      setCount(executionSteps(latest.current()).length);
    }, wait);
    pending.current = { timer, live };
  }, [getSteps, live]);

  useEffect(
    () => () => {
      if (pending.current) clearTimeout(pending.current.timer);
      pending.current = null;
    },
    [],
  );
  return count;
}

export function ConversationMetricsProvider({
  job,
  jobs,
  getSteps,
  children,
}: {
  job: Pick<AgentJob, 'state' | 'conversationState'>;
  /** The conversation's turn rows. */
  jobs: AgentJobApi[];
  /** The trajectory's steps, built when asked (see `useJobDetailPanels`). */
  getSteps: () => TrajectoryStep[];
  children: ReactNode;
}) {
  const live = isActiveJobState(job.state) || isActiveConversationState(job.conversationState);
  const attempts = useAttemptTimings(jobs);
  const steps = useStepCount(getSteps, live);
  const total = attemptTotal(attempts, 'durationMs');
  const elapsed = total === '—' ? null : total;
  const value = useMemo(() => ({ elapsed, steps }), [elapsed, steps]);
  return <Metrics.Provider value={value}>{children}</Metrics.Provider>;
}

/** The conversation's elapsed time and step count, or null outside a conversation page. */
export function useConversationMetrics(): ConversationMetrics | null {
  return useContext(Metrics);
}
