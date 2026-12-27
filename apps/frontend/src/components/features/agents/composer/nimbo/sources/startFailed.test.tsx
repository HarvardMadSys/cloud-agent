// @vitest-environment jsdom
import { act, cleanup, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { BAND } from '../reactions';
import { useStartFailed } from './startFailed';

beforeEach(() => vi.useFakeTimers());
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

it('is sorry for four seconds after a start that ended on this page, and says nothing', () => {
  const { result, rerender } = renderHook(({ starting }) => useStartFailed(starting), {
    initialProps: { starting: false },
  });
  expect(result.current).toBeNull();
  rerender({ starting: true });
  expect(result.current).toBeNull();
  rerender({ starting: false });
  expect(result.current).toMatchObject({ mood: 'sad', moodMs: 4_000 });
  expect(result.current?.says).toBeUndefined();
  expect(result.current?.priority).toBeGreaterThanOrEqual(BAND.SERVICE);
  act(() => vi.advanceTimersByTime(3_999));
  expect(result.current).not.toBeNull();
  act(() => vi.advanceTimersByTime(1));
  expect(result.current).toBeNull();
});

it('is not sorry any more once the next start is under way', () => {
  const { result, rerender } = renderHook(({ starting }) => useStartFailed(starting), {
    initialProps: { starting: true },
  });
  rerender({ starting: false });
  expect(result.current).not.toBeNull();
  rerender({ starting: true });
  expect(result.current).toBeNull();
});
