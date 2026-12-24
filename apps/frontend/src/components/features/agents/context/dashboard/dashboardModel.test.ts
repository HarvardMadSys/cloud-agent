import { describe, expect, it } from 'vitest';

import type { AgentThreadStatsApi, ContextPointApi, ThreadTimingApi } from '@/lib/api/agents';
import { translate, type TranslationKey } from '@/lib/i18n/translate';
import { basePoint } from './ContextBrowser';
import { TOP_PAIR_PX, TWO_COLUMNS_PX, layoutFor } from './ContextDashboard';
import { shareText } from './DashCard';
import { barSpans } from './PartsBar';
import { timingRows } from './TimingStats';
import { reportedValues } from './TokenStats';
import { coverageOf } from './WindowCard';
import { itemKey, largestItems } from './items';
import { bandAt, stripBands, stripGradient } from './timingModel';
import { FOLDED_KEY, dnaRanges, withFolded } from './useDnaBands';
import {
  clampWindow,
  deltaColumns,
  gapRuns,
  dnaDelta,
  initialWindow,
  lineRuns,
  maxima,
  stackedRuns,
  trendColumns,
  columnOf,
  localOf,
  stepColumn,
  windowAround,
  restoreBrowsingWindow,
  savedRangeOf,
} from './trendModel';

function point(index: number, overrides: Partial<ContextPointApi> = {}): ContextPointApi {
  return {
    index,
    job_id: 'j',
    turn_no: 1,
    attempt_id: 1,
    seq: index + 1,
    event_id: 100 + index,
    at: null,
    prompt_tokens: 1000,
    cache_read_tokens: 0,
    cache_write_tokens: 0,
    uncached_input_tokens: 1000,
    output_tokens: 10,
    context_window: null,
    model: null,
    delta_tokens: null,
    after_compaction: false,
    categories: null,
    step_ms: null,
    usage_id: null,
    ...overrides,
  };
}

const t = (key: TranslationKey, vars?: Record<string, string | number>) =>
  translate('en', key, vars);

describe('barSpans', () => {
  const part = (key: string, value: number) => ({ key, bg: 'b', value });

  it('lays each part after the last, and keeps the place of one worth nothing', () => {
    const spans = barSpans(
      [part('a', 75), part('zero', 0), part('nan', Number.NaN), part('b', 25)],
      0,
    );
    expect(spans.map(({ key, start, pct }) => [key, start, pct])).toEqual([
      ['a', 0, 75],
      ['zero', 75, 0],
      ['nan', 75, 0],
      ['b', 75, 25],
    ]);
  });

  it('draws one part as the whole bar, and nothing for no value', () => {
    expect(barSpans([part('a', 3)], 0)).toMatchObject([{ start: 0, pct: 100 }]);
    expect(barSpans([part('a', 0)], 0)).toEqual([]);
  });

  it('leaves the rest of a larger whole empty', () => {
    expect(barSpans([part('a', 20), part('b', 30)], 100).map(({ pct }) => pct)).toEqual([20, 30]);
  });

  it('draws a tiny part long enough to see, at the cost of the long ones', () => {
    const spans = barSpans([part('tiny', 1), part('big', 999)], 0, 2);
    expect(spans[0].pct).toBe(2);
    expect(spans[1].pct).toBeCloseTo(98);
    expect(spans[1].start).toBe(2);
  });
});

describe('shareText', () => {
  it('never rounds a positive share to 0%', () => {
    expect(shareText(1, 1000)).toBe('<1%');
    expect(shareText(0, 1000)).toBe('0%');
    expect(shareText(5, 0)).toBe('0%');
    expect(shareText(333, 1000)).toBe('33%');
  });
});

