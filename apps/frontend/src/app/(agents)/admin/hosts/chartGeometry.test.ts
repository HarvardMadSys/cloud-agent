import { describe, expect, it } from 'vitest';

import type { AgentHostCapacityPoint } from '@/lib/api/admin';

import { AT, GIB } from './capacityTestFixtures';
import {
  capacitySeries,
  CHART_VIEW,
  chartGeometry,
  chartSummaryText,
  chartXForTime,
  chartYForValue,
  formatPointTooltip,
  gapSpans,
  highestObserved,
  historyIsAccumulating,
  nearestPointIndex,
  observedPointCount,
  svgXFromClientX,
} from './chartGeometry';

function point(
  minute: number,
  value: number | null,
  over: Partial<AgentHostCapacityPoint> = {},
): AgentHostCapacityPoint {
  return {
    bucket_at: AT(minute),
    sampled_at: value === null ? null : AT(minute, 30),
    linux_boot_id: 'boot-a',
    cpu_percent: value,
    cpu_logical_count: 32,
    cpu_window_seconds: 30,
    cpu_missing_reason: null,
    memory_total_bytes: 128 * GIB,
    memory_available_bytes: 86 * GIB,
    memory_used_bytes: 42 * GIB,
    memory_used_percent: value,
    memory_missing_reason: null,
    ...over,
  };
}

describe('series', () => {
  it('maps the metric, keeps the memory pair and renders a tooltip with the time, value and unit', () => {
    const [cpu] = capacitySeries([point(4, 37.24)], 'cpu');
    expect(cpu.value).toBe(37.24);
    expect(cpu.detail).toBeNull();
    expect(formatPointTooltip('cpu', cpu)).toBe('11 Sep 2026, 12:04 UTC · CPU 37.2%');
    const [memory] = capacitySeries([point(4, 32.8)], 'memory');
    expect(memory.value).toBe(32.8);
    expect(memory.detail).toBe('42 / 128 GiB');
    expect(formatPointTooltip('memory', memory)).toBe(
      '11 Sep 2026, 12:04 UTC · Memory 32.8% · 42 / 128 GiB',
    );
  });

  it('breaks the line on an unobserved minute and on a value that is null', () => {
    const series = capacitySeries(
      [
        point(0, 10),
        point(1, 20),
        // A minute nobody observed.
        point(2, null, { sampled_at: null, cpu_missing_reason: 'source_unavailable' }),
        point(3, 30),
        // Observed, but the CPU half is missing.
        point(4, null, { cpu_missing_reason: 'warming_up' }),
        point(5, 40),
      ],
      'cpu',
    );
    const geometry = chartGeometry(series, AT(0), AT(5));
    // Three runs, four observed points: no line crosses the gaps.
    expect(geometry.segments.map((segment) => segment.length)).toEqual([2, 1, 1]);
    expect(geometry.points).toHaveLength(4);
  });

  it('breaks the line where the machine behind the name changed', () => {
    const series = capacitySeries(
      [
        point(0, 10),
        point(1, 10),
        point(2, 10, { linux_boot_id: 'boot-b' }),
        point(3, 10, { linux_boot_id: 'boot-b' }),
      ],
      'cpu',
    );
    expect(chartGeometry(series, AT(0), AT(3)).segments.map((s) => s.length)).toEqual([2, 2]);
  });

  it('breaks the line on a gap in the bucket grid itself', () => {
    const series = capacitySeries([point(0, 10), point(1, 10), point(30, 10)], 'cpu');
    expect(chartGeometry(series, AT(0), AT(30)).segments.map((s) => s.length)).toEqual([2, 1]);
  });
});

