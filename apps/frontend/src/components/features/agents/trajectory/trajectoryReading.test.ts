import { describe, expect, it } from 'vitest';

import { atListEnd, leftListEnd, shownAnchor, stepsAfter, topRowIndex } from './trajectoryReading';
import type { TrajectoryStep } from './trajectorySteps';

const steps = (keys: string) => keys.split('').map((key) => ({ key }) as TrajectoryStep);

describe('the list’s end', () => {
  it('is reached within a rounding error', () => {
    expect(atListEnd({ top: 99, max: 100 })).toBe(true);
    expect(atListEnd({ top: 90, max: 100 })).toBe(false);
  });

  it('is not left when steps are added or taken away, only when the view moves up', () => {
    const seen = { top: 100, max: 100 };
    expect(leftListEnd(seen, { top: 100, max: 400 })).toBe(false);
    expect(leftListEnd(seen, { top: 40, max: 40 })).toBe(false);
    expect(leftListEnd(seen, { top: 60, max: 100 })).toBe(true);
    expect(leftListEnd(null, { top: 0, max: 100 })).toBe(false);
  });
});

describe('the row to hold', () => {
  it('is the first one that ends below the header', () => {
    const bottoms = [10, 42, 74, 106];
    const top = (edge: number) => topRowIndex(bottoms.length, (at) => bottoms[at], edge);
    expect(top(0)).toBe(0);
    expect(top(42)).toBe(2);
    expect(top(50)).toBe(2);
    expect(top(200)).toBe(4);
  });

  it('is the next step shown when a filter leaves the one held out', () => {
    const place = { key: 'c', offset: 5 };
    expect(shownAnchor(place, steps('abcdef'), steps('abcdef'))).toEqual(place);
    expect(shownAnchor(place, steps('abcdef'), steps('af'))).toEqual({ key: 'f', offset: 5 });
    expect(shownAnchor(place, steps('abcdef'), steps('ab'))).toBeNull();
    expect(shownAnchor(place, steps('xyz'), steps('xyz'))).toBeNull();
  });
});

describe('the new steps', () => {
  it('are the listed ones after the last one seen', () => {
    expect(stepsAfter(steps('abcdef'), steps('abcdef'), 'c')).toBe(3);
    expect(stepsAfter(steps('abcdef'), steps('ae'), 'c')).toBe(1);
    expect(stepsAfter(steps('abcdef'), steps('abcdef'), 'f')).toBe(0);
  });

  it('are unknown when the last one seen is not in the list any more', () => {
    expect(stepsAfter(steps('xyz'), steps('xyz'), 'c')).toBeNull();
    expect(stepsAfter(steps('xyz'), steps('xyz'), null)).toBeNull();
  });
});
