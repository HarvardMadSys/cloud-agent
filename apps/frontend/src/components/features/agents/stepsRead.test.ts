import { describe, expect, it, vi } from 'vitest';

import type { TrajectoryPage } from '@/lib/api/agents';
import type { AttemptLog } from '@/lib/trajectory/spans';
import type { Trajectory } from '@/lib/trajectory/trajectory';
import { deferred } from '@/test/deferred';
import { attemptLog } from '@/test/trajectories';
import { ALL_UNREAD, hasAllOf, isUnread, readSteps, withoutRead } from './stepsRead';

/** An attempt with the number of its turn, a multiple of ten above it. */
const attempt = (id: number, fields: Partial<AttemptLog> = {}) =>
  attemptLog([], { attempt_id: id, job_id: `job-${turnOf(id)}`, turn_no: turnOf(id), ...fields });
const turnOf = (id: number) => Math.floor(id / 10);
const isRunning = { status: 'running' } as const;

describe('a read of the steps', () => {
  const { signal } = new AbortController();

  /** A read whose pages come when the test says so. */
  function begin() {
    const pages = [deferred<TrajectoryPage>(), deferred<TrajectoryPage>()];
    const reads = { readTrajectoryPage: vi.fn(() => pages[0].promise) };
    const steps = readSteps(reads, 'job-1', { after: 5, signal });
    return { pages, reads, steps };
  }
  const settle = () => new Promise((resolve) => setTimeout(resolve));

  it('draws nothing before it is told how, and then all that is here', async () => {
    const { pages, reads, steps } = begin();
    expect(reads.readTrajectoryPage).toHaveBeenCalledExactlyOnceWith('job-1', { after: 5, signal });
    const drawn: number[][] = [];
    pages[0].resolve({ attempts: [attempt(12), attempt(11)], next: null });
    await steps.begun;
    await settle();
    steps.drawWith((attempts) => drawn.push(attempts.map(({ attempt_id: id }) => id)));
    expect(drawn).toEqual([[12, 11]]);
    expect(await steps.all).toHaveLength(2);
    expect(drawn).toHaveLength(1);
  });

  it('draws its page when that comes later', async () => {
    const { pages, steps } = begin();
    const draw = vi.fn();
    steps.drawWith(draw);
    expect(draw).not.toHaveBeenCalled();
    pages[0].resolve({ attempts: [attempt(12)], next: null });
    await steps.all;
    expect(draw).toHaveBeenCalledOnce();
  });
});

describe('whether the log has all that the row tells of', () => {
  const held = (...attempts: AttemptLog[]): Trajectory => {
    const jobs = new Set(attempts.map((one) => one.job_id));
    return new Map([...jobs].map((id) => [id, attempts.filter((one) => one.job_id === id)]));
  };
  const row = (state: 'queued' | 'running' | 'succeeded', current: number | null) => ({
    id: 'job-2',
    state,
    current_attempt_id: current,
  });

  it.each([
    [
      'a turn that is over, with its attempt',
      [attempt(10), attempt(20)],
      row('succeeded', 20),
      true,
    ],
    ['a turn that ended since', [attempt(20, isRunning)], row('succeeded', 20), false],
    [
      'a turn that ended since, its attempt let go',
      [attempt(20, isRunning)],
      row('succeeded', null),
      false,
    ],
    ['a turn that began and ended since', [attempt(10)], row('succeeded', 20), false],
    ['a turn that ended without an attempt', [attempt(10)], row('succeeded', null), true],
    [
      'a turn that runs, which its stream follows',
      [attempt(20, isRunning)],
      row('running', 20),
      true,
    ],
    ['an attempt that its stream will tell of', [attempt(10)], row('running', 20), true],
    ['an attempt that was replaced since', [attempt(20, isRunning)], row('running', 21), false],
    ['the end of the turn before', [attempt(10, isRunning)], row('running', 20), false],
    ['a turn that waits for the one before', [attempt(10, isRunning)], row('queued', null), true],
  ])('%s', (_, attempts, told, has) => {
    expect(hasAllOf(held(...attempts), told)).toBe(has);
  });
});

describe('the turns whose steps are not read yet', () => {
  const unread = (turns: Parameters<typeof isUnread>[0]) =>
    [1, 2, 3, 4].filter((turnNo) => isUnread(turns, turnNo));

  it('are those up to the oldest one read, which may go on', () => {
    expect(unread(ALL_UNREAD)).toEqual([1, 2, 3, 4]);
    const first = withoutRead(ALL_UNREAD, [attempt(40), attempt(30)]);
    expect(unread(first)).toEqual([1, 2, 3]);
    expect(withoutRead(first, [])).toBe(first);
    expect(unread(withoutRead(first, [attempt(30), attempt(20)]))).toEqual([1, 2]);
    expect(unread(null)).toEqual([]);
  });

  it('are not those that were read before', () => {
    expect(unread({ after: 2, through: Infinity })).toEqual([3, 4]);
  });
});
