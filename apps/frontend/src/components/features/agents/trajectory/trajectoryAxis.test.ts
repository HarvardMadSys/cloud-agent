import { describe, expect, it } from 'vitest';

import { axisTicks } from './trajectoryAxis';
import type { TimelineModel } from './trajectoryTimeline';

function model(over: Partial<TimelineModel>): TimelineModel {
  return {
    mode: 'time',
    start: 0,
    end: 1,
    spans: [],
    turns: [],
    minimumWindow: 1,
    timed: true,
    compressed: false,
    breaks: [],
    ...over,
  };
}

describe('axisTicks', () => {
  it('counts steps in round numbers across the window', () => {
    const steps = model({ mode: 'steps', end: 48, timed: false });

    expect(axisTicks(steps, { start: 0, end: 48 }).map((tick) => tick.label)).toEqual([
      '0',
      '10',
      '20',
      '30',
      '40',
    ]);
    // Zoomed in, the interval shrinks with the window.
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

  it('goes on from the time a compressed projection removed at a break', () => {
    // Ten seconds of work, twenty idle minutes taken out, ten more seconds.
    const run = model({
      start: 0,
      end: 20_000,
      compressed: true,
      breaks: [{ at: 10_000, removedMs: 20 * 60_000 }],
    });

    const labels = axisTicks(run, run).map((tick) => tick.label);

    expect(labels.slice(0, 3)).toEqual(['0', '5s', '10s']);
    // Past the break the clock reads twenty minutes later, never "15s".
    expect(labels.at(-1)).toBe('20m 20s');
    expect(labels).not.toContain('15s');
  });
});
