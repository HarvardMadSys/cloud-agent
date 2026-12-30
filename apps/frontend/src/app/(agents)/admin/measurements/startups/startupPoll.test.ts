// @vitest-environment jsdom
import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { deferred } from '@/test/deferred';
import { fakePollTimers } from '@/test/pollTimers';

import type { AdminView } from '../../adminKept';
import { isStarting, useStartupPoll } from './startupPoll';

beforeEach(fakePollTimers);
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe('whether another read may tell more of a startup', () => {
  const run = (minutes: number, status = 'running') => ({
    status,
    started_at: new Date(Date.now() - minutes * 60_000).toISOString(),
  });

  it('does while it is open, however long that takes', () => {
    expect(isStarting({ state: 'open' }, run(90))).toBe(true);
    expect(isStarting({ state: 'open' }, null)).toBe(true);
    for (const state of ['done', 'failed', 'stopped', 'lost'] as const)
      expect(isStarting({ state }, run(1))).toBe(false);
  });

  it('does for a run without one in its first minutes', () => {
    expect(isStarting(undefined, run(4))).toBe(true);
    expect(isStarting(undefined, run(6))).toBe(false);
    expect(isStarting(null, run(1, 'superseded'))).toBe(false);
    expect(isStarting(null, { status: 'running', started_at: null })).toBe(false);
    expect(isStarting(null, null)).toBe(false);
  });
});

describe('reading it again', () => {
  const viewOf = (read: () => Promise<string>) => ({ read }) as unknown as AdminView<string>;
  const replace = vi.fn();
  const poll = (first: { view: AdminView<string>; isOn: boolean }) =>
    renderHook(({ view, isOn }: typeof first) => useStartupPoll(view, { replace }, isOn), {
      initialProps: first,
    });
  const beat = () => act(async () => vi.advanceTimersByTimeAsync(5_000));
  beforeEach(() => replace.mockClear());

  it('takes each answer, and leaves what is shown where one fails', async () => {
    const read = vi.fn<() => Promise<string>>().mockRejectedValueOnce(new Error('boom'));
    read.mockResolvedValue('newer');
    const view = viewOf(read);
    const { rerender } = poll({ view, isOn: true });
    await beat();
    expect(read).toHaveBeenCalledTimes(1);
    expect(replace).not.toHaveBeenCalled();
    await beat();
    expect(replace).toHaveBeenCalledExactlyOnceWith('newer');
    rerender({ view, isOn: false });
    await beat();
    expect(read).toHaveBeenCalledTimes(2);
  });

  it('sees that it is too late, also where every read fails', async () => {
    const read = vi.fn(() => Promise.reject(new Error('boom')));
    const view = viewOf(read);
    const run = { status: 'running', started_at: new Date(Date.now() - 291_000).toISOString() };
    renderHook(() => useStartupPoll(view, { replace }, isStarting(null, run)));
    for (let beats = 0; beats < 5; beats += 1) await beat();
    expect(read).toHaveBeenCalledTimes(2);
  });

  it('drops the answer of a startup that is no longer the one shown', async () => {
    const late = deferred<string>();
    const { rerender } = poll({ view: viewOf(() => late.promise), isOn: true });
    await beat();
    rerender({ view: viewOf(async () => 'other'), isOn: true });
    await act(async () => late.resolve('late'));
    expect(replace).not.toHaveBeenCalled();
    await beat();
    expect(replace).toHaveBeenCalledExactlyOnceWith('other');
  });
});
