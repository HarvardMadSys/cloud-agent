// A conversation's trajectory steps, built turn by turn and kept between reads, so a streamed event
// builds only the turns whose events or row changed.

import { sameValue } from '@/lib/record';
import { isActiveJobState } from '../conversationJob';
import { runOutcomeOf } from './runOutcome';
import type { StoredEvent, TrajectoryStep, TurnContext } from './trajectorySteps';

type TurnInput = NonNullable<TurnContext['inputs']>[number];

/** Build a list of events' steps whole, as `buildTrajectoryStepsWhole` does. */
type BuildSteps = (events: StoredEvent[], context: TurnContext) => TrajectoryStep[];

export type ConversationStepsReader = (
  events: StoredEvent[],
  context: TurnContext,
) => TrajectoryStep[];

interface BuiltTurn {
  events: StoredEvent[];
  /** What the build read about the turn besides its events. */
  signature: string;
  steps: TrajectoryStep[];
}

interface Turn {
  jobId: string;
  turnNo: number;
  events: StoredEvent[];
  input?: TurnInput;
}

/** A turn known only by its prompt: queued, or copied by a fork. */
const NO_EVENTS: StoredEvent[] = [];

/**
 * `steps`, each as the object it was in `before` if it says the same. A running turn is built
 * whole for every streamed event, which changes one of its steps, and what a step's row reads and
 * draws is kept with the object.
 */
function keepUnchanged(before: TrajectoryStep[], steps: TrajectoryStep[]): TrajectoryStep[] {
  const held = new Map(before.map((step) => [step.key, step]));
  return steps.map((step) => {
    const known = held.get(step.key);
    return known && sameValue(known, step) ? known : step;
  });
}

/** The attempts a turn's events name, kept with the events they were read from. */
const attemptsOf = new WeakMap<StoredEvent[], number[]>();

function attempts(events: StoredEvent[]): number[] {
  let found = attemptsOf.get(events);
  if (!found) {
    found = [...new Set(events.map((event) => event.attempt_id))];
    attemptsOf.set(events, found);
  }
  return found;
}

/** What a turn's build reads about one attempt from its row: whether it runs, and how it ended. */
function attemptSignature(context: TurnContext, jobId: string, attempt: number): string {
  const active = context.isAttemptActive(jobId, attempt) ? 1 : 0;
  const replaced = context.attemptReplaced?.(jobId, attempt) ? 'replaced' : '';
  return `${active}${context.attemptOutcome?.(jobId, attempt) ?? replaced}`;
}

function jobOf(event: StoredEvent): string | undefined {
  return 'job_id' in event && typeof event.job_id === 'string' ? event.job_id : undefined;
}

/**
 * Read a conversation's steps the way `build` reads them whole. Each turn's steps depend only on
 * its own events, its own input and its attempts' state. When the events cannot be split that way
 * (a record that names no turn, or two turns read as one number) the conversation is read whole.
 */
