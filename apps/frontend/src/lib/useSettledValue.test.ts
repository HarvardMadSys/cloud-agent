// @vitest-environment jsdom

import { act, cleanup, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { useSettledValue } from './useSettledValue';

beforeEach(() => vi.useFakeTimers());
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

const settledCount = (count: number, ms = 1500) =>
  renderHook((props: { count: number; ms: number }) => useSettledValue(props.count, props.ms), {
    initialProps: { count, ms },
  });

describe('useSettledValue', () => {
  it('collapses a burst of changes into one', () => {
    const hook = settledCount(0);

    for (const count of [1, 2, 3, 4, 5]) {
      hook.rerender({ count, ms: 1500 });
      act(() => void vi.advanceTimersByTime(200));
    }

    expect(hook.result.current).toBe(0);

    act(() => void vi.advanceTimersByTime(1500));
    expect(hook.result.current).toBe(5);
  });

  it('settles once the changes stop', () => {
    const hook = settledCount(0);

    hook.rerender({ count: 1, ms: 1500 });
    act(() => void vi.advanceTimersByTime(1499));
    expect(hook.result.current).toBe(0);

    act(() => void vi.advanceTimersByTime(1));
    expect(hook.result.current).toBe(1);
  });

  it('stops scheduling once it has caught up', () => {
    const hook = settledCount(3);

    expect(hook.result.current).toBe(3);
    expect(vi.getTimerCount()).toBe(0);
  });

  it('follows at once with no wait', () => {
    const hook = settledCount(0, 0);

    hook.rerender({ count: 1, ms: 0 });
    expect(hook.result.current).toBe(1);
  });
});
