// @vitest-environment jsdom
import { act, cleanup, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import { deferred } from '@/test/deferred';
import { setPageHidden } from '@/test/pageVisibility';

import { awaitsRead, STALLED_READ_MS, startRead, usePoll } from './usePoll';

beforeEach(() => {
  vi.useFakeTimers();
  setPageHidden(false);
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

const pass = (ms: number) => act(async () => vi.advanceTimersByTimeAsync(ms));

it('reads first after the pace, then at it, with what the last render gave it', async () => {
  const reads: string[] = [];
  const { rerender, unmount } = renderHook(
    ({ name }) => usePoll(() => void reads.push(name), 10_000),
    {
      initialProps: { name: 'one' },
    },
  );
  await pass(9_999);
  expect(reads).toEqual([]);
  // A render in between does not start the wait over.
  rerender({ name: 'two' });
  await pass(1);
  expect(reads).toEqual(['two']);
  await pass(20_000);
  expect(reads).toHaveLength(3);
  unmount();
  await pass(20_000);
  expect(reads).toHaveLength(3);
});

it('stops at null, and starts its wait over at a new pace', async () => {
  const read = vi.fn();
  const { rerender } = renderHook(({ pace }) => usePoll(read, pace), {
    initialProps: { pace: null as number | null },
  });
  await pass(60_000);
  expect(read).not.toHaveBeenCalled();
  rerender({ pace: 10_000 });
  await pass(9_000);
  rerender({ pace: 3_000 });
  await pass(2_999);
  expect(read).not.toHaveBeenCalled();
  await pass(1);
  expect(read).toHaveBeenCalledTimes(1);
});

it('keeps its pace after a read that failed', async () => {
  const read = vi.fn().mockRejectedValue(new Error('offline'));
  renderHook(() => usePoll(read, 10_000));
  await pass(30_000);
  expect(read).toHaveBeenCalledTimes(3);
});

it('leaves a slow read to answer, and gives up one that stalled', async () => {
  const slow = deferred<void>();
  const read = vi
    .fn<() => Promise<void>>()
    .mockReturnValueOnce(slow.promise)
    .mockReturnValueOnce(new Promise(() => undefined))
    .mockResolvedValue(undefined);
  renderHook(() => usePoll(read, 10_000));
  await pass(10_000 + STALLED_READ_MS - 1);
  expect(read).toHaveBeenCalledTimes(1);
  await act(async () => slow.resolve());
  await pass(10_000);
  expect(read).toHaveBeenCalledTimes(2);
  await pass(STALLED_READ_MS - 1);
  expect(read).toHaveBeenCalledTimes(2);
  await pass(1);
  expect(read).toHaveBeenCalledTimes(3);
});

it('sends nothing while hidden, and on return only what fell due, once', async () => {
  const [quick, slow] = [vi.fn(), vi.fn()];
  renderHook(() => {
    usePoll(quick, 10_000);
    usePoll(slow, 60_000);
  });
  await pass(5_000);
  setPageHidden(true);
  await pass(30_000);
  expect(quick).not.toHaveBeenCalled();
  await act(async () => setPageHidden(false));
  expect(quick).toHaveBeenCalledTimes(1);
  expect(slow).not.toHaveBeenCalled();
  // Going back and forth sends no more.
  for (let turn = 0; turn < 5; turn += 1) {
    setPageHidden(true);
    await act(async () => setPageHidden(false));
  }
  expect(quick).toHaveBeenCalledTimes(1);
});

it('reads on every return where it is asked to', async () => {
  const read = vi.fn();
  renderHook(() => usePoll(read, 10_000, { everyReturn: true }));
  setPageHidden(true);
  await act(async () => setPageHidden(false));
  expect(read).toHaveBeenCalledTimes(1);
  await pass(9_999);
  expect(read).toHaveBeenCalledTimes(1);
});

it('waits for a read of the page itself until that one stalls', async () => {
  const opening = startRead();
  await pass(STALLED_READ_MS - 1);
  expect(awaitsRead(opening)).toBe(true);
  await pass(1);
  expect(awaitsRead(opening)).toBe(false);
  expect(awaitsRead(null)).toBe(false);
});