describe('coverageOf', () => {
  const parts = (user: number, results: number) => [
    { key: 'user', tokens: user },
    { key: 'tool_results', tokens: results },
  ];

  it('hatches what no record explains, without sizing it', () => {
    const coverage = coverageOf(parts(100, 300), 1000)!;
    expect(coverage.estimate).toBe(400);
    expect(coverage.exceeds).toBe(false);
    expect(coverage.parts.map((part) => part.widthPct)).toEqual([10, 30]);
    expect(coverage.uncoveredPct).toBeCloseTo(60);
  });

  it('scales to the estimate when it exceeds the observed input, with no hatch', () => {
    const coverage = coverageOf(parts(600, 600), 1000)!;
    expect(coverage.exceeds).toBe(true);
    expect(coverage.uncoveredPct).toBe(0);
    expect(coverage.parts.map((part) => part.widthPct)).toEqual([50, 50]);
  });

  it('draws the parts alone when the input’s size was not reported', () => {
    const coverage = coverageOf(parts(100, 300), null)!;
    expect(coverage.exceeds).toBe(false);
    expect(coverage.uncoveredPct).toBe(0);
    expect(coverage.parts.map((part) => part.widthPct)).toEqual([25, 75]);
  });

  it('stands for the reported window, with what is left of it empty', () => {
    const coverage = coverageOf(parts(100, 300), 1000, 2000)!;
    expect(coverage.scale).toBe(2000);
    expect(coverage.parts.map((part) => part.widthPct)).toEqual([5, 15]);
    expect(coverage.uncoveredPct).toBeCloseTo(30);
    // A request larger than its window is drawn whole.
    expect(coverageOf(parts(100, 300), 3000, 2000)!.scale).toBe(3000);
  });

  it('has no track when no part has a size, and draws no empty part', () => {
    expect(coverageOf([], 1000)).toBeNull();
    expect(coverageOf(parts(0, 0), 1000)).toBeNull();
    expect(coverageOf(parts(0, 500), 1000)!.parts.map((part) => part.key)).toEqual([
      'tool_results',
    ]);
  });
});

