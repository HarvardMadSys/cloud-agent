'use client';

// What the line under the composer says about the whole conversation: how long
// its turns ran, and how many tool calls the trajectory lists. Each comes from
// the function the Trajectory tab uses for the same number, so the two tabs
// never disagree:
//
// - the elapsed time is every attempt's time from its start to its end, summed
//   and written by `attemptTotal`, as the trajectory's time breakdown writes
//   "Elapsed". A running attempt counts up each second from the
//   start its turn's row records (`liveAttempts`). The trajectory's breakdown
//   reads the same attempts from here instead of loading and counting them
//   again, so the two show the same second;
// - the tool calls are the steps of the trajectory's own projection
//   (`executionSteps`) that start from a tool call's record. The Tools lane
//   also holds Codex's diff records and results whose call was not stored, so
//   its count can be higher.
//
// Tool calls, not steps: every runtime records one call record per tool call,
// while how many steps its messages and reasoning make depends on whether the
// runtime records a message's identity (one step per message) or not (one per
// record). A turn's own line counts the same call records (`TurnFooter`).
//
// The steps cover every turn, since the page reads the whole conversation's
// events, but the attempts cover only the turn rows the page has loaded (one
// history page, and the current turn). While the steps hold a turn whose row
// is not loaded, the elapsed time's tooltip says that turns are left out.
//
// Everything else (tokens, cache hits, output speed, where the time went) is
// in the Context tab, which the line opens.
//
// The same count also gives Chat the step each message sent into a running
// turn arrived during, which its bubble shows as the Trajectory's row does.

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
  /** The sum leaves out a turn that is not loaded, or an attempt with no time. */
  leftOut: boolean;
  /** The tool calls the trajectory lists; null until counted. */
  toolCalls: number | null;
}

/** The attempts the elapsed time sums, for the trajectory's time breakdown to show as well. */
interface ConversationAttempts {
  /** The turn rows the attempts were read for. */
  jobs: AgentJobApi[];
  /** Each attempt, a running one with its time so far. */
  attempts: AttemptTiming[];
  /** The trajectory holds steps of turns whose rows are not loaded, so every sum is a floor. */
  partial: boolean;
  /** Some attempt is running, and the elapsed time counts up each second. */
  live: boolean;
}

/** The messages sent into running turns that a count of the steps read. */
interface SteerCount {
  /** Each one, by its record's id: the step it arrived during. */
  byEvent: ReadonlyMap<number, number | null>;
  /** The newest record id among the steps counted: a later steer was not read yet. */
  newest: number;
}

/** Before the first count: no steer is read yet. */
const NOT_COUNTED: SteerCount = { byEvent: new Map(), newest: -Infinity };

const Metrics = createContext<ConversationMetrics | null>(null);
const Attempts = createContext<ConversationAttempts | null>(null);
/** Null outside a conversation page, where nothing counts the steps. */
const SteerSteps = createContext<SteerCount | null>(null);

/** What a count of the trajectory's steps found. */
interface StepTally {
  /** The steps the trajectory lists. */
  count: number;
  /** Of those, the tool calls. */
  tools: number;
  /** The turns (job ids) the projection holds steps of, runtime records included. */
  turns: ReadonlySet<string>;
  /** The messages sent into running turns, and the newest record the count read. */
  steers: SteerCount;
}

/** A step that carries a tool call: one per call record, as a turn's own line counts them. */
function isToolCall(step: TrajectoryStep): boolean {
  return step.kind === 'tool' && step.sourceEvents[0]?.event_type === 'tool_use';
}

function tallySteps(steps: TrajectoryStep[]): StepTally {
  const listed = executionSteps(steps);
  return {
    count: listed.length,
    tools: listed.filter(isToolCall).length,
    turns: new Set(steps.map((step) => step.jobId)),
    steers: {
      // Keyed by record id alone: record ids are unique across every job and turn.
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
  const recorded = useAttemptTimings(jobs);
  // Read again each second while an attempt runs. Only the components that
  // read these contexts draw again: `children` is the same element.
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
        <SteerSteps.Provider value={tally?.steers ?? NOT_COUNTED}>{children}</SteerSteps.Provider>
      </Metrics.Provider>
    </Attempts.Provider>
  );
}

/** The conversation's elapsed time and tool-call count, or null outside a conversation page. */
export function useConversationMetrics(): ConversationMetrics | null {
  return useContext(Metrics);
}

/** The attempts behind the elapsed time, or null outside a conversation page. */
export function useConversationAttempts(): ConversationAttempts | null {
  return useContext(Attempts);
}

/**
 * The step a message sent into a running turn arrived during, by its record's
 * id. Undefined while the steps have not been counted since the record
 * arrived, which a running turn's throttled count can take up to
 * `STEP_COUNT_WINDOW_MS`. Null when the agent had taken no step before it, and
 * when no count will say: outside a conversation page, or a record the count
 * read that is no steer.
 */
export function useSteerStep(eventId: number | undefined): number | null | undefined {
  const count = useContext(SteerSteps);
  if (count === null || eventId === undefined) return null;
  const step = count.byEvent.get(eventId);
  if (step !== undefined) return step;
  return eventId > count.newest ? undefined : null;
}
