// @vitest-environment jsdom
import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import { fakePollTimers } from '@/test/pollTimers';

import { useReadPoll } from './useReadPoll';

const retry = vi.fn();
const later = (seconds: number) => act(async () => vi.advanceTimersByTimeAsync(seconds * 1_000));

function poll(first: { loading: boolean; everyMs?: number | null }) {
  return renderHook(
    ({ loading, everyMs = 30_000 }: typeof first) => useReadPoll({ loading, retry }, everyMs),
    { initialProps: first },
  );
}

beforeEach(() => {
  retry.mockClear();
  fakePollTimers();
});
afterEach(() => {
  vi.useRealTimers();
});

it('reads again on its beat once the last read has answered', async () => {
  const { rerender } = poll({ loading: true });
  await later(30);
  expect(retry).not.toHaveBeenCalled();
  rerender({ loading: false });
  await later(30);
  expect(retry).toHaveBeenCalledTimes(1);
  rerender({ loading: false, everyMs: null });
  await later(90);
  expect(retry).toHaveBeenCalledTimes(1);
});

it('gives up a read that is not answered for a minute, however it was sent', async () => {
  const { result } = poll({ loading: true });
  await later(25);
  act(() => result.current());
  expect(retry).toHaveBeenCalledTimes(1);
  await later(59);
  expect(retry).toHaveBeenCalledTimes(1);
  await later(6);
  expect(retry).toHaveBeenCalledTimes(2);
});
