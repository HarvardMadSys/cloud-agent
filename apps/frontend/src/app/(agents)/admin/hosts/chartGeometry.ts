// The series a capacity chart plots and the geometry `CapacityChart.tsx` draws
// it with, as pure functions that are tested directly instead of through a
// rendered chart.

import type { AgentHostCapacityPoint } from '@/lib/api/admin';

import { formatGibPair, formatPercentTenth, formatUtcTimestamp } from './capacity';

// ── Series ─────────────────────────────────────────────────────────────

export type CapacityMetric = 'cpu' | 'memory';

interface CapacitySeriesPoint {
  /** ISO-8601 UTC; the start of the minute this point belongs to. */
  bucketAt: string;
  /** ISO-8601 UTC of the observation, or null for a minute nobody observed. */
  sampledAt: string | null;
  /** The percentage the curve plots, or null where there is nothing to plot. */
  value: number | null;
  /**
   * Points are joined only while this is unchanged: a reboot, a CPU hotplug
   * or a memory resize makes the series a different machine's, and a line
   * across it would be a claim nobody made.
   */
  groupKey: string | null;
  /** An extra fact for the tooltip, e.g. `42 / 128 GiB`. */
  detail: string | null;
}

/** The points one chart plots, from the history the server returned. */
export function capacitySeries(
  points: AgentHostCapacityPoint[],
  metric: CapacityMetric,
): CapacitySeriesPoint[] {
  return points.map((point) => {
    if (metric === 'cpu') {
      return {
        bucketAt: point.bucket_at,
        sampledAt: point.sampled_at,
        value: point.cpu_percent,
        groupKey: `${point.linux_boot_id ?? ''}|${point.cpu_logical_count ?? ''}`,
        detail: null,
      };
    }
    return {
      bucketAt: point.bucket_at,
      sampledAt: point.sampled_at,
      value: point.memory_used_percent,
      groupKey: `${point.linux_boot_id ?? ''}|${point.memory_total_bytes ?? ''}`,
      detail: formatGibPair(point.memory_used_bytes, point.memory_total_bytes),
    };
  });
}

function isObservedPoint(point: CapacitySeriesPoint): boolean {
  return (
    point.sampledAt !== null &&
    point.value !== null &&
    Number.isFinite(point.value) &&
    Number.isFinite(Date.parse(point.bucketAt))
  );
}

/**
 * The tooltip for one observed point: `2026-09-11 12:34 UTC · CPU 37.2%`.
 *
 * The instant shown is the observation's own, not the bucket's: the server
 * keeps the real sampled time so that a minute's number is never presented as
 * having been taken exactly on the minute.
 */
export function formatPointTooltip(metric: CapacityMetric, point: CapacitySeriesPoint): string {
  const stamp = formatUtcTimestamp(point.sampledAt ?? point.bucketAt);
  const label = metric === 'cpu' ? 'CPU' : 'Memory';
  const value = formatPercentTenth(point.value) ?? '';
  const detail = metric === 'memory' && point.detail ? ` · ${point.detail}` : '';
  return `${stamp} · ${label} ${value}${detail}`;
}

// ── Chart geometry ─────────────────────────────────────────────────────

/** SVG user units. The chart scales to its container; these set the aspect. */
interface ChartView {
  width: number;
  height: number;
  left: number;
  right: number;
  top: number;
  bottom: number;
}

// Flat on purpose: the y axis is fixed at 0-100, so a machine at 8% draws near
// the baseline and everything above it is the empty headroom that says so. A
// tall box turns that headroom into most of the panel and reads as a chart that
// failed to load. `bottom` clears the tick labels and the axis title under
// them; `left` clears "100%", the widest thing in the y-axis label column.
export const CHART_VIEW: ChartView = {
  width: 520,
  height: 148,
  left: 44,
  right: 12,
  top: 8,
  bottom: 30,
};

const CHART_PLOT_WIDTH = CHART_VIEW.width - CHART_VIEW.left - CHART_VIEW.right;
export const CHART_PLOT_HEIGHT = CHART_VIEW.height - CHART_VIEW.top - CHART_VIEW.bottom;
/** Y grid lines; 0-100 is fixed so two charts can be read against each other. */
export const CHART_Y_TICKS = [0, 25, 50, 75, 100];

/** Where an instant falls on the axis. The axis spans `since`..`until`, so a
 * gap occupies its true width instead of being closed up. */
