// @vitest-environment jsdom

import { act, render, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { CrossfadeLabel, useHeldState } from './CrossfadeLabel';

function Said({ state, final = false }: { state: string; final?: boolean }) {
  const said = useHeldState(state, state, final);
  return (
    <p>
      <CrossfadeLabel id={said}>{said}</CrossfadeLabel>
    </p>
  );
}

const live = (root: HTMLElement) =>
  [...root.querySelectorAll('p > span > span:not([aria-hidden])')].map((one) => one.textContent);
const leaving = (root: HTMLElement) =>
  [...root.querySelectorAll('[data-exit-ghost]')].map((one) => one.textContent);

describe('where the browser can fade', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    HTMLElement.prototype.animate = vi.fn();
  });
  afterEach(() => {
    vi.useRealTimers();
    Reflect.deleteProperty(HTMLElement.prototype, 'animate');
  });

  it('keeps the old words, unread, while the new ones arrive', () => {
    const { container, rerender } = render(<Said state="Thinking" />);
    expect(leaving(container)).toEqual([]);
    act(() => vi.advanceTimersByTime(400));
    rerender(<Said state="Running tool" />);
    expect(live(container)).toEqual(['Running tool']);
    expect(leaving(container)).toEqual(['Thinking']);
    act(() => vi.advanceTimersByTime(200));
    expect(leaving(container)).toEqual([]);
  });

  it('holds a state long enough to read, then says only the newest', () => {
    const { container, rerender } = render(<Said state="Setting up" />);
    act(() => vi.advanceTimersByTime(100));
    rerender(<Said state="Starting" />);
    rerender(<Said state="Awaiting reply" />);
    expect(live(container)).toEqual(['Setting up']);
    act(() => vi.advanceTimersByTime(250));
    expect(live(container)).toEqual(['Awaiting reply']);
    expect(leaving(container)).toEqual(['Setting up']);
  });

  it('keeps what a held state last said, and holds nothing for nothing', () => {
    const { result, rerender } = renderHook(
      ({ id, value }: { id: string; value: string | null }) => useHeldState(value, id),
      { initialProps: { id: 'a', value: 'a' as string | null } },
    );
    rerender({ id: 'a', value: 'a, line 1' });
    rerender({ id: 'b', value: 'b' });
    expect(result.current).toBe('a, line 1');
    act(() => vi.advanceTimersByTime(300));
    expect(result.current).toBe('b');
    act(() => vi.advanceTimersByTime(300));
    rerender({ id: '', value: null });
    rerender({ id: 'c', value: 'c' });
    expect(result.current).toBe('c');
  });

  it('says a final state at once', () => {
    const { container, rerender } = render(<Said state="Finishing" />);
    rerender(<Said state="Done" final />);
    expect(live(container)).toEqual(['Done']);
  });
});

it('changes the words at once where the browser cannot fade', () => {
  const { container, rerender } = render(<Said state="Setting up" />);
  rerender(<Said state="Starting" />);
  expect(live(container)).toEqual(['Starting']);
  expect(leaving(container)).toEqual([]);
});
