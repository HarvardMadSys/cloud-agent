import { describe, expect, it } from 'vitest';
import { PALETTE } from '@/design/colors/context';
import { runMarks } from './TrendMarks';
import { axisTicks, gapRuns, windowRuns, withWindows, type TrendColumn } from './trendModel';

const column = (observed: number | null, cats: number[], window: number | null = null) =>
  ({ observed, cats, window }) as TrendColumn;

const same = (value: number) => value;

describe('the trend’s axis and window', () => {
  it('ticks at round values that cover the scale, 0 among them', () => {
    expect(axisTicks(200_000)).toEqual([0, 50_000, 100_000, 150_000, 200_000]);
    expect(axisTicks(38_500)).toEqual([0, 10_000, 20_000, 30_000]);
    expect(axisTicks(30, 25)).toEqual([-20, 0, 20]);
    expect(axisTicks(0)).toEqual([0]);
  });

  it('makes room for a reported window, unless it would flatten the plot', () => {
    expect(withWindows(20_000, [column(20_000, [], 200_000)])).toBe(200_000);
    expect(withWindows(19_999, [column(19_999, [], 200_000)])).toBe(19_999);
    expect(withWindows(19_999, [column(19_999, [])])).toBe(19_999);
  });

  it('draws one line per run of requests with the same window, and none without one', () => {
    const windows = [200, 200, null, 200, 400].map((window) => column(1, [], window));
    expect(windowRuns(windows)).toEqual([
      { from: 0, to: 1, window: 200 },
      { from: 3, to: 3, window: 200 },
      { from: 4, to: 4, window: 400 },
    ]);
  });
});

describe('the gap between the areas and the reported line', () => {
  it('covers the reported input the areas leave, up to where the lines cross', () => {
    const columns = [column(10, [4]), column(10, [8]), column(10, [12])];
    // Areas 8 then 12 against 10: they cross halfway between columns 1 and 2.
    expect(gapRuns(columns, same, same)).toEqual([
      '0.00,10.00 1.00,10.00 1.50,10.00 1.50,10.00 1.00,8.00 0.00,4.00',
    ]);
  });

  it('is nothing where the estimate is higher, and breaks at a request of no reported size', () => {
    expect(gapRuns([column(5, [6]), column(5, [7])], same, same)).toEqual([]);
    const broken = [
      column(5, [1]),
      column(5, [1]),
      column(null, [1]),
      column(5, [1]),
      column(5, [1]),
    ];
    expect(gapRuns(broken, same, same)).toHaveLength(2);
  });
});

describe('the palette', () => {
  it('gives every category its own colour, and one kind of mark per colour', () => {
    const fills = Object.values(PALETTE).map((swatch) => swatch.bg);
    expect(new Set(fills).size).toBe(fills.length);
  });
});

/** `counts[i]` requests in run i + 1, `pitch` pixels apart from the axis on. */
function marks(counts: number[], pitch: number, perRun = false) {
  const columns = counts.flatMap((count, run) =>
    Array.from({ length: count }, () => ({ turnNo: run + 1 }) as TrendColumn),
  );
  const x = (i: number) => 44 + i * pitch;
  return runMarks(columns, x, x(columns.length - 1), perRun).map(({ label }) => label);
}

describe('runMarks', () => {
  it('names every run in words where all of them fit', () => {
    expect(marks([10, 10, 10], 10)).toEqual(['words', 'words', 'words']);
  });

  it('names the first in words and the rest by number where they do not', () => {
    expect(marks([8, 4, 8], 10)).toEqual(['words', 'number', 'number']);
  });

  it('leaves out a number with no room of its own', () => {
    expect(marks([1, 1, 20], 10)).toEqual(['words', null, null]);
  });

  it('lets no word run past the plot’s end', () => {
    expect(marks([20, 20, 3], 10)).toEqual(['words', 'number', 'number']);
  });

  it('marks a run between its first request and the one before', () => {
    const columns = [1, 1, 2].map((turnNo) => ({ turnNo }) as TrendColumn);
    const [first, second] = runMarks(columns, (i) => i * 100, 300, false);
    expect([first.place, second.place]).toEqual([0, 150]);
  });
});