describe('trend model', () => {
  const points = [
    point(0, { turn_no: 1, prompt_tokens: 100, categories: [10, 20] }),
    point(1, { turn_no: 1, prompt_tokens: 300, categories: [30, 40], step_ms: 500 }),
    point(2, { turn_no: 2, prompt_tokens: 200, categories: null, after_compaction: true }),
    point(3, { turn_no: 2, prompt_tokens: 250, categories: [5, 60] }),
  ];
  it('takes step time from the events', () => {
    const columns = trendColumns(points, 'step');
    expect(columns.map((c) => c.stepMs)).toEqual([null, 500, null, null]);
  });

  it('stands a turn for its last request, summing time only when all of it is known', () => {
    const turns = trendColumns(points, 'turn');
    expect(turns.map((c) => [c.index, c.observed, c.requests])).toEqual([
      [1, 300, 2],
      [3, 250, 2],
    ]);
    expect(turns[1].afterCompaction).toBe(true);
    expect(turns[0].cats).toEqual([30, 40]);
  });

  it('changes are unknown where either side is', () => {
    const delta = deltaColumns(trendColumns(points, 'step'));
    expect(delta.map((c) => c.observed)).toEqual([0, 200, -100, 50]);
    expect(delta.map((c) => c.cats)).toEqual([null, [20, 20], null, null]);
  });

  it('scales to the visible window when adaptive', () => {
    const columns = trendColumns(points, 'step');
    expect(maxima(columns).total).toBe(300);
    expect(maxima(columns, 2, 3).total).toBe(250);
    expect(maxima(columns).durationMs).toBe(500);
    const delta = maxima(deltaColumns(columns));
    expect(delta.up).toBe(200);
    expect(delta.down).toBe(100);
  });

  it('leaves a gap where a request’s size was not reported, and never draws it as 0', () => {
    const columns = trendColumns(
      points.map((each, i) => (i === 1 ? { ...each, prompt_tokens: null } : each)),
      'step',
    );
    expect(columns.map((column) => column.observed)).toEqual([100, null, 200, 250]);
    expect(deltaColumns(columns).map((column) => column.observed)).toEqual([0, null, null, 50]);
    expect(maxima(columns).total).toBe(250);
    // The areas are still drawn there; nothing says how much more the request held.
    expect(maxima(columns, 1, 1).total).toBe(70);
    expect(gapRuns(columns.slice(0, 2), Number, Number)).toEqual([]);
    expect(trendColumns(points.slice(0, 2), 'turn')[0].observed).toBe(300);
  });

  it('has no gap for a request on its own whose parts reach what was reported', () => {
    const alone = (observed: number | null, categories: number[] | null) =>
      gapRuns(
        trendColumns([point(0, { prompt_tokens: observed, categories })], 'step'),
        Number,
        Number,
      );
    expect(alone(100, [60, 40])).toEqual([]);
    expect(alone(100, null)).toEqual([]);
    expect(alone(null, [60])).toEqual([]);
    expect(alone(100, [60])).toHaveLength(1);
  });

  it('opens on the latest columns and keeps a moved window in range', () => {
    expect(initialWindow(130)).toEqual({ from: 10, to: 129 });
    expect(initialWindow(3)).toEqual({ from: 0, to: 2 });
    expect(clampWindow(8, 12, 10)).toEqual({ from: 5, to: 9 });
    expect(clampWindow(-3, 1, 10)).toEqual({ from: 0, to: 4 });
  });

  it('remembers the browsing range, and puts it back after the whole history', () => {
    const steps = trendColumns(
      Array.from({ length: 130 }, (_, i) => point(i, { turn_no: 1 + Math.floor(i / 10) })),
      'step',
    );
    const saves = savedRangeOf(steps, 10, 129, 'step')!;
    expect(saves).toMatchObject({ fromIndex: 10, toIndex: 129, fromTurn: 2, toTurn: 13 });
    expect(restoreBrowsingWindow(saves, steps, 'step')).toEqual({ from: 10, to: 129 });
    // Requests appended meanwhile stay outside the restored range.
    const grewPoints = Array.from({ length: 135 }, (_, i) =>
      point(i, { turn_no: 1 + Math.floor(i / 10) }),
    );
    const grown = trendColumns(grewPoints, 'step');
    expect(restoreBrowsingWindow(saves, grown, 'step')).toEqual({ from: 10, to: 129 });
    // A different granularity restores the turns the range covered.
    const turns = trendColumns(grewPoints, 'turn');
    expect(restoreBrowsingWindow(saves, turns, 'turn')).toEqual({ from: 1, to: 12 });
  });

  it('falls back to the latest columns when the saved range is gone', () => {
    const steps = trendColumns(
      Array.from({ length: 200 }, (_, i) => point(i, { turn_no: 1 + i })),
      'step',
    );
    expect(restoreBrowsingWindow(null, steps, 'step')).toEqual(initialWindow(200));
    expect(restoreBrowsingWindow(savedRangeOf(steps, 0, 3, 'step'), [], 'step')).toEqual({
      from: 0,
      to: 0,
    });
    const kept = savedRangeOf(steps, 2, 4, 'step')!;
    // 195 retained columns, all after the saved range: the latest 120, not all.
    expect(restoreBrowsingWindow(kept, steps.slice(5), 'step')).toEqual(initialWindow(195));
    expect(restoreBrowsingWindow(kept, steps.slice(0, 2), 'step')).toEqual(initialWindow(2));
    expect(restoreBrowsingWindow(kept, steps.slice(3), 'step')).toEqual({ from: 0, to: 1 });
  });

  it('resolves a selected request to its own column, or its containing turn column', () => {
    const points = [
      { index: 0, turn_no: 1 },
      { index: 1, turn_no: 1 },
      { index: 2, turn_no: 2 },
      { index: 3, turn_no: 2 },
    ] as ContextPointApi[];
    const steps = trendColumns(points, 'step');
    const turns = trendColumns(points, 'turn');
    // Step: the exact request. Turn: the column of the turn containing it,
    // whose own index is that turn's last request.
    expect(columnOf(steps, points, 1)).toBe(1);
    expect(columnOf(turns, points, 1)).toBe(0);
    expect(columnOf(turns, points, 3)).toBe(1);
    expect(columnOf(turns, points, 2)).toBe(1);
    expect(columnOf(turns, points, 9)).toBe(-1);
    expect(columnOf(turns, points, null)).toBe(-1);
  });

  it('moves one column with the arrow keys, and nowhere on an empty chart', () => {
    expect(stepColumn(3, 10, 1)).toBe(4);
    expect(stepColumn(3, 10, -1)).toBe(2);
    expect(stepColumn(0, 10, -1)).toBe(0);
    expect(stepColumn(9, 10, 1)).toBe(9);
    expect(stepColumn(-1, 10, 1)).toBe(9);
    expect(stepColumn(-1, 10, -1)).toBe(8);
    expect(stepColumn(-1, 0, 1)).toBe(-1);
  });

  it('locates the shown column inside the window, or -1 outside it', () => {
    expect(localOf(12, 10, 20)).toBe(2);
    expect(localOf(10, 10, 20)).toBe(0);
    expect(localOf(9, 10, 20)).toBe(-1);
    expect(localOf(21, 10, 20)).toBe(-1);
    expect(localOf(-1, 10, 20)).toBe(-1);
  });

  it('moves the window just far enough to show a selection made elsewhere', () => {
    expect(windowAround(10, 19, 15, 100)).toEqual({ from: 10, to: 19 });
    expect(windowAround(10, 19, 3, 100)).toEqual({ from: 3, to: 12 });
    expect(windowAround(10, 19, 40, 100)).toEqual({ from: 31, to: 40 });
    expect(windowAround(10, 19, 99, 100)).toEqual({ from: 90, to: 99 });
    expect(windowAround(10, 19, -1, 100)).toEqual({ from: 10, to: 19 });
  });

  it('breaks an area where a request has no recorded categories', () => {
    const columns = trendColumns(points, 'step');
    const runs = stackedRuns(
      columns,
      ['user', 'tool_results'],
      (i) => i * 10,
      (v) => -v,
    );
    expect(runs[0].polygons).toHaveLength(2);
    expect(runs[1].polygons[0].split(' ')[0]).toBe('0.00,-30.00');
    expect(
      lineRuns(
        [1, null, 2, 3],
        (i) => i,
        (v) => v,
      ),
    ).toEqual(['0.00,1.00', '2.00,2.00 3.00,3.00']);
  });

  it('counts a DNA change by item identity', () => {
    const before: [string, string, number][] = [
      ['e1', 'user', 10],
      ['e2', 'tool_results', 50],
    ];
    const after: [string, string, number][] = [
      ['e1', 'user', 10],
      ['e3', 'assistant', 20],
    ];
    expect(dnaDelta(after, before)).toEqual({
      up: [['e3', 'assistant', 20]],
      down: [['e2', 'tool_results', 50]],
    });
    expect(dnaDelta(after, null)).toEqual({ up: [], down: [] });
  });
});