export function chartXForTime(atMs: number, sinceMs: number, untilMs: number): number {
  if (!Number.isFinite(atMs) || !Number.isFinite(sinceMs) || !Number.isFinite(untilMs)) {
    return CHART_VIEW.left;
  }
  if (untilMs <= sinceMs) return CHART_VIEW.left;
  const ratio = Math.min(1, Math.max(0, (atMs - sinceMs) / (untilMs - sinceMs)));
  return CHART_VIEW.left + ratio * CHART_PLOT_WIDTH;
}

/** Where a percentage falls vertically. Fixed 0-100: a value is drawn where it
 * is, not where it ranks among the window's values. */
export function chartYForValue(value: number): number {
  const ratio = Math.min(1, Math.max(0, value / 100));
  return CHART_VIEW.top + (1 - ratio) * CHART_PLOT_HEIGHT;
}

interface PlottedPoint {
  point: CapacitySeriesPoint;
  value: number;
  x: number;
  y: number;
}

interface ChartGeometry {
  /** Every observed point, in time order; the keyboard and pointer walk this. */
  points: PlottedPoint[];
  /** Contiguous runs of observed points. Each run is one polyline. */
  segments: PlottedPoint[][];
  plotLeft: number;
  plotRight: number;
  plotTop: number;
  plotBottom: number;
}

/**
 * Map a series onto the chart, splitting it wherever the record breaks.
 *
 * A break is any of: a minute nobody observed, a value the source could not
 * measure, a jump in the bucket grid larger than the resolution (the server
 * fills every bucket, so this only happens on a truncated response), or a
 * change of `groupKey` — a reboot or a resized machine. Nothing here
 * interpolates: a break is a break, and the chart draws two lines rather than
 * one that crosses a period it has no data for.
 */
export function chartGeometry(
  series: CapacitySeriesPoint[],
  sinceIso: string,
  untilIso: string,
  resolutionSeconds = 60,
): ChartGeometry {
  const sinceMs = Date.parse(sinceIso);
  const untilMs = Date.parse(untilIso);
  const points: PlottedPoint[] = [];
  const segments: PlottedPoint[][] = [];
  let current: PlottedPoint[] = [];
  let previousAtMs: number | null = null;
  let previousGroup: string | null = null;

  const flush = (): void => {
    if (current.length > 0) segments.push(current);
    current = [];
  };

  for (const point of series) {
    const atMs = Date.parse(point.bucketAt);
    if (!isObservedPoint(point)) {
      flush();
      previousAtMs = null;
      previousGroup = null;
      continue;
    }
    const value = point.value as number;
    const jumped = previousAtMs !== null && atMs - previousAtMs > resolutionSeconds * 1500;
    const changedHost =
      previousGroup !== null && point.groupKey !== null && point.groupKey !== previousGroup;
    if (jumped || changedHost) flush();
    const plotted: PlottedPoint = {
      point,
      value,
      x: chartXForTime(atMs, sinceMs, untilMs),
      y: chartYForValue(value),
    };
    current.push(plotted);
    points.push(plotted);
    previousAtMs = atMs;
    previousGroup = point.groupKey;
  }
  flush();

  return {
    points,
    segments,
    plotLeft: CHART_VIEW.left,
    plotRight: CHART_VIEW.left + CHART_PLOT_WIDTH,
    plotTop: CHART_VIEW.top,
    plotBottom: CHART_VIEW.top + CHART_PLOT_HEIGHT,
  };
}

/** The observed point nearest a position on the axis, or -1 for none. */
export function nearestPointIndex(points: PlottedPoint[], x: number): number {
  let nearest = -1;
  let best = Number.POSITIVE_INFINITY;
  for (let index = 0; index < points.length; index += 1) {
    const distance = Math.abs(points[index].x - x);
    if (distance < best) {
      best = distance;
      nearest = index;
    }
  }
  return nearest;
}

/**
 * A pointer's x in SVG user units.
 *
 * The chart keeps its aspect ratio, so a container whose shape differs from
 * the viewBox's letterboxes the drawing: the scale is the smaller of the two
 * ratios and the drawing is centred on the other axis. Reading the scale off
 * the width alone would put every tooltip in the wrong place as soon as the
 * panel is wide, which is the only time it is read.
 */
export function svgXFromClientX(
  rect: { left: number; width: number; height: number },
  clientX: number,
): number {
  if (!(rect.width > 0) || !(rect.height > 0)) return CHART_VIEW.left;
  const scale = Math.min(rect.width / CHART_VIEW.width, rect.height / CHART_VIEW.height);
  if (!(scale > 0)) return CHART_VIEW.left;
  const offset = (rect.width - CHART_VIEW.width * scale) / 2;
  const x = (clientX - rect.left - offset) / scale;
  return Math.min(CHART_VIEW.width, Math.max(0, x));
}

