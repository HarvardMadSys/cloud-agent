import { describe, expect, it } from 'vitest';

import { MOST_SEGMENTS, segmentPaths, turnSegments } from './dialGeometry';

describe('the segments of a dial', () => {
  it('has one for each turn, lit where one runs', () => {
    expect(turnSegments(2, 4)).toEqual(['running', 'running', 'free', 'free']);
    expect(turnSegments(0, 2)).toEqual(['free', 'free']);
  });

  it('keeps the turns that run over a limit that came down', () => {
    expect(turnSegments(3, 2)).toEqual(['running', 'running', 'over']);
  });

  it('has none without a limit, without a place, or where they would run together', () => {
    expect(turnSegments(2, null)).toBeNull();
    expect(turnSegments(0, 0)).toBeNull();
    expect(turnSegments(1, MOST_SEGMENTS)).toHaveLength(MOST_SEGMENTS);
    expect(turnSegments(1, MOST_SEGMENTS + 1)).toBeNull();
  });

  it.each([1, 2, 3, 12, MOST_SEGMENTS])('draws %i of them, each a path of its own', (count) => {
    const paths = segmentPaths(count);
    expect(new Set(paths).size).toBe(count);
    for (const path of paths) expect(path).not.toContain('NaN');
  });
});