describe('timing strip', () => {
  const segments: ThreadTimingApi['segments'] = [
    { kind: 'reasoning', start_ms: 0, end_ms: 100 },
    { kind: 'text', start_ms: 100, end_ms: 400 },
    { kind: 'tools', start_ms: 5000, end_ms: 5600 },
    { kind: 'unsplit', start_ms: 7000, end_ms: 7000 },
  ];

  it('lays segments end to end without the gaps between them', () => {
    const { bands, total } = stripBands(segments);
    expect(total).toBe(1000);
    expect(bands.map((b) => [b.kind, b.leftPct, b.widthPct])).toEqual([
      ['reasoning', 0, 10],
      ['text', 10, 30],
      ['tools', 40, 60],
    ]);
    expect(bandAt(bands, 0)).toBe(0);
    expect(bandAt(bands, 39.9)).toBe(1);
    expect(bandAt(bands, 99)).toBe(2);
  });

  it('dims all but the focused kind in the gradient', () => {
    const { bands } = stripBands(segments);
    const gradient = stripGradient(bands, 'text');
    expect(gradient).toContain('transparent 0.0000% 10.0000%');
    expect(gradient).toContain('% 40.0000%');
    expect(gradient.match(/transparent/g)).toHaveLength(2);
  });
});

describe('timingRows', () => {
  function timing(overrides: Partial<ThreadTimingApi> = {}): ThreadTimingApi {
    return {
      active_ms: 1000,
      totals: {
        reasoning: 0,
        text: 0,
        toolarg: 0,
        tools: 400,
        unsplit: 500,
      },
      executions: 1,
      tool_calls: 1,
      tool_calls_unpaired: 0,
      blocks: {},
      segments: [],
      segments_merged: false,
      ...overrides,
    };
  }

  it('lists unmeasured splits as not recorded, never as 0', () => {
    const rows = timingRows(timing(), t, null);
    expect(rows.find((row) => row.key === 'reasoning')?.count).toBe('not recorded');
    expect(rows.find((row) => row.key === 'tools')?.pct).toBe('40%');
  });

  it('shows a measured split with its share', () => {
    const rows = timingRows(
      timing({
        blocks: { reasoning: 1 },
        totals: { reasoning: 200, text: 0, toolarg: 0, tools: 400, unsplit: 400 },
      }),
      t,
      null,
    );
    expect(rows.map((row) => row.key)).toEqual(['reasoning', 'tools', 'unsplit']);
    expect(rows[0].pct).toBe('20%');
    expect(rows[0].count).not.toBe('not recorded');
  });
});

