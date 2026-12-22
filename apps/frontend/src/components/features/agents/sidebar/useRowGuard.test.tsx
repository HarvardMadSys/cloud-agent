// @vitest-environment jsdom
import { act, cleanup, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { UI_DURATION_SMOOTH_MS } from '@/lib/motion';
import { useRowGuard } from './useRowGuard';

const list = document.createElement('div');

beforeEach(() => {
  vi.useFakeTimers();
  document.body.append(list);
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

const pointer = (x: number, type = 'pointermove', pointerType = 'mouse') =>
  act(() => {
    const event = new MouseEvent(type, { bubbles: true, clientX: x, clientY: 5 });
    Object.defineProperty(event, 'pointerType', { value: pointerType });
    list.dispatchEvent(event);
  });
const settle = () => act(() => vi.advanceTimersByTime(UI_DURATION_SMOOTH_MS));

function guard() {
  const { result } = renderHook(() => useRowGuard({ current: list }));
  pointer(10);
  act(() => result.current.hold());
  expect(result.current.held).toBe(true);
  return result;
}

it('holds until the rows have settled and the pointer has really moved', () => {
  const result = guard();
  settle();
  // A browser reports the still pointer again when rows move under it.
  pointer(10);
  pointer(10, 'pointerdown');
  expect(result.current.held).toBe(true);
  pointer(11);
  expect(result.current.held).toBe(false);
});

it('lets go once settled after a move made meanwhile, a tap, or a key', () => {
  const moved = guard();
  pointer(30);
  expect(moved.current.held).toBe(true);
  settle();
  expect(moved.current.held).toBe(false);

  const tapped = guard();
  settle();
  pointer(10, 'pointerdown', 'touch');
  expect(tapped.current.held).toBe(false);

  const typed = guard();
  settle();
  act(() => void window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Tab' })));
  expect(typed.current.held).toBe(false);
});

it('lets go by itself, however still the reader is, counting from the last archive', () => {
  const result = guard();
  settle();
  act(() => result.current.hold());
  settle();
  expect(result.current.held).toBe(true);
  settle();
  expect(result.current.held).toBe(false);
});
