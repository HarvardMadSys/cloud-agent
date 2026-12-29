'use client';

// What the status line on the composer says about the whole conversation. Each figure comes from
// the function the Trajectory tab uses for it, so the two never disagree. Tool calls, not steps:
// how many steps messages and reasoning make depends on the runtime. The calls are those of every
// turn, the attempts only those of the turn rows the page has loaded.

import { createContext, useContext, useMemo, type ReactNode } from 'react';
import type { AgentJobApi } from '@/lib/api/agents';
import type { Trajectory } from '@/lib/trajectory/trajectory';
import {
  attemptTimings,
  attemptTotal,
  leavesOutRuns,
  type AttemptTiming,
} from '../trajectory/attemptTimings';
import { useLiveAttempts } from '../trajectory/liveAttempts';
import type { TrajectoryStep } from '../trajectory/trajectorySteps';

export interface ConversationMetrics {
  /** Every attempt's elapsed time summed; null before any has one. */
  elapsed: string | null;
  /** The sum leaves out a turn that is not loaded, or an attempt with no time. */
  leftOut: boolean;
  /** The tool calls the trajectory lists. */
  toolCalls: number;
}

/** The attempts the elapsed time sums, shared with the trajectory's time breakdown. */
interface ConversationAttempts {
  /** The turn rows the attempts are of. */
  jobs: AgentJobApi[];
  /** Each attempt, a running one with its time so far. */
  attempts: AttemptTiming[];
  /** The trajectory holds turns whose rows are not loaded, so every sum is a floor. */
  partial: boolean;
  live: boolean;
}

const Metrics = createContext<ConversationMetrics | null>(null);
const Attempts = createContext<ConversationAttempts | null>(null);
/** Reads the trajectory's steps when asked. Null outside a conversation page. */
const Steps = createContext<(() => TrajectoryStep[]) | null>(null);

function countToolCalls(trajectory: Trajectory): number {
  let calls = 0;
  for (const { spans } of [...trajectory.values()].flat()) {
    for (const { kind } of spans) if (kind === 'tool') calls += 1;
  }
  return calls;
}

function holdsUnloadedTurn(trajectory: Trajectory, jobs: AgentJobApi[]): boolean {
  const loaded = new Set(jobs.map((job) => job.id));
  return [...trajectory.keys()].some((turn) => !loaded.has(turn));
}

export function ConversationMetricsProvider({
  jobs,
  trajectory,
  getSteps,
  children,
}: {
  jobs: AgentJobApi[];
  trajectory: Trajectory;
  /** The trajectory's steps, built when asked. */
  getSteps: () => TrajectoryStep[];
  children: ReactNode;
}) {
  const recorded = useMemo(() => attemptTimings(jobs, trajectory), [jobs, trajectory]);
  // Read again each second while an attempt runs; only the readers of these contexts draw again.
  const { attempts, live } = useLiveAttempts(jobs, recorded);
  const toolCalls = useMemo(() => countToolCalls(trajectory), [trajectory]);
  const partial = useMemo(() => holdsUnloadedTurn(trajectory, jobs), [trajectory, jobs]);
  const total = attemptTotal(attempts, 'durationMs');
  const leftOut = leavesOutRuns(attempts, 'durationMs', partial);
  const elapsed = total === '—' ? null : total;
  const value = useMemo(() => ({ elapsed, leftOut, toolCalls }), [elapsed, leftOut, toolCalls]);
  const timing = useMemo(
    () => ({ jobs, attempts, partial, live }),
    [jobs, attempts, partial, live],
  );
  return (
    <Attempts.Provider value={timing}>
      <Metrics.Provider value={value}>
        <Steps.Provider value={getSteps}>{children}</Steps.Provider>
      </Metrics.Provider>
    </Attempts.Provider>
  );
}

/** Null outside a conversation page. */
export function useConversationMetrics(): ConversationMetrics | null {
  return useContext(Metrics);
}

/** Null outside a conversation page. */
export function useConversationAttempts(): ConversationAttempts | null {
  return useContext(Attempts);
}

/**
 * The step a message sent into a running turn arrived during, by the row's `spanId`. Null when the
 * agent had taken no step before it, or no steps are read here.
 */
export function useSteerStep(spanId: string | undefined): number | null {
  const getSteps = useContext(Steps);
  return useMemo(
    () => getSteps?.().find(({ key }) => key === spanId)?.steer?.duringStep ?? null,
    [getSteps, spanId],
  );
}
