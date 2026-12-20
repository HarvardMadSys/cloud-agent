// @vitest-environment jsdom

import { act, cleanup, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { useNow } from './useNow';

const START = Date.parse('2026-01-01T00:00:00Z');

beforeEach(() => {
  vi.useFakeTimers();
  vi.setSystemTime(START);
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe('useNow', () => {
  it('reads the time on the first render', () => {
    const hook = renderHook(() => useNow(false));

    expect(hook.result.current).toBe(START);
  });

  it('reads it again every second while active', () => {
    const hook = renderHook(() => useNow(true));

    act(() => void vi.advanceTimersByTime(999));
    expect(hook.result.current).toBe(START);

    act(() => void vi.advanceTimersByTime(1));
    expect(hook.result.current).toBe(START + 1000);

    act(() => void vi.advanceTimersByTime(1000));
    expect(hook.result.current).toBe(START + 2000);
  });

  it('does not tick while inactive', () => {
    const hook = renderHook(() => useNow(false));

    act(() => void vi.advanceTimersByTime(5000));

    expect(hook.result.current).toBe(START);
    expect(vi.getTimerCount()).toBe(0);
  });

  it('starts ticking when it becomes active and stops when it is not', () => {
    const hook = renderHook(({ active }) => useNow(active), { initialProps: { active: false } });

    act(() => void vi.advanceTimersByTime(1500));
    hook.rerender({ active: true });
    act(() => void vi.advanceTimersByTime(1000));
    expect(hook.result.current).toBe(START + 2500);

    hook.rerender({ active: false });
    act(() => void vi.advanceTimersByTime(3000));
    expect(hook.result.current).toBe(START + 2500);
    expect(vi.getTimerCount()).toBe(0);
  });

  it('stops its timer on unmount', () => {
    const hook = renderHook(() => useNow(true));

    hook.unmount();

    expect(vi.getTimerCount()).toBe(0);
  });
});
