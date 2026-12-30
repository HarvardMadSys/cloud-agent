// @vitest-environment jsdom
import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { useRowSteps } from './rowSteps';

/** Every frame asked for, also those taken back: one may run before the page can take it back. */
let frames: (() => void)[];

beforeEach(() => {
  frames = [];
  vi.stubGlobal('requestAnimationFrame', (frame: () => void) => frames.push(frame));
  vi.stubGlobal('cancelAnimationFrame', () => undefined);
});
afterEach(() => vi.unstubAllGlobals());

/** Runs the frames asked for since, until none asks for another. */
function runFrames() {
  for (let from = 0; from < frames.length; ) {
    const next = frames.slice(from);
    from = frames.length;
    act(() => next.forEach((frame) => frame()));
  }
}

const draw = (total: number) =>
  renderHook(({ total, set, to }) => useRowSteps(total, set, to), {
    initialProps: { total, set: 0, to: -1 },
  });

it('draws every row, also where the frame of a shorter list runs with the first of a longer', () => {
  const { result, rerender } = draw(150);
  expect(result.current).toBe(20);
  // The next page has the row to return to.
  rerender({ total: 200, set: 0, to: 170 });
  expect(result.current).toBe(180);
  runFrames();
  expect(result.current).toBe(200);
});

it('draws every row of another set that comes before the first frame', () => {
  const { result, rerender } = draw(50);
  act(() => {
    frames.splice(0).forEach((frame) => frame());
    rerender({ total: 50, set: 1, to: -1 });
  });
  runFrames();
  expect(result.current).toBe(50);
});