describe('chart geometry', () => {
  it('spans the whole plot from since to until, so gaps keep their width', () => {
    const series = capacitySeries([point(0, 0), point(30, 100)], 'cpu');
    const geometry = chartGeometry(series, AT(0), AT(30));
    expect(geometry.plotLeft).toBe(CHART_VIEW.left);
    expect(geometry.points[0].x).toBe(CHART_VIEW.left);
    expect(geometry.points[1].x).toBe(CHART_VIEW.width - CHART_VIEW.right);
    // Fixed 0-100 scale: 0 is the floor and 100 the ceiling.
    expect(geometry.points[0].y).toBe(geometry.plotBottom);
    expect(geometry.points[1].y).toBe(geometry.plotTop);
  });

  it('puts a value where it is, not where it ranks', () => {
    expect(chartYForValue(0)).toBe(
      CHART_VIEW.top + (CHART_VIEW.height - CHART_VIEW.top - CHART_VIEW.bottom),
    );
    expect(chartYForValue(50)).toBeLessThan(chartYForValue(10));
    expect(chartYForValue(500)).toBe(CHART_VIEW.top);
    expect(chartXForTime(0, 0, 0)).toBe(CHART_VIEW.left);
  });

  it('picks the nearest observed point to a position', () => {
    const series = capacitySeries([point(0, 10), point(10, 20), point(20, 30)], 'cpu');
    const { points } = chartGeometry(series, AT(0), AT(20));
    expect(nearestPointIndex(points, points[0].x + 1)).toBe(0);
    expect(nearestPointIndex(points, points[1].x)).toBe(1);
    expect(nearestPointIndex(points, points[2].x + 500)).toBe(2);
    expect(nearestPointIndex([], 10)).toBe(-1);
  });

  it('maps a pointer through the letterboxing the aspect ratio creates', () => {
    // An exact match: one user unit per pixel.
    expect(
      svgXFromClientX({ left: 0, width: CHART_VIEW.width, height: CHART_VIEW.height }, 100),
    ).toBe(100);
    // Drawn at twice the size: two pixels per user unit.
    const doubled = {
      left: 20,
      width: CHART_VIEW.width * 2,
      height: CHART_VIEW.height * 2,
    };
    expect(svgXFromClientX(doubled, 20 + 100)).toBe(50);
    // A box wider than the drawing: the scale is the height's, and the drawing
    // is centred, so the left margin is not the axis.
    const wide = { left: 20, width: CHART_VIEW.width * 2, height: CHART_VIEW.height };
    const margin = (CHART_VIEW.width * 2 - CHART_VIEW.width) / 2;
    expect(svgXFromClientX(wide, 20 + margin + 100)).toBe(100);
    // A collapsed box cannot be mapped and must not divide by zero.
    expect(svgXFromClientX({ left: 0, width: 0, height: 0 }, 10)).toBe(CHART_VIEW.left);
    // Outside the drawing, the reading is clamped to the axis.
    expect(svgXFromClientX(wide, 0)).toBe(0);
    expect(svgXFromClientX({ left: 0, width: 520, height: 220 }, 900)).toBe(CHART_VIEW.width);
  });
});

describe('gaps', () => {
  it('annotates interior holes only, never the edges of the window', () => {
    const series = capacitySeries(
      [point(0, null), point(1, 10), point(2, 10), point(3, null), point(4, null), point(5, 10)],
      'cpu',
    );
    const gaps = gapSpans(series, AT(0), AT(5));
    expect(gaps).toHaveLength(1);
    expect(gaps[0].key).toBe(AT(3));
    const [since, last, next, until] = [0, 2, 5, 5].map((minute) => Date.parse(AT(minute)));
    expect(gaps[0].startX).toBe(chartXForTime(last, since, until));
    expect(gaps[0].endX).toBe(chartXForTime(next, since, until));
  });

  it('has nothing to annotate when the window holds no observation', () => {
    const series = capacitySeries([point(0, null), point(1, null)], 'cpu');
    expect(gapSpans(series, AT(0), AT(1))).toEqual([]);
  });
});

describe('range facts', () => {
  it('counts observations and the highest one, without calling it a peak', () => {
    const series = capacitySeries([point(0, 10), point(1, null), point(2, 82.44)], 'cpu');
    expect(observedPointCount(series)).toBe(2);
    expect(highestObserved(series)).toBe(82.44);
    expect(chartSummaryText('cpu', series, AT(0), AT(2))).toContain('highest observed 82.4%');
    expect(chartSummaryText('cpu', series, AT(0), AT(2))).toContain('1 gap');
    expect(chartSummaryText('cpu', series, AT(0), AT(2))).not.toContain('peak');
  });

  it('says a window is still accumulating when the record starts inside it', () => {
    const late = capacitySeries([point(20, 10), point(21, 10)], 'cpu');
    expect(historyIsAccumulating(late, AT(0), 60)).toBe(true);
    const complete = capacitySeries([point(0, 10), point(1, 10)], 'cpu');
    expect(historyIsAccumulating(complete, AT(0), 60)).toBe(false);
    const empty = capacitySeries([point(0, null)], 'cpu');
    expect(historyIsAccumulating(empty, AT(0), 60)).toBe(true);
  });
});
