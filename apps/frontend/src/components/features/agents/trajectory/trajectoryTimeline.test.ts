import { describe, expect, it } from 'vitest';

import type { AttemptLog, ToldSpan } from '@/lib/api/agents/spans';
import { NO_TRAJECTORY, withRead } from '@/lib/trajectory/trajectory';
import { jobRow } from '@/test/agentJobs';
import { attemptLog, call, happened, text } from '@/test/trajectories';
import { createStepsReader, type StepTurn } from './trajectorySteps';
import { deriveTimeline, focusKeys, hasRecordedTiming, nearestSpan } from './trajectoryTimeline';

const stepsOf = (attempts: AttemptLog[], rows: StepTurn[] = []) =>
  createStepsReader()(withRead(NO_TRAJECTORY, attempts), rows);

const messages = (count: number) =>
  stepsOf([attemptLog(Array.from({ length: count }, (_, index) => text(`step ${index + 1}`)))]);

const BASE = Date.UTC(2026, 7, 19, 10);
/** The times of a span, from one second to another. */
const during = (from: number, to: number): Partial<ToldSpan> => ({
  started_at: new Date(BASE + from * 1000).toISOString(),
  duration_ms: (to - from) * 1000,
});

describe('deriveTimeline in steps mode', () => {
  const steps = messages(8);
  const model = deriveTimeline(steps, 'steps');

  it('gives every step one operation of the domain', () => {
    expect(steps).toHaveLength(8);
    expect(model.mode).toBe('steps');
    expect(model.start).toBe(0);
    expect(model.spans.map((span) => span.start)).toEqual([0, 1, 2, 3, 4, 5, 6, 7]);
    expect(model.spans.map((span) => span.end)).toEqual([1, 2, 3, 4, 5, 6, 7, 8]);
  });

  it('keeps a short run from stretching across the card', () => {
    // Fewer than ten steps take their share from the left.
    expect(model.end).toBe(10);
    expect(deriveTimeline(messages(1), 'steps').end).toBe(10);
    expect(deriveTimeline(messages(12), 'steps').end).toBe(12);
  });

  it('lets the reader zoom to four operations, and no further', () => {
    expect(model.minimumWindow).toBe(4);
  });

  it('starts a turn boundary at the first step of the turn', () => {
    expect(model.turns).toEqual([{ turnNo: 1, at: 0 }]);
  });

  it('keeps the step number the list shows, and the recorded duration', () => {
    expect(model.spans.map((span) => span.stepNo)).toEqual([1, 2, 3, 4, 5, 6, 7, 8]);
    expect(model.spans.every((span) => span.durationMs === null)).toBe(true);
  });
});

describe('deriveTimeline in time mode', () => {
  const steps = stepsOf([
    attemptLog([
      call('Bash', { command: 'cargo build' }, 'Compiling', during(0, 15)),
      text('the build passes', during(58, 60)),
    ]),
  ]);
  const model = deriveTimeline(steps, 'time');

  it('puts the run on the recorded clock, an answer from what came before it', () => {
    expect(model).toMatchObject({ mode: 'time', start: BASE, end: BASE + 60_000, breaks: [] });
    // The time the model took to answer is its bar, not idle time.
    expect(model.spans.map((span) => [span.start - BASE, span.end - BASE])).toEqual([
      [0, 15_000],
      [15_000, 60_000],
    ]);
  });

  it("keeps each step's own duration, and says that an answer's is read from around it", () => {
    expect(model.spans.map((span) => span.durationMs)).toEqual([15_000, 45_000]);
    expect(model.spans.map((span) => [span.approximate ?? false, span.floor ?? false])).toEqual([
      [false, false],
      [true, false],
    ]);
  });

  it('says that an answer took at least so long where its start is not known', () => {
    const [span] = deriveTimeline(
      stepsOf([attemptLog([text('Yes.', during(1, 4))])]),
      'time',
    ).spans;
    expect(span).toMatchObject({ floor: true, durationMs: 3000 });
  });

  it('puts a step without a time where the one before it ended', () => {
    const spans = [text('a'), call('Bash', {}, 'ok', during(2, 5)), call('Read', {}, 'ok')];
    const timed = deriveTimeline(stepsOf([attemptLog(spans)]), 'time');
    // Nothing says where the first one was.
    expect(timed.spans.map(({ label, start, end }) => [label, start - BASE, end - BASE])).toEqual([
      ['Bash', 2000, 5000],
      ['Read', 5000, 5000],
    ]);
  });

  it('draws the calls that ran at once over each other', () => {
    const spans = [call('Bash', {}, 'ok', during(0, 9)), call('Read', {}, 'ok', during(1, 2))];
    const timed = deriveTimeline(stepsOf([attemptLog(spans)]), 'time');
    expect(timed.spans.map(({ start, end }) => [start - BASE, end - BASE])).toEqual([
      [0, 9000],
      [1000, 2000],
    ]);
    expect(timed.end).toBe(BASE + 9000);
  });

  it('falls back to the order when no time was recorded', () => {
    const untimed = messages(3);
    expect([hasRecordedTiming(steps), hasRecordedTiming(untimed)]).toEqual([true, false]);
    const fallback = deriveTimeline(untimed, 'time');
    expect(fallback.mode).toBe('steps');
    expect(fallback.spans.map((span) => span.end)).toEqual([1, 2, 3]);
  });
});

