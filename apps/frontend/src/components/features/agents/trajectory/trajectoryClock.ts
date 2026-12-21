// Where each step sits on the recorded clock, for the overview's time projection.
//
// A tool call is drawn from its call record to its result record, as its own
// timing says. A model request has no record of its own: the platform stores
// what the model sent back, each block once it is complete, and nothing when
// the request left. So a model step is drawn from the last record its attempt
// stored before the step's first record (what the model was answering) to the
// step's last output record. Both ends are receipt times, so the width is
// approximate (≈) and includes the harness's time between records, as the
// time breakdown's "Other work" does. The platform records no first token, so
// none is marked.
//
// A model step with no earlier record in its attempt has no recorded start,
// and one still being written has no recorded end: either width is a floor
// (≥). Nothing here invents a time; a step whose records carry none has no
// start on the clock.

import type { StoredEvent, TrajectoryStep } from './trajectorySteps';
import { scopeOf } from './trajectoryStepIdentity';

/** A step's place on the recorded clock, in epoch milliseconds. */
export interface StepClock {
  /** Null when no record of the step carries a time. */
  start: number | null;
  /** How far the step reaches past `start`; zero for an instant. */
  width: number;
  /** The duration the width stands for, when one is known. */
  durationMs: number | null;
  /** Both ends are receipt times of the records around the work. */
  approximate: boolean;
  /** The start or the end is not recorded, so the width is a lower bound. */
  floor: boolean;
}

interface Received {
  at: number;
  key: string;
}

function receivedAt(event: StoredEvent): number | null {
  if (!event.created_at) return null;
  const parsed = Date.parse(event.created_at);
  return Number.isFinite(parsed) ? parsed : null;
}

/** Every stored record's receipt time, per attempt, oldest first, with its step. */
export function recordsByAttempt(steps: TrajectoryStep[]): Map<string, Received[]> {
  const byAttempt = new Map<string, Received[]>();
  for (const step of steps) {
    for (const event of step.sourceEvents) {
      const at = receivedAt(event);
      if (at === null) continue;
      const scope = scopeOf(event);
      const list = byAttempt.get(scope) ?? [];
      list.push({ at, key: step.key });
      byAttempt.set(scope, list);
    }
  }
  for (const list of byAttempt.values()) list.sort((left, right) => left.at - right.at);
  return byAttempt;
}

/** The latest record at or before `at` that belongs to a step other than `key`. */
function previousRecord(records: Received[], at: number, key: string): number | null {
  let low = 0;
  let high = records.length;
  while (low < high) {
    const middle = (low + high) >> 1;
    if (records[middle].at <= at) low = middle + 1;
    else high = middle;
  }
  for (let index = low - 1; index >= 0; index -= 1) {
    if (records[index].key !== key) return records[index].at;
  }
  return null;
}

/** When a model step's output arrived: every record but the usage it reported. */
function outputTimes(step: TrajectoryStep): number[] {
  return step.sourceEvents.flatMap((event) => {
    if (event.event_type === 'usage') return [];
    const at = receivedAt(event);
    return at === null ? [] : [at];
  });
}

function modelClock(step: TrajectoryStep, records: Map<string, Received[]>): StepClock | null {
  const times = outputTimes(step);
  if (times.length === 0) return null;
  const first = Math.min(...times);
  const last = Math.max(...times);
  // Looked up by the key `recordsByAttempt` filed the step's own records
  // under. `step.jobId` can differ: a build given one turn stamps it on steps
  // whose stored records carry no job id.
  const scope = scopeOf(step.sourceEvents[0]);
  const previous = previousRecord(records.get(scope) ?? [], first, step.key);
  const start = previous ?? first;
  return {
    start,
    width: last - start,
    durationMs: previous === null && last === first ? null : last - start,
    approximate: true,
    floor: previous === null || step.status === 'waiting',
  };
}

function recordedClock(step: TrajectoryStep): StepClock {
  const parsed = step.at === null ? Number.NaN : Date.parse(step.at);
  const { durationMs } = step.timing;
  return {
    start: Number.isFinite(parsed) ? parsed : null,
    width: durationMs !== null && durationMs > 0 ? durationMs : 0,
    durationMs,
    approximate: false,
    floor: false,
  };
}

/** A step's place on the recorded clock; `records` is `recordsByAttempt` of the same steps. */
export function stepClock(step: TrajectoryStep, records: Map<string, Received[]>): StepClock {
  return (step.kind === 'assistant' && modelClock(step, records)) || recordedClock(step);
}
