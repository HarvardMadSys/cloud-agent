// @vitest-environment jsdom
import { renderHook } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { moveBetween, useTrendCamera, type Frame } from './trendCamera';

const frame = (overrides: Partial<Frame> = {}): Frame => ({
  kind: 'step',
  first: 0,
  last: 10,
  left: 40,
  right: 440,
  zero: 200,
  unit: 0.01,
  ...overrides,
});

/** Where the move puts a mark that the new frame draws at (x, y). */
function moved(now: Frame, before: Frame, x: number, y: number) {
  const { dx, dy, sx, sy } = moveBetween(before, now)!;
  return { x: x * sx + dx, y: y * sy + dy };
}

describe('moveBetween', () => {
  it('starts every request where the last frame drew it', () => {
    const before = frame();
    const now = frame({ first: 5, last: 10 });
    // Request 5 was half way along, and is now the first; request 10 is last in both.
    expect(moved(now, before, 40, 0).x).toBeCloseTo(240);
    expect(moved(now, before, 440, 0).x).toBeCloseTo(440);
  });

  it('starts every size at the height the last scale gave it', () => {
    const before = frame({ unit: 0.01 });
    const now = frame({ unit: 0.02, zero: 180 });
    const drawn = (at: Frame, tokens: number) => at.zero - tokens * at.unit;
    expect(moved(now, before, 40, drawn(now, 5_000)).y).toBeCloseTo(drawn(before, 5_000));
    expect(moved(now, before, 40, drawn(now, 0)).y).toBeCloseTo(drawn(before, 0));
  });

  it('is nothing for the same frame, or for one of another kind', () => {
    expect(moveBetween(frame(), frame())).toBeNull();
    expect(moveBetween(frame(), frame({ kind: 'run', last: 3 }))).toBeNull();
  });

  it('only changes the scale when a frame shows one request', () => {
    const move = moveBetween(frame({ first: 0, last: 0 }), frame({ unit: 0.02 }))!;
    expect(move).toMatchObject({ dx: 0, sx: 1, sy: 0.5 });
  });
});

describe('useTrendCamera', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    document.body.replaceChildren();
  });

  function camera() {
    vi.stubGlobal('matchMedia', () => ({ matches: false }));
    const group = document.createElementNS('http://www.w3.org/2000/svg', 'g');
    // A style is computed only in the document.
    document.body.append(group);
    const animate = vi.fn();
    group.animate = animate;
    const { rerender } = renderHook(
      ({ now, width }) => useTrendCamera({ current: group }, now, width),
      { initialProps: { now: frame(), width: 440 } },
    );
    const starts = () => animate.mock.calls.map(([keyframes]) => keyframes[0].transform);
    return { group, rerender, starts };
  }

  it('moves when the range changes, and not when only the width does', () => {
    const { rerender, starts } = camera();
    rerender({ now: frame({ right: 400 }), width: 400 });
    expect(starts()).toEqual([]);
    rerender({ now: frame({ right: 400, first: 5 }), width: 400 });
    expect(starts()).toEqual(['translate(200px, 0px) scale(0.5, 1)']);
  });

  it('goes on from where the plot is drawn when the range changes during a move', () => {
    const { group, rerender, starts } = camera();
    rerender({ now: frame({ first: 5 }), width: 440 });
    group.style.transform = 'matrix(0.8, 0, 0, 1, 60, 0)';
    rerender({ now: frame(), width: 440 });
    expect(starts()[1]).toBe('matrix(0.8, 0, 0, 1, 60, 0) translate(-440px, 0px) scale(2, 1)');
  });
});
