// Where each step sits on the recorded clock, for the overview's time projection. A call is drawn
// from its start to its result. What the model did before it began to write is not told here, so an
// answer is drawn from the last thing before it in its attempt to its own end. Both ends are the
// times at which the agent's output was read, so the width is approximate.

import { callDuration, endOf, type ToldSpan } from '@/lib/trajectory/spans';
import type { TrajectoryStep } from './trajectorySteps';

export interface StepClock {
  /** Null when the step has no time. */
  start: number | null;
  /** How far the step reaches past `start`; zero for an instant. */
  width: number;
  /** The duration the width stands for, when one is known. */
  durationMs: number | null;
  /** Both ends are the times at which the output around the work was read. */
  approximate: boolean;
  /** The start or the end is not known, so the width is a lower bound. */
  floor: boolean;
}

interface Moment {
  at: number;
  key: string;
}

/** When a span began, and when it ended or returned. */
function momentsOf(span: ToldSpan): number[] {
  const end =
    span.kind === 'tool' ? endOf({ ...span, duration_ms: callDuration(span) }) : endOf(span);
  return [span.started_at, end].flatMap((at) => (at === null ? [] : [Date.parse(at)]));
}

/** Each moment of the steps, by attempt, the oldest first. */
export function momentsByAttempt(steps: readonly TrajectoryStep[]): Map<number, Moment[]> {
  const byAttempt = new Map<number, Moment[]>();
  for (const step of steps) {
    // A setup's stages have steps of their own.
    if (step.setup) continue;
    const moments = byAttempt.get(step.attemptId) ?? [];
    for (const at of step.spans.flatMap(momentsOf)) moments.push({ at, key: step.key });
    byAttempt.set(step.attemptId, moments);
  }
  for (const moments of byAttempt.values()) moments.sort((left, right) => left.at - right.at);
  return byAttempt;
}

/** The latest moment at or before `at` of a step other than `key`. */
function momentBefore(moments: readonly Moment[], at: number, key: string): number | null {
  let low = 0;
  let high = moments.length;
  while (low < high) {
    const middle = (low + high) >> 1;
    if (moments[middle].at <= at) low = middle + 1;
    else high = middle;
  }
  // Its own moments may stand there too, and those of an answer are few.
  while (low > 0 && moments[low - 1].key === key) low -= 1;
  return low > 0 ? moments[low - 1].at : null;
}

function answerClock(step: TrajectoryStep, moments: Map<number, Moment[]>): StepClock | null {
  // An answer that waits for its calls ends with what it wrote.
  const written = step.spans.length > 1 ? step.spans.slice(1) : step.spans;
  const times = written.flatMap(momentsOf);
  if (times.length === 0) return null;
  const first = Math.min(...times);
  const last = Math.max(...times);
  const before = momentBefore(moments.get(step.attemptId) ?? [], first, step.key);
  const start = before ?? first;
  return {
    start,
    width: last - start,
    durationMs: before === null && last === first ? null : last - start,
    approximate: true,
    floor: before === null || step.status === 'waiting',
  };
}

function ownClock({ at, timing }: TrajectoryStep): StepClock {
  const { durationMs } = timing;
  return {
    start: at === null ? null : Date.parse(at),
    width: durationMs ?? 0,
    durationMs,
    approximate: false,
    floor: false,
  };
}

/** `moments` is `momentsByAttempt` of the same steps. */
export function stepClock(step: TrajectoryStep, moments: Map<number, Moment[]>): StepClock {
  return (step.kind === 'assistant' && answerClock(step, moments)) || ownClock(step);
}
