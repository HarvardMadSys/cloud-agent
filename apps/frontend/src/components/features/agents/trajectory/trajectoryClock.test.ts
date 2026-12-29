import { describe, expect, it } from 'vitest';

import type { AttemptLog, ToldSpan } from '@/lib/trajectory/spans';
import { NO_TRAJECTORY, withRead } from '@/lib/trajectory/trajectory';
import { attemptLog, call, happened, text, thinking, told } from '@/test/trajectories';
import { momentsByAttempt, stepClock } from './trajectoryClock';
import { createStepsReader } from './trajectorySteps';

type Spans = NonNullable<Parameters<typeof attemptLog>[0]>;

const BASE = Date.UTC(2026, 7, 19, 10);
/** A span's times: from a second on, for so many seconds. Without an end, its end is not known. */
const during = (from: number, to?: number): Partial<ToldSpan> => ({
  started_at: new Date(BASE + from * 1000).toISOString(),
  duration_ms: to === undefined ? null : (to - from) * 1000,
});
const OPEN = { state: 'open' } as const;
const make = (fields: Partial<ToldSpan>) => call('Bash', { command: 'make' }, 'made', fields);

/** Each step's start and end in seconds, by its key, and whether they are the least it took. */
function clocksOf(attempts: AttemptLog[]) {
  const steps = createStepsReader()(withRead(NO_TRAJECTORY, attempts), []);
  const moments = momentsByAttempt(steps);
  return Object.fromEntries(
    steps.map((step) => {
      const { start, width, floor } = stepClock(step, moments);
      const from = start === null ? null : (start - BASE) / 1000;
      return [
        step.key,
        [from, from === null ? null : from + width / 1000, ...(floor ? ['at least'] : [])],
      ];
    }),
  );
}

const clockOf = (spans: Spans, fields: Partial<AttemptLog> = {}) =>
  clocksOf([attemptLog(spans, fields)]);

describe('a call on the clock', () => {
  it('is drawn from its start to its return, by the clock that timed it', () => {
    const attempt = attemptLog([
      make({ ...during(2, 5), clock: 'exact' }),
      make({ ...OPEN, ...during(5), facts: { returned_ms: 500 } }),
      make({ ...OPEN, ...during(6) }),
      make({}),
    ]);
    const steps = createStepsReader()(withRead(NO_TRAJECTORY, [attempt]), []);
    const clocks = steps.map((step) => stepClock(step, momentsByAttempt(steps)));
    expect(clocks.map(({ start, durationMs }) => [start && start - BASE, durationMs])).toEqual([
      [2000, 3000],
      [5000, 500],
      [6000, null],
      [null, null],
    ]);
    expect(clocks.every(({ approximate, floor }) => !approximate && !floor)).toBe(true);
  });
});

