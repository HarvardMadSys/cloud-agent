'use client';

// What the status line on the composer says about the whole conversation. Each figure comes from
// the function the Trajectory tab uses for it, so the two never disagree. Tool calls, not steps:
// how many steps messages and reasoning make depends on the runtime. The steps cover every turn,
// the attempts only the turn rows the page has loaded.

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
import {
  attemptTotal,
  leavesOutRuns,
  useAttemptTimings,
  type AttemptTiming,
} from '../trajectory/attemptTimings';
import { useLiveAttempts } from '../trajectory/liveAttempts';
import type { TrajectoryStep } from '../trajectory/trajectorySteps';
import { executionSteps } from '../trajectory/trajectoryStepText';
import type { AgentJob } from '../types';
import { AttemptNumbersProvider } from './attemptNumbers';
import { ClaimsProvider } from './claimedAt';

/**
 * The longest a running turn's step count waits to catch up: counting builds the trajectory's
 * projection of that turn again, too costly for each event.
 */
export const STEP_COUNT_WINDOW_MS = 15_000;
/** A count follows the event that asked for it by at least this, to see the rest of its burst. */
export const STEP_COUNT_SETTLE_MS = 2_000;

export interface ConversationMetrics {
  /** Every attempt's elapsed time summed; null before any has one. */
  elapsed: string | null;
  /** The sum leaves out a turn that is not loaded, or an attempt with no time. */
  leftOut: boolean;
  /** The tool calls the trajectory lists; null until counted. */
  toolCalls: number | null;
}

/** The attempts the elapsed time sums, shared with the trajectory's time breakdown. */
interface ConversationAttempts {
  /** The turn rows the attempts were read for. */
  jobs: AgentJobApi[];
  /** Each attempt, a running one with its time so far. */
  attempts: AttemptTiming[];
  /** The trajectory holds steps of turns whose rows are not loaded, so every sum is a floor. */
  partial: boolean;
  live: boolean;
}

/** The messages sent into running turns that a count of the steps read. */
interface SteerCount {
  /** By its record's id: the step it arrived during. */
  byEvent: ReadonlyMap<number, number | null>;
  /** The newest record id among the steps counted: a later steer was not read yet. */
  newest: number;
}

const NOT_COUNTED: SteerCount = { byEvent: new Map(), newest: -Infinity };

const Metrics = createContext<ConversationMetrics | null>(null);
const Attempts = createContext<ConversationAttempts | null>(null);
/** Null outside a conversation page, where nothing counts the steps. */
const SteerSteps = createContext<SteerCount | null>(null);

interface StepTally {
  tools: number;
  /** The turns (job ids) the projection holds steps of, runtime records included. */
  turns: ReadonlySet<string>;
  steers: SteerCount;
}

/** One per call record, as a turn's own line counts them. */
function isToolCall(step: TrajectoryStep): boolean {
  return step.kind === 'tool' && step.sourceEvents[0]?.event_type === 'tool_use';
}

function tallySteps(steps: TrajectoryStep[]): StepTally {
  const listed = executionSteps(steps);
  return {
    tools: listed.filter(isToolCall).length,
    turns: new Set(steps.map((step) => step.jobId)),
    steers: {
      byEvent: new Map(
        listed.flatMap((step) =>
          step.steer ? [[step.anchorEventId, step.steer.duringStep] as const] : [],
        ),
      ),
      newest: steps.reduce((newest, step) => Math.max(newest, step.anchorEventId), -Infinity),
    },
  };
}

/**
 * A count of the steps `getSteps` lists. Steps the page has already built (`built`) are counted as
 * they change. Otherwise the count runs off the render path: at once for a settled conversation,
 * and while a turn runs at most once a window (a throttle, not a debounce, so a steady flow of
 * events cannot put it off).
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
  jobs: AgentJobApi[];
  /** The trajectory's steps, built when asked. */
  getSteps: () => TrajectoryStep[];
  /** The same steps while the page has built them, or null. */
  builtSteps?: TrajectoryStep[] | null;
  children: ReactNode;
}) {
  const live = isActiveJobState(job.state) || isActiveConversationState(job.conversationState);
  const recorded = useAttemptTimings(jobs);
  // Read again each second while an attempt runs; only the readers of these contexts draw again.
  const { attempts, live: counting } = useLiveAttempts(jobs, recorded);
  const tally = useStepCount(getSteps, live, builtSteps);
  const partial = useMemo(() => holdsUnloadedTurn(tally, jobs), [tally, jobs]);
  const total = attemptTotal(attempts, 'durationMs');
  const leftOut = leavesOutRuns(attempts, 'durationMs', partial);
  const elapsed = total === '—' ? null : total;
  const toolCalls = tally?.tools ?? null;
  const value = useMemo(() => ({ elapsed, leftOut, toolCalls }), [elapsed, leftOut, toolCalls]);
  const timing = useMemo(
    () => ({ jobs, attempts, partial, live: counting }),
    [jobs, attempts, partial, counting],
  );
  return (
    <Attempts.Provider value={timing}>
      <Metrics.Provider value={value}>
        <SteerSteps.Provider value={tally?.steers ?? NOT_COUNTED}>
          <ClaimsProvider jobs={jobs} attempts={recorded}>
            <AttemptNumbersProvider attempts={recorded}>{children}</AttemptNumbersProvider>
          </ClaimsProvider>
        </SteerSteps.Provider>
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
 * The step a message sent into a running turn arrived during, by its record's id. Undefined while
 * the steps have not been counted since the record arrived; null when the agent had taken no step
 * before it, or no count will say.
 */
export function useSteerStep(eventId: number | undefined): number | null | undefined {
  const count = useContext(SteerSteps);
  if (count === null || eventId === undefined) return null;
  const step = count.byEvent.get(eventId);
  if (step !== undefined) return step;
  return eventId > count.newest ? undefined : null;
}
