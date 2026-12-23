import { describe, expect, it } from 'vitest';
import { UI_SPRING_SMOOTH, UI_SPRING_SNAPPY, springAt } from './motion';

describe('springAt', () => {
  it('starts at rest and ends in place, whatever it is asked past either end', () => {
    for (const spring of [UI_SPRING_SMOOTH, UI_SPRING_SNAPPY]) {
      expect([springAt(spring, -1), springAt(spring, 0)]).toEqual([0, 0]);
      expect([springAt(spring, 1), springAt(spring, 2)]).toEqual([1, 1]);
    }
  });

  it('is on the line between two stops', () => {
    expect(springAt('linear(0, 0.4, 1)', 0.25)).toBeCloseTo(0.2);
    expect(springAt('linear(0, 0.4, 1)', 0.5)).toBeCloseTo(0.4);
    expect(springAt('linear(0, 0.4, 1)', 0.75)).toBeCloseTo(0.7);
  });
});