describe('an answer on the clock', () => {
  it('is drawn from the last thing before it to its own end', () => {
    expect(
      clockOf([
        happened('init', {}, during(1)),
        told('answer', during(4, 9)),
        thinking('Hm.', { parent: 2, ...during(4, 6) }),
        text('I will build it.', { parent: 2, ...during(6, 7) }),
        // The model wrote the call for two seconds.
        make({ parent: 2, ...during(9, 20) }),
        told('answer', during(23, 25)),
        text('Made.', { parent: 6, ...during(23, 25) }),
      ]),
    ).toMatchObject({ '1:2': [1, 9], '1:5': [9, 20], '1:6': [20, 25] });
  });

  it('begins before its first call when it says nothing', () => {
    expect(
      clockOf([
        happened('init', {}, during(1)),
        told('answer', during(5, 6)),
        make({ parent: 2, ...during(5, 8) }),
        make({ parent: 2, ...during(6, 7) }),
        told('answer', during(10, 10)),
        make({ parent: 5, ...during(10, 11) }),
      ]),
    ).toMatchObject({ '1:2': [1, 6], '1:5': [8, 10] });
  });

  it('is told of no start when nothing came before it', () => {
    const spans = [
      told('answer', during(3, 5)),
      text('Yes.', { parent: 1, ...during(3, 5) }),
      make({ parent: 1, ...during(5, 6) }),
    ];
    expect(clockOf(spans)).toMatchObject({ '1:1': [3, 5, 'at least'] });
    // An earlier attempt is no part of what this one waited for.
    const earlier = attemptLog([text('No.', during(0, 1))], { attempt_id: 1 });
    expect(clocksOf([earlier, attemptLog(spans, { attempt_id: 2 })])).toMatchObject({
      '2:1': [3, 5, 'at least'],
    });
  });

  it('took at least as long as it has so far while it is open', () => {
    const spans = [
      happened('init', {}, during(1)),
      told('answer', { ...OPEN, ...during(3) }),
      thinking('Hm.', { parent: 2, ...during(3, 6) }),
      text('Ye', { parent: 2, ...OPEN, ...during(7) }),
    ];
    for (const status of ['running', 'superseded'] as const) {
      expect(clockOf(spans, { status })).toMatchObject({ '1:2': [1, 7, 'at least'] });
    }
  });

  it('that waits for its calls did not write for as long (OpenCode, Kilo)', () => {
    const spans = [
      happened('init', {}, during(1)),
      told('answer', { ...OPEN, ...during(3) }),
      text('I will build it.', { parent: 2, ...during(3, 4) }),
      make({ parent: 2, ...OPEN, ...during(5) }),
      make({ parent: 2, ...during(6, 60) }),
    ];
    expect(clockOf(spans, { status: 'running' })).toMatchObject({ '1:2': [1, 4, 'at least'] });
  });

  it('begins after the last of the calls that ran at once, each drawn over the others', () => {
    expect(
      clockOf([
        make(during(1, 9)),
        make(during(2, 4)),
        make({
          ...OPEN,
          ...during(3),
          facts: { returned_ms: 0 },
          data: { structured_output: { backgroundTaskId: 'b1' } },
        }),
        told('answer', during(12, 13)),
      ]),
    ).toEqual({ '1:1': [1, 9], '1:2': [2, 4], '1:3': [3, 3], '1:4': [9, 13] });
  });

  it('begins at a call that still runs, such as the one whose subagent writes it', () => {
    expect(
      clockOf([
        call('Task', {}, null, { ...OPEN, ...during(1) }),
        told('answer', { agent: 1, ...during(4, 5) }),
        // A call told of only once it was over has one moment.
        make({ agent: 1, ...during(6) }),
        told('answer', { agent: 1, ...during(8, 9) }),
      ]),
    ).toMatchObject({ '1:2': [1, 5], '1:3': [6, 6], '1:4': [6, 9] });
  });

  it('is an instant where only one time is known', () => {
    const steps = createStepsReader()(
      withRead(NO_TRAJECTORY, [attemptLog([text('Yes.', during(3))])]),
      [],
    );
    expect(stepClock(steps[0], momentsByAttempt(steps))).toEqual({
      start: BASE + 3000,
      width: 0,
      durationMs: null,
      approximate: true,
      floor: true,
    });
  });

  it('has no place where no time is known', () => {
    expect(clockOf([make(during(1, 2)), text('Yes.')])).toMatchObject({ '1:2': [null, null] });
  });

  it('comes after a setup by the times of its stages, not of the setup itself', () => {
    const steps = createStepsReader()(
      withRead(NO_TRAJECTORY, [
        attemptLog([
          happened('started', {}, during(1)),
          happened('workspace_preparing', {}, during(2, 6)),
          text('Yes.', during(8, 9)),
        ]),
      ]),
      [],
    );
    const moments = momentsByAttempt(steps);
    expect([...moments.values()].flat()).toHaveLength(5);
    expect(stepClock(steps.at(-1)!, moments)).toMatchObject({ start: BASE + 6000, width: 3000 });
  });
});

describe('a run of thousands of steps', () => {
  /** How often the moments of the attempt are read to place every step. */
  function readsFor(answers: number): number {
    const spans = Array.from({ length: answers }, (_, index) => [
      told('answer', during(index * 10, index * 10 + 2)),
      make({ parent: index * 2 + 1, ...during(index * 10 + 2, index * 10 + 9) }),
    ]).flat();
    const steps = createStepsReader()(withRead(NO_TRAJECTORY, [attemptLog(spans)]), []);
    let reads = 0;
    const moments = new Map(
      [...momentsByAttempt(steps)].map(([attempt, held]) => [
        attempt,
        new Proxy(held, {
          get(target, name) {
            reads += 1;
            return Reflect.get(target, name);
          },
        }),
      ]),
    );
    for (const step of steps) stepClock(step, moments);
    return reads / steps.length;
  }

  it('looks up a few moments for each, not all that came before it', () => {
    expect(readsFor(2500)).toBeLessThan(30);
  });
});
