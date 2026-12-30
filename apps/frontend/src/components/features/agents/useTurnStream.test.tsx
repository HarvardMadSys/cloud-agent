// @vitest-environment jsdom
import { act, cleanup, renderHook } from '@testing-library/react';
import { useLayoutEffect } from 'react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import { streamTurn } from '@/lib/api/agents';
import { drawReconnectsAt } from '@/lib/api/reconnectTestSupport';
import type { AttemptHead, TrajectoryRecord } from '@/lib/api/agents/spans';
import { STREAM_RETRY_MIN_MS, useTurnStream } from './useTurnStream';

// What a page does with the stream is in `useAgentJob.stream.test.tsx` and
// `useAgentJob.reconnect.test.tsx`.

vi.mock('@/lib/api/agents', () => ({ streamTurn: vi.fn() }));

const RECORD = { attempt_id: 1, seq: 2 } as TrajectoryRecord;
const ATTEMPT = { attempt_id: 1 } as AttemptHead;
const RUNNING = {
  state: 'running',
  current_attempt_id: 1,
  waiting_for_sign_in: false,
  published_pr_url: null,
} as const;

function follower() {
  return {
    place: vi.fn(() => '1.1'),
    onAttempt: vi.fn(),
    onRecord: vi.fn(),
    onTurn: vi.fn(),
    onOver: vi.fn(),
    onCapped: vi.fn(),
    onGap: vi.fn(),
  };
}
const streamAt = (index: number) => vi.mocked(streamTurn).mock.calls[index][1];
/** Each connection: it stays open until the test ends it. */
let ends: (() => void)[];

beforeEach(() => {
  vi.useFakeTimers();
  ends = [];
  vi.mocked(streamTurn)
    .mockReset()
    .mockImplementation(() => new Promise((resolve) => ends.push(resolve)));
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

it('tells nothing of a turn to the page of the next one', () => {
  const pages = { a: follower(), b: follower() };
  const { rerender } = renderHook(
    ({ id }: { id: 'a' | 'b' }) => {
      useTurnStream(id, true, pages[id]);
      // The next page is drawn, and the stream of the one before it is not closed yet.
      useLayoutEffect(() => {
        if (id === 'a') return;
        streamAt(0).onRecord(RECORD);
        streamAt(0).onAttempt(ATTEMPT);
      }, [id]);
    },
    { initialProps: { id: 'a' } },
  );
  rerender({ id: 'b' });
  expect(streamAt(0).signal?.aborted).toBe(true);
  act(() => {
    streamAt(0).onRecord(RECORD);
    streamAt(0).onTurn(RUNNING);
    streamAt(0).onTurn({ ...RUNNING, state: 'succeeded' });
  });
  for (const tell of Object.values(pages.b))
    if (tell !== pages.b.place) expect(tell).not.toBeCalled();
  expect(pages.a.onRecord).toHaveBeenCalledExactlyOnceWith(RECORD);
  expect(pages.a.onOver).not.toHaveBeenCalled();
});

it('tells the page as it was drawn last', () => {
  const pages = [follower(), follower()];
  const { rerender } = renderHook(({ at }) => useTurnStream('a', true, pages[at]), {
    initialProps: { at: 0 },
  });
  rerender({ at: 1 });
  act(() => streamAt(0).onRecord(RECORD));
  expect(pages[0].onRecord).not.toHaveBeenCalled();
  expect(pages[1].onRecord).toHaveBeenCalledOnce();
  expect(streamTurn).toHaveBeenCalledOnce();
});

it('says whether a stream is open', async () => {
  const { result, rerender } = renderHook(({ live }) => useTurnStream('a', live, follower()), {
    initialProps: { live: false },
  });
  expect(result.current.current).toBe(false);
  rerender({ live: true });
  expect(result.current.current).toBe(true);
  await act(async () => ends[0]());
  expect(result.current.current).toBe(false);
  await act(() => vi.advanceTimersByTimeAsync(STREAM_RETRY_MIN_MS));
  expect(result.current.current).toBe(true);
  rerender({ live: false });
  expect(result.current.current).toBe(false);
});

it('waits as little as at first once a stream has brought something', async () => {
  drawReconnectsAt(1);
  renderHook(() => useTurnStream('a', true, follower()));
  const pause = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));
  for (const [index, wait] of [1, 2, 4].entries()) {
    await act(async () => ends[index]());
    await pause(STREAM_RETRY_MIN_MS * wait - 1);
    expect(streamTurn).toHaveBeenCalledTimes(index + 1);
    await pause(1);
    expect(streamTurn).toHaveBeenCalledTimes(index + 2);
  }
  act(() => streamAt(3).onRecord(RECORD));
  await act(async () => ends[3]());
  await pause(STREAM_RETRY_MIN_MS);
  expect(streamTurn).toHaveBeenCalledTimes(5);
});
