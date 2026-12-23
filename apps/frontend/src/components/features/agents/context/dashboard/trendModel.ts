// The Context Trend's data model. Adapted from bowenliang123/dsh-context `trendChart.tsx`,
// `trendWindow.ts` and `dna.ts` (Apache-2.0, commit 32982aa6aa2c70fbda6b81281de98a72ea625001).
// Recorded categories are an estimate, the observed input is exact, and step times come from
// events.

import type { ContextPointApi, DnaBandsApi } from '@/lib/api/agents';

export type Granularity = 'step' | 'turn';
export type Mode = 'total' | 'delta';

export interface TrendColumn {
  /** The view index of the request this column stands for (a turn: its last). */
  index: number;
  turnNo: number;
  /** Recorded categories (estimate); null when unknown. */
  cats: number[] | null;
  /** Observed input (exact) or its change; null when the size was not reported. */
  observed: number | null;
  window: number | null;
  afterCompaction: boolean;
  stepMs: number | null;
  /** Requests a turn column stands for. */
  requests: number;
}

/** One column per request, or per turn (its last request; its steps summed for time). */
export function trendColumns(points: ContextPointApi[], granularity: Granularity): TrendColumn[] {
  const step = points.map((point) => ({
    index: point.index,
    turnNo: point.turn_no,
    cats: point.categories ?? null,
    observed: point.prompt_tokens,
    window: point.context_window && point.context_window > 0 ? point.context_window : null,
    afterCompaction: point.after_compaction,
    stepMs: point.step_ms ?? null,
    requests: 1,
  }));
  if (granularity === 'step') return step;
  const turns: TrendColumn[] = [];
  for (const column of step) {
    const last = turns.at(-1);
    if (last && last.turnNo === column.turnNo) {
      turns[turns.length - 1] = {
        ...column,
        afterCompaction: last.afterCompaction || column.afterCompaction,
        stepMs: sumKnown(last.stepMs, column.stepMs),
        requests: last.requests + 1,
      };
    } else {
      turns.push(column);
    }
  }
  return turns;
}

function sumKnown(a: number | null, b: number | null): number | null {
  return a === null || b === null ? null : a + b;
}

function difference(value: number | null, before: number | null): number | null {
  return value === null || before === null ? null : value - before;
}

/** Each column's change from the column before; unknown when either side is. */
export function deltaColumns(columns: TrendColumn[]): TrendColumn[] {
  return columns.map((column, i) => {
    const previous = i > 0 ? columns[i - 1] : null;
    return {
      ...column,
      observed: previous ? difference(column.observed, previous.observed) : 0,
      cats:
        previous && column.cats && previous.cats
          ? column.cats.map((value, k) => value - (previous.cats as number[])[k])
          : null,
    };
  });
}

export interface Maxima {
  total: number;
  up: number;
  down: number;
  durationMs: number;
}

/** The y-scale over `from`..`to` (inclusive): the visible window when adaptive. */
export function maxima(columns: TrendColumn[], from = 0, to = columns.length - 1): Maxima {
  const m: Maxima = { total: 1, up: 0, down: 0, durationMs: 0 };
  for (let i = Math.max(0, from); i <= Math.min(to, columns.length - 1); i += 1) {
    const column = columns[i];
    const observed = column.observed ?? 0;
    let up = Math.max(0, observed);
    let down = Math.max(0, -observed);
    let stacked = 0;
    if (column.cats) {
      let cu = 0;
      let cd = 0;
      for (const value of column.cats) {
        if (value > 0) cu += value;
        else cd -= value;
      }
      up = Math.max(up, cu);
      down = Math.max(down, cd);
      stacked = cu;
    }
    m.total = Math.max(m.total, observed, stacked);
    m.up = Math.max(m.up, up);
    m.down = Math.max(m.down, down);
    m.durationMs = Math.max(m.durationMs, column.stepMs ?? 0);
  }
  return m;
}

/** The columns that say how much requests change the context: all but the drops at compactions. */
export function withoutDrops(columns: TrendColumn[]): TrendColumn[] {
  return columns.filter((column) => !(column.afterCompaction && (column.observed ?? 0) < 0));
}

const WINDOW_SCALE_SHARE = 0.1;

/**
 * The scale's top with the reported windows in it, so that their line shows. A window more than ten
 * times the largest request is left above the plot.
 */
export function withWindows(total: number, columns: TrendColumn[]): number {
  return columns.reduce(
    (top, { window }) =>
      window !== null && total >= window * WINDOW_SCALE_SHARE ? Math.max(top, window) : top,
    total,
  );
}

/** Columns in a row that reported the same window. */
export function windowRuns(columns: TrendColumn[]): { from: number; to: number; window: number }[] {
  const runs: { from: number; to: number; window: number }[] = [];
  columns.forEach(({ window }, i) => {
    if (window === null) return;
    const last = runs.at(-1);
    if (last && last.to === i - 1 && last.window === window) last.to = i;
    else runs.push({ from: i, to: i, window });
  });
  return runs;
}

