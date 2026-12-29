// @vitest-environment jsdom
import { act, cleanup, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import type { TrajectoryRecord } from '@/lib/trajectory/spans';
import { ofTurns, type Trajectory } from '@/lib/trajectory/trajectory';
import { attemptLog, headOf, text } from '@/test/trajectories';
import { STREAM_BATCH_MS, useTrajectoryLog } from './useTrajectoryLog';

// One attempt of each of two turns.
const START: Trajectory = new Map(
  ['a', 'b'].map((jobId, index) => [
    jobId,
    [attemptLog([text('One')], { attempt_id: index + 1, job_id: jobId, status: 'running' })],
  ]),
);

/** The record that the attempt's text number `no` was written. */
const said = (attemptId: number, no: number): TrajectoryRecord =>
  ({
    record: 'open',
    attempt_id: attemptId,
    seq: no,
    no,
    kind: 'text',
    state: 'done',
    output: `Text ${no}`,
    at: null,
  }) as TrajectoryRecord;

const textsOf = (trajectory: Trajectory, jobId: string) =>
  trajectory.get(jobId)?.flatMap(({ spans }) => spans.map(({ output }) => output));

function openLog() {
  let draws = 0;
  const hook = renderHook(() => {
    draws += 1;
    const [trajectory, log] = useTrajectoryLog(START);
    return { trajectory, log };
  });
  draws = 0;
  return { ...hook, draws: () => draws };
}

beforeEach(() => {
  vi.useFakeTimers();
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

it('stays one object, so that no render opens the stream again', () => {
  const { result } = openLog();
  const { log } = result.current;
  act(() => log.read([attemptLog([text('One')], { attempt_id: 3, job_id: 'b' })]));
  act(() => log.start(new Map()));
  expect(result.current.log).toBe(log);
  expect(result.current.trajectory.size).toBe(0);
});

it('commits the records of 100 ms together', () => {
  const { result, draws } = openLog();
  const { log } = result.current;
  act(() => log.record('a', said(1, 2)));
  act(() => vi.advanceTimersByTime(STREAM_BATCH_MS - 1));
  act(() => log.record('a', said(1, 3)));
  expect(draws()).toBe(0);
  act(() => vi.advanceTimersByTime(1));
  expect(draws()).toBe(1);
  expect(textsOf(result.current.trajectory, 'a')).toEqual(['One', 'Text 2', 'Text 3']);
  expect(textsOf(result.current.trajectory, 'b')).toEqual(['One']);
  act(() => log.record('a', said(1, 4)));
  act(() => vi.advanceTimersByTime(STREAM_BATCH_MS));
  expect(draws()).toBe(2);
});

it('commits the records that wait before whatever else it is told', () => {
  const { result } = openLog();
  const { log } = result.current;
  act(() => log.record('a', said(1, 2)));
  const [attempt] = START.get('a')!;
  const ended = { ...headOf(attempt), status: 'finished' } as const;
  act(() => log.head({ job_id: 'a', turn_no: 1 }, ended));
  expect(textsOf(result.current.trajectory, 'a')).toEqual(['One', 'Text 2']);
  expect(result.current.trajectory.get('a')?.[0].status).toBe('finished');

  act(() => log.record('b', said(2, 2)));
  // A read from before that record.
  act(() => log.read(START.get('b')!));
  expect(textsOf(result.current.trajectory, 'b')).toEqual(['One', 'Text 2']);

  act(() => log.record('b', said(2, 3)));
  let held: Trajectory | undefined;
  act(() => {
    held = log.now();
  });
  expect(textsOf(held!, 'b')).toEqual(['One', 'Text 2', 'Text 3']);
  expect(result.current.trajectory).toBe(held);
});

it('has none of what waited once it starts again', () => {
  const { result } = openLog();
  const { log } = result.current;
  act(() => {
    log.record('a', said(1, 2));
    log.start(ofTurns(START, new Set(['a'])));
  });
  act(() => vi.advanceTimersByTime(STREAM_BATCH_MS));
  expect([...result.current.trajectory.keys()]).toEqual(['a']);
  expect(textsOf(result.current.trajectory, 'a')).toEqual(['One']);
});
