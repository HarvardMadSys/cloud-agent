import { describe, expect, it } from 'vitest';

import { attemptLog, call, text } from '@/test/trajectories';
import type { AttemptHead, TrajectoryRecord } from './spans';
import {
  attemptsOf,
  NO_TRAJECTORY,
  ofTurns,
  readThrough,
  streamPlace,
  withHead,
  withRead,
  withRecords,
} from './trajectory';

const running = (attempt_id: number): AttemptHead => {
  const { job_id: _job, turn_no: _turn, seq: _seq, spans: _spans, ...head } = attemptLog();
  return { ...head, attempt_id, status: 'running' };
};
const turn = { job_id: 'ajob_1', turn_no: 1 };
const grow = (seq: number, said: string, attempt_id = 1): TrajectoryRecord => ({
  record: 'grow',
  attempt_id,
  seq,
  no: 1,
  text: said,
});
const open = (seq: number, no: number, attempt_id = 1): TrajectoryRecord => ({
  record: 'open',
  attempt_id,
  seq,
  no,
  kind: 'text',
});

const outputs = (held: Parameters<typeof attemptsOf>[0], jobId = 'ajob_1') =>
  attemptsOf(held, jobId).map((attempt) => attempt.spans.map((span) => span.output));

describe('what the page holds of a conversation', () => {
  it('goes on from a read with the records after it, and leaves out those it has', () => {
    const read = attemptLog([text('Hel', { state: 'open' })], { seq: 4, status: 'running' });
    const held = withRecords(withRead(NO_TRAJECTORY, [read]), 'ajob_1', [
      grow(3, 'Hel'),
      grow(4, ''),
      grow(5, 'lo'),
      open(6, 2),
    ]);

    expect(outputs(held)).toEqual([['Hello', null]]);
    expect(streamPlace(attemptsOf(held, 'ajob_1'))).toBe('1.6');
  });

  it('keeps every turn, attempt and span that gained nothing as the object it was', () => {
    const first = attemptLog([text('one')]);
    const spans = [call('Bash', {}, 'ok'), text('two', { state: 'open' as const })];
    const second = attemptLog(spans, { attempt_id: 2, job_id: 'ajob_2', turn_no: 2 });
    const held = withRead(NO_TRAJECTORY, [first, second]);
    const next = withRecords(held, 'ajob_2', [{ ...grow(3, ' more', 2), no: 2 }]);

    expect(attemptsOf(next, 'ajob_1')).toBe(attemptsOf(held, 'ajob_1'));
    expect(attemptsOf(next, 'ajob_2')[0].spans[0]).toBe(second.spans[0]);
    expect(outputs(next, 'ajob_2')).toEqual([['ok', 'two more']]);
    expect(withRecords(next, 'ajob_2', [{ ...grow(3, ' more', 2), no: 2 }])).toBe(next);
    expect(withRead(next, [structuredClone(first)])).toBe(next);
  });

  it('takes a later read over the records it had, and records over an earlier read', () => {
    const early = attemptLog([text('Hel', { state: 'open' })], { seq: 2, status: 'running' });
    const late = attemptLog([text('Hello')], { seq: 5 });
    const held = withRead(NO_TRAJECTORY, [early]);

    expect(attemptsOf(withRead(held, [late]), 'ajob_1')).toEqual([late]);
    const ahead = withRecords(held, 'ajob_1', [grow(3, 'lo'), grow(4, '!')]);
    expect(outputs(withRead(ahead, [early]))).toEqual([['Hello!']]);
  });

  it('does not take a finished attempt for running again', () => {
    const done = attemptLog([text('Done')], { seq: 2 });
    const held = withRead(NO_TRAJECTORY, [done]);
    const stale = { ...done, status: 'running' };

    expect(attemptsOf(withRead(held, [stale]), 'ajob_1')[0].status).toBe('finished');
  });

  it('takes the rest of an attempt that a page did not hold whole', () => {
    const half = attemptLog([text('one')], { seq: 9 });
    const whole = attemptLog([text('one'), text('two')], { seq: 9 });
    const held = withRead(NO_TRAJECTORY, [half]);

    expect(outputs(withRead(held, [whole]))).toEqual([['one', 'two']]);
    expect(outputs(withRead(withRead(held, [whole]), [half]))).toEqual([['one', 'two']]);
  });

  it('starts an attempt that the stream tells of, after those before it', () => {
    const held = withHead(
      withRead(NO_TRAJECTORY, [attemptLog([text('one')], { status: 'superseded' })]),
      turn,
      running(2),
    );
    expect(streamPlace(attemptsOf(held, 'ajob_1'))).toBe('2.0');
    const next = withRecords(held, 'ajob_1', [open(1, 1, 2), grow(2, 'two', 2)]);

    expect(outputs(next)).toEqual([['one'], ['two']]);
    expect(attemptsOf(next, 'ajob_1').map((attempt) => attempt.status)).toEqual([
      'superseded',
      'running',
    ]);
  });

  it('keeps only the turns the conversation still has', () => {
    const held = withRead(NO_TRAJECTORY, [
      attemptLog([]),
      attemptLog([], { attempt_id: 2, job_id: 'ajob_2' }),
    ]);

    expect([...ofTurns(held, new Set(['ajob_2'])).keys()]).toEqual(['ajob_2']);
    expect(ofTurns(held, new Set(['ajob_1', 'ajob_2']))).toBe(held);
  });
});

describe('where the next read begins', () => {
  const attempts = (...told: [status: string, seq?: number][]) =>
    withRead(
      NO_TRAJECTORY,
      told.map(([status, seq = 1], index) => ({
        ...attemptLog([], { attempt_id: index + 1, job_id: `ajob_${index + 1}`, status }),
        seq,
      })),
    );

  it('reads the newest attempt again, which can be measured after its end', () => {
    expect(readThrough(attempts(['finished'], ['finished'], ['finished']))).toBe(2);
  });

  it('reads again from the first attempt that was running', () => {
    expect(readThrough(attempts(['finished'], ['running'], ['finished']))).toBe(1);
  });

  it('reads an attempt whose records have not come, though it is told to be over', () => {
    expect(
      readThrough(attempts(['finished'], ['finished'], ['superseded', 0], ['running', 0])),
    ).toBe(1);
  });

  it('does not wait for the records of an attempt that has none', () => {
    expect(readThrough(attempts(['finished', 0], ['finished'], ['finished']))).toBe(2);
  });

  it('reads everything where nothing before is over', () => {
    expect(readThrough(NO_TRAJECTORY)).toBe(0);
    expect(readThrough(attempts(['finished']))).toBe(0);
    expect(streamPlace([])).toBe('0.0');
  });
});
