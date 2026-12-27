// @vitest-environment jsdom
import { act, cleanup, renderHook, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { BAND } from '../reactions';
import { useStartFailed, useStarting } from './startFailed';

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

it('reads a start off Nimbo, which cheers for as long as it lasts', async () => {
  vi.useRealTimers();
  const nimbo = document.createElement('button');
  nimbo.className = 'ui-nimbo';
  nimbo.setAttribute('data-mood', 'calm');
  document.body.append(nimbo);
  const { result } = renderHook(() => useStarting());
  expect(result.current).toBe(false);
  for (const [mood, starting] of [
    ['happy', false],
    ['cheering', true],
    ['calm', false],
  ] as const) {
    nimbo.setAttribute('data-mood', mood);
    await waitFor(() => expect(result.current).toBe(starting));
  }
  nimbo.remove();
});
