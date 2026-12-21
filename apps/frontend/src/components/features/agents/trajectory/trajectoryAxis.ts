// The overview's axis: where its ticks go and what each says.
//
// In `steps` a tick counts the steps before it. In `time` a tick says how long
// after the run's first recorded instant its place is, on the real clock: a
// compressed projection removed time at each break, so past a break the
// labels go on from the time that was removed, and each segment between
// breaks gets ticks of its own.

import { formatDuration } from '@/lib/metricFormat';
import type { DomainRange, TimelineModel } from './trajectoryTimeline';

export interface AxisTick {
  /** The domain value the tick stands at. */
  at: number;
  label: string;
}

/** About this many ticks across the visible window. */
const TARGET_TICKS = 5;

const DAY_MS = 86_400_000;

/** Tick intervals in `time`, the ones a clock is read in. */
const TIME_INTERVALS_MS = [
  1,
  2,
  5,
  10,
  20,
  50,
  100,
  200,
  500,
  1_000,
  2_000,
  5_000,
  10_000,
  15_000,
  30_000,
  60_000,
  120_000,
  300_000,
  600_000,
  900_000,
  1_800_000,
  3_600_000,
  7_200_000,
  10_800_000,
  21_600_000,
  43_200_000,
  DAY_MS,
];

/** The smallest of 1, 2 or 5 times a power of ten that is at least `raw`. */
function countInterval(raw: number): number {
  const magnitude = 10 ** Math.floor(Math.log10(Math.max(1, raw)));
  return [1, 2, 5, 10].map((factor) => factor * magnitude).find((value) => value >= raw) ?? raw;
}

function timeInterval(raw: number): number {
  return TIME_INTERVALS_MS.find((value) => value >= raw) ?? Math.ceil(raw / DAY_MS) * DAY_MS;
}

/** Multiples of `interval` from `low` to `high`, both included. */
function multiples(low: number, high: number, interval: number): number[] {
  const values: number[] = [];
  for (let index = Math.ceil(low / interval); index * interval <= high; index += 1) {
    values.push(index * interval);
  }
  return values;
}

function stepTicks(window: DomainRange): AxisTick[] {
  const interval = countInterval((window.end - window.start) / TARGET_TICKS);
  return multiples(window.start, window.end, interval).map((at) => ({ at, label: String(at) }));
}

/** The recorded time a compressed projection removed before a domain value. */
function removedBefore(model: TimelineModel, at: number): number {
  return model.breaks
    .filter((gap) => gap.at <= at)
    .reduce((total, gap) => total + gap.removedMs, 0);
}

function timeTicks(model: TimelineModel, window: DomainRange): AxisTick[] {
  const span = window.end - window.start;
  const interval = timeInterval(span / TARGET_TICKS);
  const edges = [
    window.start,
    ...model.breaks.map((gap) => gap.at).filter((at) => at > window.start && at < window.end),
    window.end,
  ];
  const ticks: AxisTick[] = [];
  for (let index = 0; index + 1 < edges.length; index += 1) {
    const offset = removedBefore(model, (edges[index] + edges[index + 1]) / 2) - model.start;
    for (const real of multiples(edges[index] + offset, edges[index + 1] + offset, interval)) {
      ticks.push({ at: real - offset, label: real === 0 ? '0' : (formatDuration(real) ?? '') });
    }
  }
  // Ticks either side of a break can land close together; the earlier one stays.
  const spacing = span / (TARGET_TICKS * 2);
  const kept: AxisTick[] = [];
  for (const tick of ticks) {
    const last = kept.at(-1);
    if (last === undefined || tick.at - last.at >= spacing) kept.push(tick);
  }
  return kept;
}

/** The ticks of the visible window of a projection. */
export function axisTicks(model: TimelineModel, window: DomainRange): AxisTick[] {
  return model.mode === 'time' ? timeTicks(model, window) : stepTicks(window);
}