describe('reportedValues', () => {
  const stats = (overrides: Partial<AgentThreadStatsApi>): AgentThreadStatsApi => ({
    thread_id: 't',
    turns: 2,
    tool_calls: 0,
    failed_tool_calls: 0,
    wall_seconds: 0,
    model_seconds: 0,
    tool_seconds: 0,
    first_output_seconds: null,
    input_tokens: 1000,
    output_tokens: 50,
    cache_read_tokens: 700,
    cache_write_tokens: 100,
    uncached_input_tokens: 200,
    cache_hit_ratio: 0.7,
    output_tokens_per_second: null,
    tokens_source: 'runtime',
    ...overrides,
  });

  it('splits input into cache reads, writes and the uncached rest', () => {
    const reported = reportedValues(stats({}));
    expect(reported?.parts.map(([key]) => key)).toEqual([
      'uncached',
      'cache_read',
      'cache_write',
      'output',
    ]);
    expect(reported?.values).toEqual({
      uncached: 200,
      cache_read: 700,
      cache_write: 100,
      output: 50,
    });
  });

  it('takes a missing cache write as none, as the split already did', () => {
    expect(reportedValues(stats({ cache_write_tokens: null }))?.values.cache_write).toBe(0);
  });

  it('shows the raw input when the counters cannot be split by cache', () => {
    const reported = reportedValues(
      stats({ uncached_input_tokens: null, cache_read_tokens: null, cache_hit_ratio: null }),
    );
    expect(reported?.parts.map(([key]) => key)).toEqual(['input', 'output']);
    expect(reported?.values).toEqual({ input: 1000, output: 50 });
  });

  it('keeps a count the agent did not report as null, never 0', () => {
    expect(reportedValues(stats({ output_tokens: null }))?.values.output).toBeNull();
  });

  it('has nothing to draw when the agent reports no counts', () => {
    expect(
      reportedValues(
        stats({
          tokens_source: 'unavailable',
          input_tokens: null,
          output_tokens: null,
          cache_read_tokens: null,
          cache_write_tokens: null,
          uncached_input_tokens: null,
        }),
      ),
    ).toBeNull();
  });
});

describe('browser helpers', () => {
  it('keys an item by its stored event, or by its turn prompt', () => {
    const entry = { event_id: 7, job_id: 'j' } as Parameters<typeof itemKey>[0];
    expect(itemKey(entry)).toBe('e7');
    expect(itemKey({ ...entry, event_id: null })).toBe('pj');
  });

  it('lists the largest items of a request that carries more than the list holds', () => {
    const item = (tokens: number) =>
      ({ event_id: tokens, job_id: 'j', tokens }) as Parameters<typeof itemKey>[0];
    const sizes = [3, 90, 0, 40, 7, 60, 12];
    expect(largestItems(sizes.map(item)).map(({ tokens }) => tokens)).toEqual([90, 60, 40, 12, 7]);
    expect(largestItems(sizes.slice(0, 5).map(item))).toEqual([]);
  });

  it('compares with the previous request, or the previous turn’s last', () => {
    const points = [
      point(0, { turn_no: 1 }),
      point(1, { turn_no: 1 }),
      point(2, { turn_no: 2 }),
      point(3, { turn_no: 2 }),
    ];
    expect(basePoint(points, points[3], 'step')?.index).toBe(2);
    expect(basePoint(points, points[3], 'turn')?.index).toBe(1);
    expect(basePoint(points, points[1], 'turn')).toBeNull();
    expect(basePoint(points, points[0], 'step')).toBeNull();
  });
});

describe('layoutFor', () => {
  it('uses two columns at a wide panel, a top pair at ~850px sidebar width', () => {
    expect(layoutFor(1100)).toBe('wide');
    expect(layoutFor(TWO_COLUMNS_PX)).toBe('wide');
    expect(layoutFor(800)).toBe('wide');
    expect(layoutFor(TWO_COLUMNS_PX - 1)).toBe('medium');
    expect(layoutFor(TOP_PAIR_PX)).toBe('medium');
    expect(layoutFor(400)).toBe('narrow');
  });
});

describe('dnaRanges', () => {
  it('covers scattered missing requests in reads of at most 60', () => {
    expect(dnaRanges([])).toEqual([]);
    expect(dnaRanges([5, 3, 4])).toEqual([[3, 5]]);
    const missing = [...Array(11).keys(), ...Array.from({ length: 51 }, (_, i) => 50 + i)];
    const ranges = dnaRanges(missing);
    expect(ranges).toEqual([
      [0, 59],
      [60, 100],
    ]);
    for (const [from, to] of ranges) expect(to - from).toBeLessThan(60);
  });
});

describe('withFolded', () => {
  it('keeps a column its size: folded earliest items become one band at its base', () => {
    const request = {
      index: 4,
      event_id: 9,
      items: [['e1', 'user', 5]] as [string, string, number][],
    };
    expect(withFolded({ ...request, folded_tokens: 0 })).toEqual([['e1', 'user', 5]]);
    expect(withFolded({ ...request, folded_tokens: 4200 })).toEqual([
      [FOLDED_KEY, FOLDED_KEY, 4200],
      ['e1', 'user', 5],
    ]);
  });
});