describe('compressed gaps', () => {
  const make = (turn: number, from: number) =>
    attemptLog([call('Bash', 'make', 'ok', during(from, from + 10))], {
      job_id: `ajob_${turn}`,
      attempt_id: turn,
      turn_no: turn,
    });
  // Two turns, twenty minutes apart while the person read the first answer.
  const steps = stepsOf([make(1, 0), make(2, 1210)]);

  it('are drawn as they passed by default', () => {
    const model = deriveTimeline(steps, 'time');
    expect(model.end - BASE).toBe(1_220_000);
    expect(model.breaks).toEqual([]);
    expect(model.turns).toEqual([
      { turnNo: 1, at: BASE },
      { turnNo: 2, at: BASE + 1_210_000 },
    ]);
  });

  it('are taken out on request, and leave a break where they were', () => {
    const model = deriveTimeline(steps, 'time', true);
    expect(model.spans.map((span) => [span.start - BASE, span.end - BASE])).toEqual([
      [0, 10_000],
      [10_000, 20_000],
    ]);
    expect(model.breaks).toEqual([{ at: BASE + 10_000, removedMs: 1_200_000 }]);
  });

  it('change nothing in the order of steps', () => {
    expect(deriveTimeline(steps, 'steps', true).breaks).toEqual([]);
  });
});

describe('focusKeys', () => {
  const model = deriveTimeline(messages(8), 'steps');

  it('names the steps an interval covers, boundaries included', () => {
    const keys = focusKeys(model, { start: 2, end: 3 });

    expect(keys.size).toBe(3);
    expect(keys.has(model.spans[1].key)).toBe(true);
    expect(keys.has(model.spans[2].key)).toBe(true);
    expect(keys.has(model.spans[3].key)).toBe(true);
    expect(keys.has(model.spans[5].key)).toBe(false);
  });

  it('counts a step that only touches an edge of the interval', () => {
    expect(focusKeys(model, { start: 3, end: 3.5 }).size).toBe(2);
  });
});

describe('nearestSpan', () => {
  const model = deriveTimeline(messages(8), 'steps');

  it('finds the step nearest a point between two marks', () => {
    expect(nearestSpan(model, 2.4)?.stepNo).toBe(3);
    expect(nearestSpan(model, 2.9)?.stepNo).toBe(3);
    expect(nearestSpan(model, -5)?.stepNo).toBe(1);
    expect(nearestSpan(model, 99)?.stepNo).toBe(8);
  });
});

describe('a step drawn as an error', () => {
  const errorsOf = (attempts: AttemptLog[], rows?: StepTurn[]) =>
    deriveTimeline(stepsOf(attempts, rows), 'steps').spans.map(({ isError }) => isError);

  it('is a failed call, not one that was stopped', () => {
    const calls = (['failed', 'stopped', 'done'] as const).map((state) =>
      call('Bash', { command: 'npm test' }, 'Exit code 1', { state }),
    );
    expect(errorsOf([attemptLog(calls)])).toEqual([true, false, false]);
  });

  it("is a run's outcome only when the run failed", () => {
    const count = happened('error', {}, { state: 'failed', output: '2 tool calls failed' });
    const isError = (state: StepTurn['state']) => {
      const row = jobRow({
        id: 'ajob_1',
        turn_no: 1,
        state,
        current_attempt_id: 1,
        task_prompt: 'Go',
      });
      return errorsOf([attemptLog([count])], [row]).at(-1);
    };
    expect(isError('succeeded')).toBe(false);
    expect(isError('cancelled')).toBe(false);
    expect(isError('running')).toBe(false);
    expect(isError('failed')).toBe(true);
  });
});
