'use client';

// What the status line on the composer says about the whole conversation. Each figure comes from
// the function the Trajectory tab uses for it, so the two never disagree. Tool calls, not steps:
// how many steps messages and reasoning make depends on the runtime. The calls are those of every
// turn, the attempts only those of the turn rows the page has loaded.

import { createContext, useCallback, useContext, useMemo, useState, type ReactNode } from 'react';
import type { AgentJobApi } from '@/lib/api/agents';
import type { Trajectory } from '@/lib/api/agents/spans';
import { unshared, useShared, useSharedValue, type Shared } from '@/lib/sharedValue';
import { SteerSteps } from '../steerStep';
import { attemptTimings, attemptTotal, leavesOutRuns } from '../trajectory/attemptTimings';
import { ConversationAttempts } from '../trajectory/conversationAttempts';
import { useLiveAttempts } from '../trajectory/liveAttempts';
import { createSteerReader } from '../trajectory/steerReader';

export interface ConversationMetrics {
  /** Every attempt's elapsed time summed; null before any has one. */
  elapsed: string | null;
  /** The sum leaves out a turn that is not loaded, or an attempt with no time. */
  leftOut: boolean;
  /** The tool calls the trajectory lists. */
  toolCalls: number;
}

const Metrics = createContext<Shared<ConversationMetrics | null>>(unshared(null));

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
  children,
}: {
  jobs: AgentJobApi[];
  trajectory: Trajectory;
  children: ReactNode;
}) {
  const recorded = useMemo(() => attemptTimings(jobs, trajectory), [jobs, trajectory]);
  // Read again each second while an attempt runs, and with each record: only what shows a figure
  // draws again (`Shared`).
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
  const [readSteer] = useState(createSteerReader);
  const stepOfSteer = useCallback(
    (spanId: string) => readSteer(trajectory, jobs, spanId),
    [readSteer, trajectory, jobs],
  );
  const sharedMetrics = useShared(value);
  const sharedAttempts = useShared(timing);
  const sharedSteers = useShared(stepOfSteer);
  return (
    <ConversationAttempts.Provider value={sharedAttempts}>
      <Metrics.Provider value={sharedMetrics}>
        <SteerSteps.Provider value={sharedSteers}>{children}</SteerSteps.Provider>
      </Metrics.Provider>
    </ConversationAttempts.Provider>
  );
}

/** Null outside a conversation page. */
export function useConversationMetrics(): ConversationMetrics | null {
  return useSharedValue(useContext(Metrics));
}