export function createConversationStepsReader(build: BuildSteps): ConversationStepsReader {
  let built = new Map<string, BuiltTurn>();
  let grouped: { events: StoredEvent[]; groups: Map<string, StoredEvent[]> } | null = null;

  const group = (events: StoredEvent[]): Map<string, StoredEvent[]> | null => {
    const held = grouped;
    const extended =
      held !== null &&
      events.length >= held.events.length &&
      held.events.every((event, index) => events[index] === event);
    const groups = extended ? new Map(held.groups) : new Map<string, StoredEvent[]>();
    const touched = new Set<string>();
    for (const event of events.slice(extended ? held.events.length : 0)) {
      const jobId = jobOf(event);
      if (jobId === undefined) return null;
      // A group already read is copied once, so its earlier array stays as it was.
      const group = touched.has(jobId) ? groups.get(jobId) : [...(groups.get(jobId) ?? [])];
      group!.push(event);
      groups.set(jobId, group!);
      touched.add(jobId);
    }
    grouped = { events, groups };
    return groups;
  };

  return (events, context) => {
    const groups = group(events);
    const turns = groups && turnsOf(groups, context.inputs ?? []);
    if (!turns) {
      built = new Map();
      return build(events, context);
    }
    const next = new Map<string, BuiltTurn>();
    const steps: TrajectoryStep[] = [];
    for (const turn of turns) {
      const read = attempts(turn.events).map((attempt) =>
        attemptSignature(context, turn.jobId, attempt),
      );
      const input = turn.input;
      const signature = `${read.join(',')}\u0001${input ? `${input.at}\u0001${input.text}` : ''}`;
      let entry = built.get(turn.jobId);
      if (!entry || entry.events !== turn.events || entry.signature !== signature) {
        const steps = build(turn.events, {
          isAttemptActive: context.isAttemptActive,
          attemptOutcome: context.attemptOutcome,
          attemptReplaced: context.attemptReplaced,
          inputs: turn.input ? [turn.input] : [],
        });
        entry = {
          events: turn.events,
          signature,
          steps: entry ? keepUnchanged(entry.steps, steps) : steps,
        };
      }
      next.set(turn.jobId, entry);
      for (const step of entry.steps) steps.push(step);
    }
    built = next;
    return steps;
  };
}

/**
 * The conversation's turns in the order the whole build lists them, or null when a turn's steps
 * could not be listed on their own.
 */
function turnsOf(groups: Map<string, StoredEvent[]>, inputs: TurnInput[]): Turn[] | null {
  const turns = new Map<string, Turn>();
  const turnNoOf = (event: StoredEvent) => ('turn_no' in event ? event.turn_no : undefined);
  for (const [jobId, events] of groups) {
    const turnNo = turnNoOf(events[0]);
    if (turnNo === undefined || !events.every((event) => turnNoOf(event) === turnNo)) return null;
    turns.set(jobId, { jobId, turnNo, events });
  }
  for (const input of inputs) {
    const turn = turns.get(input.jobId);
    if (turn && turn.input) return null;
    if (turn && turn.turnNo !== input.turnNo) return null;
    if (turn) turn.input = input;
    else
      turns.set(input.jobId, {
        jobId: input.jobId,
        turnNo: input.turnNo,
        events: NO_EVENTS,
        input,
      });
  }
  const ordered = [...turns.values()].sort((left, right) => left.turnNo - right.turnNo);
  if (ordered.some((turn, index) => index > 0 && ordered[index - 1].turnNo === turn.turnNo)) {
    return null;
  }
  return ordered;
}

/**
 * The default context from thread job rows. A row that names no current attempt is between
 * attempts, so nothing is in flight there; only a row that omits the field leaves the question
 * open. A row's state is how the attempt it still names ended; an earlier attempt's end is not
 * recorded on it.
 */
export function turnContextFromJobs(
  jobs: Array<{
    id: string;
    state: string;
    cancel_requested?: boolean;
    current_attempt_id?: number | null;
    task_prompt?: string;
    turn_no: number;
    created_at?: string | null;
  }>,
): TurnContext {
  const byId = new Map(jobs.map((job) => [job.id, job]));
  const attemptReplaced = (jobId: string, attemptId: number): boolean => {
    const current = byId.get(jobId)?.current_attempt_id;
    return current !== undefined && current !== attemptId;
  };
  return {
    attemptReplaced,
    inputs: jobs.flatMap((job) => {
      if (typeof job.task_prompt !== 'string') return [];
      return [
        {
          jobId: job.id,
          turnNo: job.turn_no,
          text: job.task_prompt,
          at: job.created_at ?? null,
        },
      ];
    }),
    isAttemptActive: (jobId, attemptId) => {
      const job = byId.get(jobId);
      if (!job || !isActiveJobState(job.state)) return false;
      if (job.current_attempt_id === null) return false;
      if (job.current_attempt_id === undefined) return true;
      return job.current_attempt_id === attemptId;
    },
    attemptOutcome: (jobId, attemptId) => {
      const job = byId.get(jobId);
      return job && !attemptReplaced(jobId, attemptId) ? runOutcomeOf(job) : null;
    },
  };
}
