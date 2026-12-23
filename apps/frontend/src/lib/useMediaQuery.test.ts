// @vitest-environment jsdom

import { act, cleanup, renderHook } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';

import { useMediaQuery } from './useMediaQuery';

const own = Object.getOwnPropertyDescriptor(window, 'matchMedia');
function setMatchMedia(value: unknown) {
  Object.defineProperty(window, 'matchMedia', { configurable: true, writable: true, value });
}
afterEach(() => {
  cleanup();
  if (own) Object.defineProperty(window, 'matchMedia', own);
  else setMatchMedia(undefined);
});

it('is right in the first drawing, follows the query, and stops with the view', () => {
  const listeners = new Set<() => void>();
  let matches = true;
  setMatchMedia(() => ({
    get matches() {
      return matches;
    },
    addEventListener: (_: string, changed: () => void) => listeners.add(changed),
    removeEventListener: (_: string, changed: () => void) => listeners.delete(changed),
  }));
  const drawn = vi.fn();
  const hook = renderHook(() => drawn(useMediaQuery('(min-width: 1024px)')));
  expect(drawn.mock.calls[0]).toEqual([true]);

  matches = false;
  act(() => listeners.forEach((changed) => changed()));
  expect(drawn).toHaveBeenLastCalledWith(false);

  hook.unmount();
  expect(listeners.size).toBe(0);
});

it('is false in a browser without matchMedia', () => {
  setMatchMedia(undefined);
  expect(renderHook(() => useMediaQuery('(pointer: fine)')).result.current).toBe(false);
});