interface ChartGap {
  key: string;
  startX: number;
  endX: number;
  /** Buckets in the run. */
  minutes: number;
}

/**
 * Unobserved runs *inside* the observed range, for the `No data` annotation.
 *
 * A span runs from the last observation before the hole to the first one after
 * it — the stretch of axis with no line on it, which is what the label names.
 *
 * Leading and trailing empty buckets are deliberately not gaps: they are where
 * collection had not started, or has stopped, and the panel calls those
 * `History is accumulating` and `stale`. Calling them "no data" would name the
 * chart's own edge the same as an outage in the middle of it.
 */
export function gapSpans(
  series: CapacitySeriesPoint[],
  sinceIso: string,
  untilIso: string,
): ChartGap[] {
  const first = series.findIndex(isObservedPoint);
  if (first < 0) return [];
  let last = -1;
  for (let index = series.length - 1; index >= 0; index -= 1) {
    if (isObservedPoint(series[index])) {
      last = index;
      break;
    }
  }
  const sinceMs = Date.parse(sinceIso);
  const untilMs = Date.parse(untilIso);
  const xAt = (index: number): number =>
    chartXForTime(Date.parse(series[index].bucketAt), sinceMs, untilMs);
  const gaps: ChartGap[] = [];
  let runStart = -1;
  for (let index = first; index <= last; index += 1) {
    if (isObservedPoint(series[index])) {
      if (runStart >= 0) {
        gaps.push({
          key: series[runStart].bucketAt,
          startX: xAt(runStart - 1),
          endX: xAt(index),
          minutes: index - runStart,
        });
        runStart = -1;
      }
      continue;
    }
    if (runStart < 0) runStart = index;
  }
  if (runStart >= 0) {
    gaps.push({
      key: series[runStart].bucketAt,
      startX: xAt(runStart - 1),
      endX: xAt(last),
      minutes: last - runStart + 1,
    });
  }
  return gaps;
}

export function observedPointCount(series: CapacitySeriesPoint[]): number {
  return series.reduce((count, point) => count + (isObservedPoint(point) ? 1 : 0), 0);
}

/** The highest value observed in the window — never called a peak. */
export function highestObserved(series: CapacitySeriesPoint[]): number | null {
  let highest: number | null = null;
  for (const point of series) {
    if (!isObservedPoint(point)) continue;
    const value = point.value as number;
    if (highest === null || value > highest) highest = value;
  }
  return highest;
}

/**
 * True when the window reaches back further than the record does.
 *
 * Either nothing has been observed yet, or the earliest observation is more
 * than one bucket after the window opened — which is what a deployment that
 * started ten minutes ago answers to a request for a day. The panel says
 * `History is accumulating` and draws the part that exists.
 */
export function historyIsAccumulating(
  series: CapacitySeriesPoint[],
  sinceIso: string,
  resolutionSeconds: number,
): boolean {
  const first = series.findIndex(isObservedPoint);
  if (first < 0) return true;
  const sinceMs = Date.parse(sinceIso);
  const firstMs = Date.parse(series[first].bucketAt);
  if (!Number.isFinite(sinceMs) || !Number.isFinite(firstMs)) return false;
  return firstMs - sinceMs > resolutionSeconds * 1000;
}

/** A sentence describing the curve, for a reader who cannot see it. */
export function chartSummaryText(
  metric: CapacityMetric,
  series: CapacitySeriesPoint[],
  sinceIso: string,
  untilIso: string,
): string {
  const label = metric === 'cpu' ? 'CPU usage' : 'Memory usage';
  const window = `${formatUtcTimestamp(sinceIso)} to ${formatUtcTimestamp(untilIso)}`;
  const observed = observedPointCount(series);
  if (observed === 0) return `${label} from ${window}: no observations in this range.`;
  const parts = [`${observed} of ${series.length} minutes observed`];
  const highest = highestObserved(series);
  if (highest !== null) parts.push(`highest observed ${formatPercentTenth(highest)}`);
  const gaps = gapSpans(series, sinceIso, untilIso).length;
  parts.push(gaps === 0 ? 'no gaps' : gaps === 1 ? '1 gap' : `${gaps} gaps`);
  return `${label} from ${window}: ${parts.join(', ')}.`;
}
