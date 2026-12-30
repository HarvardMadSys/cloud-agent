// The overview's axis: where its ticks go and what each says. In `steps` a tick counts the steps
// before it. In `time` a tick says how long after the run's first recorded instant its place is on
// the real clock, the time a compressed projection removed included. The labels are placed for the
// width that the axis has.

import { wholeDuration } from '@/lib/metricFormat';
import type { DomainRange, TimelineModel } from './trajectoryTimeline';

export interface AxisTick {
  at: number;
  label: string;
}

/** About this many ticks across the visible window. */
const TARGET_TICKS = 5;

const DAY_MS = 86_400_000;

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
      // Whole, since ticks a day into a conversation can stand seconds apart.
      ticks.push({ at: real - offset, label: real === 0 ? '0' : (wholeDuration(real) ?? '') });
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

/** What a character of a label takes at the axis's size; any other takes `DIGIT_PX`, or less. */
const CHARACTER_PX: Record<string, number> = { m: 11, ' ': 4 };
const DIGIT_PX = 8;
const LABEL_GAP_PX = 4;

const labelWidth = (label: string) =>
  [...label].reduce((sum, character) => sum + (CHARACTER_PX[character] ?? DIGIT_PX), 0);

/** A tick whose label is drawn, `left` pixels from the start of the axis. */
export interface AxisLabel extends AxisTick {
  left: number;
}

/**
 * The labels an axis of `width` pixels has room for: each centred on its tick, or moved inside
 * where it would pass an edge, without one that would touch the label before it.
 */
export function axisLabels(ticks: AxisTick[], window: DomainRange, width: number): AxisLabel[] {
  const span = Math.max(Number.EPSILON, window.end - window.start);
  const labels: AxisLabel[] = [];
  let free = 0;
  for (const tick of ticks) {
    const size = labelWidth(tick.label);
    const centred = ((tick.at - window.start) / span) * width - size / 2;
    const left = Math.min(Math.max(centred, 0), width - size);
    if (left < free) continue;
    labels.push({ ...tick, left });
    free = left + size + LABEL_GAP_PX;
  }
  return labels;
}

export function axisTicks(model: TimelineModel, window: DomainRange): AxisTick[] {
  return model.mode === 'time' ? timeTicks(model, window) : stepTicks(window);
}
