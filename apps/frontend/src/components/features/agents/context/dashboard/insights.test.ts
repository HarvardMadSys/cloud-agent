import { describe, expect, it } from 'vitest';
import type { ContextPointApi } from '@/lib/api/agents';
import { largestJumps, recentGrowth } from './insights';

const sized = (size: number | null, window: number | null = null, afterCompaction = false) => ({
  prompt_tokens: size,
  context_window: window,
  after_compaction: afterCompaction,
});

describe('recentGrowth', () => {
  it('is the mean change over the last requests, with the room it leaves in the window', () => {
    const growth = recentGrowth([10, 20, 40, 70].map((size) => sized(size, 200)));
    expect(growth).toEqual({ perRequest: 20, requests: 3, room: 6 });
  });

  it('looks back ten changes at most', () => {
    const sizes = [0, ...Array.from({ length: 12 }, (_, i) => 1_000 + i * 10)];
    expect(recentGrowth(sizes.map((size) => sized(size)))).toMatchObject({
      perRequest: 10,
      requests: 10,
    });
  });

  it('starts again after a compaction', () => {
    const before = [100, 200, 300].map((size) => sized(size));
    const after = [sized(50, null, true), sized(60), sized(70), sized(80)];
    expect(recentGrowth([...before, ...after])).toMatchObject({ perRequest: 10, requests: 3 });
    expect(recentGrowth([...before, ...after.slice(0, 2)])).toBeNull();
  });

  it('skips requests with no reported size, and needs three changes', () => {
    expect(recentGrowth([sized(10), sized(null), sized(20), sized(30)])).toBeNull();
    expect(recentGrowth([])).toBeNull();
  });

  it('counts the requests that reported no size, which added to the ones after them', () => {
    const sizes = [10, null, null, 40, 50, 60].map((size) => sized(size, 100));
    expect(recentGrowth(sizes)).toEqual({ perRequest: 10, requests: 5, room: 4 });
    // One at the end is not in it yet: nothing says what it added.
    expect(recentGrowth([...sizes, sized(null, 100)])).toMatchObject({ requests: 5, room: 4 });
  });

  it('names no room when the context shrinks or already fills its window', () => {
    expect(recentGrowth([70, 60, 50, 40].map((size) => sized(size, 200)))?.room).toBeNull();
    expect(recentGrowth([10, 90, 150, 210].map((size) => sized(size, 200)))?.room).toBeNull();
  });
});

describe('largestJumps', () => {
  const point = (index: number, delta: number | null, categories: number[] | null) =>
    ({ index, delta_tokens: delta, categories }) as ContextPointApi;
  const KEYS = ['user', 'tool_results'];

  it('ranks the requests that grew, with the category that grew the most', () => {
    const points = [
      point(0, null, [1, 0]),
      point(1, 50, [2, 40]),
      point(2, -30, [2, 10]),
      point(3, 80, [70, 20]),
      point(4, 50, null),
    ];
    expect(
      largestJumps(points, KEYS).map(({ point: at, tokens, category }) => [
        at.index,
        tokens,
        category,
      ]),
    ).toEqual([
      [3, 80, 'user'],
      [1, 50, 'tool_results'],
      [4, 50, null],
    ]);
  });

  it('keeps as many as asked for', () => {
    const points = Array.from({ length: 9 }, (_, i) => point(i, i, [i, 0]));
    expect(largestJumps(points, KEYS)).toHaveLength(5);
    expect(largestJumps(points, KEYS, 2).map((jump) => jump.tokens)).toEqual([8, 7]);
  });
});
