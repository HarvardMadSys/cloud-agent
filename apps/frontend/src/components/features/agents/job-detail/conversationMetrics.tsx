'use client';

// What the line under the composer says about the whole conversation: how long
// its turns ran, and how many steps the trajectory lists. Each comes from the
// function the Trajectory tab uses for the same number, so the two tabs never
// disagree:
//
// - the elapsed time is every attempt's time from its start to its end, summed
//   and written by `attemptTotal`, as the trajectory's time breakdown writes
//   "Recorded execution". The trajectory's breakdown reads the same attempts
//   from here instead of loading them again;
// - the steps are `executionSteps` of the trajectory's own projection, as the
//   trajectory's overview counts them.
//
// The steps cover every turn, since the page reads the whole conversation's
// events, but the attempts cover only the turn rows the page has loaded (one
// history page, and the current turn). While the steps hold a turn whose row
// is not loaded, the elapsed time is written as a floor, with "≥".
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
import { attemptTotal, useAttemptTimings, type AttemptTiming } from '../trajectory/attemptTimings';
import type { TrajectoryStep } from '../trajectory/trajectorySteps';
import { executionSteps } from '../trajectory/trajectoryStepText';
import type { AgentJob } from '../types';

/**
 * The longest a running turn's step count waits to catch up with its events.
 *
 * Counting builds the trajectory's projection of the running turn again, which
 * is what the Trajectory tab does only while it is open. Once a window is
 * cheap; once an event is not, for a turn that streams many. While the page
 * has built the projection anyway (the Trajectory tab, or a step open in the
 * inspector), the count follows each event, as the trajectory's own does.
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

/** The attempts the elapsed time sums, for the trajectory's time breakdown to show as well. */
export interface ConversationAttempts {
  /** The turn rows the attempts were read for. */
  jobs: AgentJobApi[];
  attempts: AttemptTiming[];
  /** The trajectory holds steps of turns whose rows are not loaded, so every sum is a floor. */
  partial: boolean;
}

const Metrics = createContext<ConversationMetrics | null>(null);
const Attempts = createContext<ConversationAttempts | null>(null);

/** What a count of the trajectory's steps found. */
export interface StepTally {
  /** The steps the trajectory lists. */
  count: number;
  /** The turns (job ids) the projection holds steps of, runtime records included. */
  turns: ReadonlySet<string>;
}

function tallySteps(steps: TrajectoryStep[]): StepTally {
  return {
    count: executionSteps(steps).length,
    turns: new Set(steps.map((step) => step.jobId)),
  };
}

/**
 * The number of steps `getSteps` lists, and the turns they belong to.
 *
 * Steps the page has already built (`built`) are counted as they change, so
 * the count never trails the trajectory's own. Otherwise the count runs off
 * the render path: a settled conversation is counted at once whenever its
 * steps change. While a turn runs, a throttle (not a debounce) counts at most
 * once a window, so a steady flow of events is counted once a window instead
 * of being put off by each one; the turn's end counts at once.
 */
export function useStepCount(
  getSteps: () => TrajectoryStep[],
  live: boolean,
  built: TrajectoryStep[] | null = null,
): StepTally | null {
  const [tally, setTally] = useState<StepTally | null>(null);
  const latest = useRef(getSteps);
  latest.current = getSteps;
  const pending = useRef<{ timer: ReturnType<typeof setTimeout>; live: boolean } | null>(null);
  const lastCount = useRef(-Infinity);
  const current = useMemo(() => (built ? tallySteps(built) : null), [built]);

  useEffect(() => {
    if (current) {
      // Held as the deferred count too, so closing the trajectory keeps it.
      if (pending.current) clearTimeout(pending.current.timer);
      pending.current = null;
      lastCount.current = Date.now();
      setTally(current);
      return;
    }
    // A count already due while the turn runs reads the newest steps when it fires.
    if (pending.current?.live && live) return;
    if (pending.current) clearTimeout(pending.current.timer);
    const wait = live
      ? Math.max(STEP_COUNT_SETTLE_MS, lastCount.current + STEP_COUNT_WINDOW_MS - Date.now())
      : 0;
    const timer = setTimeout(() => {
      pending.current = null;
      lastCount.current = Date.now();
      setTally(tallySteps(latest.current()));
    }, wait);
    pending.current = { timer, live };
  }, [getSteps, live, current]);

  useEffect(
    () => () => {
      if (pending.current) clearTimeout(pending.current.timer);
      pending.current = null;
    },
    [],
  );
  return current ?? tally;
}

/** Whether the steps hold a turn that is not among the loaded turn rows. */
function holdsUnloadedTurn(tally: StepTally | null, jobs: AgentJobApi[]): boolean {
  if (!tally) return false;
  const loaded = new Set(jobs.map((job) => job.id));
  // A job-scoped read labels no turn; its steps belong to the one turn shown.
  return [...tally.turns].some((turn) => Boolean(turn) && !loaded.has(turn));
}

export function ConversationMetricsProvider({
  job,
  jobs,
  getSteps,
  builtSteps = null,
  children,
}: {
  job: Pick<AgentJob, 'state' | 'conversationState'>;
  /** The conversation's turn rows. */
  jobs: AgentJobApi[];
  /** The trajectory's steps, built when asked (see `useJobDetailPanels`). */
  getSteps: () => TrajectoryStep[];
  /** The same steps while the page has built them, or null. */
  builtSteps?: TrajectoryStep[] | null;
  children: ReactNode;
}) {
  const live = isActiveJobState(job.state) || isActiveConversationState(job.conversationState);
  const attempts = useAttemptTimings(jobs);
  const tally = useStepCount(getSteps, live, builtSteps);
  const partial = useMemo(() => holdsUnloadedTurn(tally, jobs), [tally, jobs]);
  const total = attemptTotal(attempts, 'durationMs', partial);
  const elapsed = total === '—' ? null : total;
  const steps = tally?.count ?? null;
  const value = useMemo(() => ({ elapsed, steps }), [elapsed, steps]);
  const timing = useMemo(() => ({ jobs, attempts, partial }), [jobs, attempts, partial]);
  return (
    <Attempts.Provider value={timing}>
      <Metrics.Provider value={value}>{children}</Metrics.Provider>
    </Attempts.Provider>
  );
}

/** The conversation's elapsed time and step count, or null outside a conversation page. */
export function useConversationMetrics(): ConversationMetrics | null {
  return useContext(Metrics);
}

/** The attempts behind the elapsed time, or null outside a conversation page. */
export function useConversationAttempts(): ConversationAttempts | null {
  return useContext(Attempts);
}
