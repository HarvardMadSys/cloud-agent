import { describe, expect, it } from 'vitest';

import { axisLabels, axisTicks } from './trajectoryAxis';
import type { TimelineModel } from './trajectoryTimeline';

function model(over: Partial<TimelineModel>): TimelineModel {
  return {
    mode: 'time',
    start: 0,
    end: 1,
    spans: [],
    turns: [],
    minimumWindow: 1,
    breaks: [],
    ...over,
  };
}

describe('axisTicks', () => {
  it('counts steps in round numbers across the window', () => {
    const steps = model({ mode: 'steps', end: 48 });

    expect(axisTicks(steps, { start: 0, end: 48 }).map((tick) => tick.label)).toEqual([
      '0',
      '10',
      '20',
      '30',
      '40',
    ]);
    expect(axisTicks(steps, { start: 12, end: 20 }).map((tick) => tick.at)).toEqual([
      12, 14, 16, 18, 20,
    ]);
  });

  it('says how long after the run started a place is, in the units a clock is read in', () => {
    const base = Date.parse('2026-08-19T10:00:00.000Z');
    const run = model({ start: base, end: base + 106_000 });

    expect(axisTicks(run, run).map((tick) => [tick.at - base, tick.label])).toEqual([
      [0, '0'],
      [30_000, '30s'],
      [60_000, '1m'],
      [90_000, '1m 30s'],
    ]);
  });

  it('says whole hours and days without a part that is zero', () => {
    const HOUR = 3_600_000;
    const labels = (hours: number) => {
      const run = model({ end: hours * HOUR });
      return axisTicks(run, run).map((tick) => tick.label);
    };

    expect(labels(12)).toEqual(['0', '3h', '6h', '9h', '12h']);
    expect(labels(60)).toEqual(['0', '12h', '1d', '1d 12h', '2d', '2d 12h']);
    expect(labels(96)).toEqual(['0', '1d', '2d', '3d', '4d']);
  });

  it('tells ticks apart that are seconds apart a day into the conversation', () => {
    const day = 86_400_000;
    const run = model({ end: day + 120_000 });

    expect(axisTicks(run, { start: day, end: day + 120_000 }).map((tick) => tick.label)).toEqual([
      '1d',
      '1d 30s',
      '1d 1m',
      '1d 1m 30s',
      '1d 2m',
    ]);
  });

  it('goes on from the time a compressed projection removed at a break', () => {
    // Ten seconds of work, twenty idle minutes taken out, ten more seconds.
    const run = model({
      start: 0,
      end: 20_000,
      breaks: [{ at: 10_000, removedMs: 20 * 60_000 }],
    });

    const labels = axisTicks(run, run).map((tick) => tick.label);

    expect(labels.slice(0, 3)).toEqual(['0', '5s', '10s']);
    expect(labels.at(-1)).toBe('20m 20s');
    expect(labels).not.toContain('15s');
  });
});

describe('axisLabels', () => {
  const window = { start: 0, end: 100 };
  const tick = (at: number, label: string) => ({ at, label });
  const placed = (width: number, ...ticks: ReturnType<typeof tick>[]) =>
    axisLabels(ticks, window, width).map(({ label, left }) => [label, left]);

  it('centres a label on its tick, and moves one inside that would pass an edge', () => {
    expect(placed(400, tick(0, '0'), tick(50, '30s'), tick(100, '1m'))).toEqual([
      ['0', 0],
      ['30s', 188],
      ['1m', 381],
    ]);
  });

  it('leaves out a label that would touch the one before it, and the next has its room', () => {
    const ticks = [tick(20, '1d 2h'), tick(40, '1d 3h'), tick(60, '1d 4h')];
    expect(placed(400, ...ticks)).toHaveLength(3);
    expect(placed(100, ...ticks).map(([label]) => label)).toEqual(['1d 2h', '1d 4h']);
  });

  it('draws none that is wider than the axis', () => {
    expect(placed(40, tick(50, '1d 2h 3m 30s'))).toEqual([]);
  });

  it('keeps every label apart and inside, for any part of a long task at any width', () => {
    // A digit is 8px wide and an "m" 11px, as the browser draws them.
    const size = (label: string) =>
      [...label].reduce((sum, c) => sum + (c === 'm' ? 11 : c === ' ' ? 4 : 8), 0);
    const day = 86_400_000;
    const compressed = model({
      end: 180_000,
      breaks: [{ at: 60_000, removedMs: 26 * 3_600_000 }],
    });
    const long = model({ end: 3 * day });
    let drawn = 0;
    for (const task of [compressed, long, model({ mode: 'steps', end: 12_345 })]) {
      for (let zoom = 1; zoom < 40_000; zoom *= 3) {
        const span = task.end / zoom;
        for (const from of [0, 0.13, 0.33, 0.5, 0.87, 1]) {
          const start = from * (task.end - span);
          const range = { start, end: start + span };
          const ticks = axisTicks(task, range);
          for (const width of [142, 182, 212, 320, 575, 960, 1600]) {
            let free = 0;
            for (const { label, left } of axisLabels(ticks, range, width)) {
              expect(left, `${label} at ${width}px`).toBeGreaterThanOrEqual(free);
              expect(left + size(label), `${label} at ${width}px`).toBeLessThanOrEqual(width);
              free = left + size(label) + 1;
              drawn += 1;
            }
          }
        }
      }
    }
    expect(drawn).toBeGreaterThan(1000);
  });
});