/** The shown columns of each run, which the axis under the plot names. */
export function runSpans(columns: TrendColumn[]): { turnNo: number; from: number; to: number }[] {
  const spans: { turnNo: number; from: number; to: number }[] = [];
  columns.forEach(({ turnNo }, i) => {
    const last = spans.at(-1);
    if (last && last.turnNo === turnNo) last.to = i;
    else spans.push({ turnNo, from: i, to: i });
  });
  return spans;
}

/** Which of the labels at `places`, in pixels, stand at least `apart` from the one before. */
export function spacedLabels(places: number[], apart: number): boolean[] {
  let last = Number.NEGATIVE_INFINITY;
  return places.map((place) => {
    if (place - last < apart) return false;
    last = place;
    return true;
  });
}

/** About four round values from `-down` to `up`, 0 among them. */
export function axisTicks(up: number, down = 0): number[] {
  const rough = Math.max(1, (up + down) / 4);
  const power = 10 ** Math.floor(Math.log10(rough));
  const step = [1, 2, 5, 10].map((n) => n * power).find((n) => n >= rough) ?? rough;
  const ticks: number[] = [];
  for (let i = -Math.floor(down / step); i * step <= up; i += 1) ticks.push(i * step || 0);
  return ticks;
}

/** How many of the latest columns show by default. */
const DEFAULT_COLUMNS = 120;

export function initialWindow(n: number): { from: number; to: number } {
  return { from: Math.max(0, n - DEFAULT_COLUMNS), to: Math.max(0, n - 1) };
}

export function clampWindow(from: number, to: number, n: number): { from: number; to: number } {
  const span = Math.max(1, Math.min(n, to - from + 1));
  const start = Math.max(0, Math.min(from, n - span));
  return { from: start, to: start + span - 1 };
}

/**
 * The column a selected request is shown at: its own by step, or its turn's, which stands for the
 * turn's last request. -1 when the request is not in this chart.
 */
export function columnOf(
  columns: TrendColumn[],
  points: Pick<ContextPointApi, 'index' | 'turn_no'>[],
  selected: number | null,
): number {
  if (selected === null) return -1;
  const exact = columns.findIndex((column) => column.index === selected);
  if (exact >= 0) return exact;
  const point = points.find((candidate) => candidate.index === selected);
  if (!point) return -1;
  return columns.findIndex((column) => column.turnNo === point.turn_no && column.index >= selected);
}

/** The column an arrow key moves to, or -1 when there is nothing to move along. */
export function stepColumn(selectedAt: number, n: number, step: number): number {
  if (n === 0) return -1;
  const from = selectedAt < 0 ? n - 1 : selectedAt;
  return Math.max(0, Math.min(n - 1, from + step));
}

/** Where column `at` sits inside the shown window; -1 when it is outside it. */
export function localOf(at: number, from: number, to: number): number {
  return at >= from && at <= to ? at - from : -1;
}

/** The window moved, at its size, just far enough to show column `at`. */
export function windowAround(
  from: number,
  to: number,
  at: number,
  n: number,
): { from: number; to: number } {
  const shown = clampWindow(from, to, n);
  if (at < 0 || (at >= shown.from && at <= shown.to)) return shown;
  const size = shown.to - shown.from;
  const start = at < shown.from ? at : at - size;
  return clampWindow(start, start + size, n);
}

/**
 * The browsing range before Overview, kept as both columns and turns so that it can be put back on
 * the other granularity.
 */
export interface SavedRange {
  granularity: Granularity;
  fromIndex: number;
  toIndex: number;
  fromTurn: number;
  toTurn: number;
}

export function savedRangeOf(
  columns: TrendColumn[],
  from: number,
  to: number,
  granularity: Granularity,
): SavedRange | null {
  if (columns.length === 0) return null;
  const last = columns.length - 1;
  const first = columns[Math.max(0, Math.min(from, last))];
  const end = columns[Math.max(0, Math.min(to, last))];
  if (!first || !end || first.index > end.index) return null;
  return {
    granularity,
    fromIndex: first.index,
    toIndex: end.index,
    fromTurn: first.turnNo,
    toTurn: end.turnNo,
  };
}

/**
 * Put a saved range back: the same columns, or on another granularity the turns it covered. A range
 * that the retained history no longer covers falls back to the latest columns.
 */
export function restoreBrowsingWindow(
  saved: SavedRange | null,
  columns: TrendColumn[],
  granularity: Granularity,
): { from: number; to: number } {
  const n = columns.length;
  if (!saved || n === 0) return initialWindow(n);
  let from: number;
  let to: number;
  if (granularity === 'step' && saved.granularity === 'step') {
    from = columns.findIndex((column) => column.index >= saved.fromIndex);
    to = lastAtOrBefore(columns, (column) => column.index <= saved.toIndex);
  } else {
    from = columns.findIndex((column) => column.turnNo >= saved.fromTurn);
    to = lastAtOrBefore(columns, (column) => column.turnNo <= saved.toTurn);
  }
  // No overlap with the retained history.
  if (from < 0 || to < 0 || from > to) return initialWindow(n);
  return clampWindow(from, to, n);
}

