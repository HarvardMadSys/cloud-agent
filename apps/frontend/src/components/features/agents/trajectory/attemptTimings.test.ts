import { describe, expect, it } from 'vitest';

import type { AttemptLog } from '@/lib/trajectory/spans';
import { NO_TRAJECTORY, withRead } from '@/lib/trajectory/trajectory';
import { jobRow, RUNNING_JOB } from '@/test/agentJobs';
import { attemptLog } from '@/test/trajectories';
import {
  attemptSum,
  attemptTimings,
  attemptTotal,
  leavesOutRuns,
  type AttemptTiming,
} from './attemptTimings';

const DONE = jobRow({ ...RUNNING_JOB, state: 'succeeded' });

const timingOf = (fields: Partial<AttemptLog>, job = DONE) =>
  attemptTimings([job], withRead(NO_TRAJECTORY, [attemptLog([], fields)]))[0];

describe('an attempt’s time', () => {
  it('is split into its calls and the rest', () => {
    expect(
      timingOf({ attempt_id: 7, attempt_no: 2, duration_ms: 9000, tool_time_ms: 4000 }),
    ).toEqual({
      key: 'ajob_1:7',
      turnNo: 1,
      attemptNo: 2,
      durationMs: 9000,
      toolsMs: 4000,
      otherMs: 5000,
      approximate: true,
    });
  });

  it.each([
    ['measured in the sandbox', { tool_time_ms: 4000, tool_timing_exact: true }, 4000, false],
    ['known to be none', { tool_time_ms: 0 }, 0, false],
    ['not known', { tool_time_ms: null }, null, false],
  ])('says how its calls were timed: %s', (_, fields, toolsMs, approximate) => {
    expect(timingOf({ duration_ms: 9000, ...fields })).toMatchObject({ toolsMs, approximate });
  });

  it('has no rest when its calls took longer than itself', () => {
    expect(timingOf({ duration_ms: 3000, tool_time_ms: 4000 })).toMatchObject({
      durationMs: 3000,
      toolsMs: 4000,
      otherMs: null,
    });
  });

  it('has no parts until it ends', () => {
    const running = { status: 'running', duration_ms: null, tool_time_ms: 4000 } as const;
    expect(timingOf(running, RUNNING_JOB)).toMatchObject({
      durationMs: null,
      toolsMs: null,
      otherMs: null,
      approximate: false,
    });
  });

  it('comes from its turn’s row until its log is read, without its parts', () => {
    const job = { ...DONE, telemetry_attempt_id: 7, duration_ms: 9000 };
    const fromRow = attemptTimings([job], NO_TRAJECTORY);
    expect(fromRow).toEqual([
      {
        key: 'ajob_1:7',
        turnNo: 1,
        attemptNo: null,
        durationMs: 9000,
        toolsMs: null,
        otherMs: null,
        approximate: false,
      },
    ]);
    expect(timingOf({ attempt_id: 7, duration_ms: 8000 }, job).durationMs).toBe(8000);
  });

  it('is missing, not left out, for a turn that ran and whose attempts were not read', () => {
    expect(attemptTimings([DONE], NO_TRAJECTORY)).toMatchObject([{ durationMs: null }]);
    expect(attemptTimings([{ ...DONE, state: 'queued' }], NO_TRAJECTORY)).toEqual([]);
  });

  it('is that of each attempt at a turn, turn by turn', () => {
    const logs = [
      attemptLog([], { attempt_id: 3, job_id: 'ajob_2', turn_no: 2 }),
      attemptLog([], { attempt_id: 1 }),
      attemptLog([], { attempt_id: 2, attempt_no: 2 }),
      attemptLog([], { attempt_id: 9, job_id: 'ajob_of_the_original' }),
    ];
    const jobs = [DONE, { ...DONE, id: 'ajob_2', turn_no: 2 }];
    const all = attemptTimings(jobs, withRead(NO_TRAJECTORY, logs));
    expect(all.map(({ key }) => key)).toEqual(['ajob_1:1', 'ajob_1:2', 'ajob_2:3']);
  });
});

describe('the attempts’ times together', () => {
  const timing = (durationMs: number | null, otherMs: number | null = null): AttemptTiming => ({
    key: '',
    turnNo: 1,
    attemptNo: 1,
    durationMs,
    toolsMs: durationMs !== null && otherMs !== null ? durationMs - otherMs : null,
    otherMs,
    approximate: false,
  });
  const whole = [timing(60_000, 20_000), timing(30_000, 10_000)];
  const short = [...whole, timing(null)];

  it('are a sum, which says when it leaves a run out', () => {
    expect([attemptTotal(whole, 'durationMs'), attemptTotal(short, 'durationMs')]).toEqual([
      '1m 30s',
      '1m 30s',
    ]);
    expect(leavesOutRuns(whole, 'durationMs', false)).toBe(false);
    expect(leavesOutRuns(short, 'durationMs', false)).toBe(true);
    // The page has not loaded all turns.
    expect(leavesOutRuns(whole, 'durationMs', true)).toBe(true);
  });

  it('have no rest while that of one is not known, and nothing where none is', () => {
    expect(attemptTotal(whole, 'otherMs')).toBe('30s');
    expect(attemptTotal(short, 'otherMs')).toBe('—');
    expect(attemptTotal([timing(null)], 'durationMs')).toBe('—');
    expect(attemptTotal([], 'durationMs')).toBe('—');
  });

  it('are drawn as shares only when every one is known', () => {
    expect(attemptSum(whole, 'toolsMs')).toBe(60_000);
    expect(attemptSum(short, 'toolsMs')).toBeNull();
    expect(attemptSum([], 'toolsMs')).toBeNull();
  });
});