function lastAtOrBefore(columns: TrendColumn[], fits: (column: TrendColumn) => boolean): number {
  for (let i = columns.length - 1; i >= 0; i -= 1) if (fits(columns[i])) return i;
  return -1;
}

/** Half the width of a request drawn as a column: nothing beside it makes an area with it. */
const ALONE_HALF = 5;

/** The outline of an area: along its top, then back along its bottom. */
function outline(top: [number, number][], bottom: [number, number][]): string {
  const points = [...top, ...bottom.reverse()];
  const column = top.length === 1 ? [-1, 1, 1, -1] : null;
  // One column's outline is a rectangle round its place.
  const around = column ? [top[0], top[0], bottom[0], bottom[0]] : points;
  return around
    .map(
      ([cx, cy], i) =>
        `${(cx + (column ? column[i] * ALONE_HALF : 0)).toFixed(2)},${cy.toFixed(2)}`,
    )
    .join(' ');
}

/** Stacked areas: per category, the polygon points of each unbroken run. */
export function stackedRuns(
  columns: TrendColumn[],
  keys: string[],
  x: (i: number) => number,
  y: (value: number) => number,
): { key: string; polygons: string[] }[] {
  return keys.map((key, k) => {
    const polygons: string[] = [];
    let top: [number, number][] = [];
    let bottom: [number, number][] = [];
    const flush = () => {
      if (top.length > 0) polygons.push(outline(top, bottom));
      top = [];
      bottom = [];
    };
    columns.forEach((column, i) => {
      if (!column.cats) {
        flush();
        return;
      }
      const sign = (column.cats[k] ?? 0) >= 0 ? 1 : -1;
      let base = 0;
      for (let j = 0; j < k; j += 1) {
        const v = column.cats[j] ?? 0;
        if ((v >= 0 ? 1 : -1) === sign) base += v;
      }
      const value = column.cats[k] ?? 0;
      top.push([x(i), y(base + value)]);
      bottom.push([x(i), y(base)]);
    });
    flush();
    return { key, polygons };
  });
}

/**
 * Where the reported input is above the areas: one polygon per unbroken stretch. A stretch ends
 * where the two lines cross, which can be between two columns.
 */
export function gapRuns(
  columns: TrendColumn[],
  x: (i: number) => number,
  y: (value: number) => number,
): string[] {
  const polygons: string[] = [];
  let top: [number, number][] = [];
  let bottom: [number, number][] = [];
  const at = (cx: number, value: number): [number, number] => [cx, y(value)];
  const flush = () => {
    if (top.length > (columns.length === 1 ? 0 : 1)) polygons.push(outline(top, bottom));
    top = [];
    bottom = [];
  };
  let previous: { cx: number; stacked: number; gap: number } | null = null;
  columns.forEach((column, i) => {
    if (!column.cats || column.observed === null) {
      flush();
      previous = null;
      return;
    }
    const cx = x(i);
    const stacked = column.cats.reduce((sum, value) => sum + value, 0);
    const gap = column.observed - stacked;
    if (previous && previous.gap * gap < 0) {
      const part = previous.gap / (previous.gap - gap);
      const crossing = at(
        previous.cx + (cx - previous.cx) * part,
        previous.stacked + (stacked - previous.stacked) * part,
      );
      top.push(crossing);
      bottom.push(crossing);
    }
    if (gap > 0) {
      top.push(at(cx, column.observed));
      bottom.push(at(cx, stacked));
    } else {
      flush();
    }
    previous = { cx, stacked, gap };
  });
  flush();
  return polygons;
}

/** A polyline per unbroken run of known values. */
export function lineRuns(
  values: (number | null)[],
  x: (i: number) => number,
  y: (value: number) => number,
): string[] {
  const runs: string[] = [];
  let run: string[] = [];
  values.forEach((value, i) => {
    if (value === null) {
      if (run.length) runs.push(run.join(' '));
      run = [];
      return;
    }
    run.push(`${x(i).toFixed(2)},${y(value).toFixed(2)}`);
  });
  if (run.length) runs.push(run.join(' '));
  return runs;
}

export type DnaItems = DnaBandsApi['requests'][number]['items'];

/** Items that grew (up) or shrank/left (down) since the previous request, by identity. */
export function dnaDelta(
  items: DnaItems,
  previous: DnaItems | null,
): { up: DnaItems; down: DnaItems } {
  if (!previous) return { up: [], down: [] };
  const before = new Map(previous.map(([key, , tokens]) => [key, tokens] as const));
  const after = new Map(items.map(([key, , tokens]) => [key, tokens] as const));
  const up: DnaItems = [];
  const down: DnaItems = [];
  for (const [key, category, tokens] of items) {
    const change = tokens - (before.get(key) ?? 0);
    if (change > 0) up.push([key, category, change]);
  }
  for (const [key, category, tokens] of previous) {
    const change = (after.get(key) ?? 0) - tokens;
    if (change < 0) down.push([key, category, -change]);
  }
  return { up, down };
}
