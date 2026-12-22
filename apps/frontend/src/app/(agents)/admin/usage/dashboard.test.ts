import { describe, expect, it } from 'vitest';

import type { AdminUsageAggregate } from '@/lib/api/adminUsage';
import { contrast, NON_TEXT, surfaces, themeColor, THEMES } from '@/styles/colorTestSupport';

import {
  cachedShare,
  change,
  changeReading,
  compactCount,
  dayBarClass,
  dayRange,
  formatMetric,
  isPartialDay,
  metricDisplay,
  metricValue,
  NEAR_ZERO_BASELINE,
  notFinal,
  previousDaysName,
  previousLabel,
  previousWindow,
  reportedTokens,
  share,
  shortDay,
  tickIndexes,
} from './dashboard';

function aggregate(overrides: Partial<AdminUsageAggregate> = {}): AdminUsageAggregate {
  return {
    run_count: 4,
    attempt_count: 4,
    totals: {
      calls: null,
      tokens_in: 40_086,
      tokens_out: 413,
      cache_read: 30_000,
      cache_write: null,
      reasoning: null,
      spent_usd: null,
    },
    unknown_rows: {
      tokens_in: 0,
      tokens_out: 0,
      cache_read: 0,
      cache_write: 2,
      reasoning: 4,
      spent_usd: 4,
    },
    estimated_calls: 0,
    oldest_queried_at: '2026-09-09T10:01:00Z',
    runs_with_snapshot: 4,
    missing_attempts: 0,
    status_counts: { available: 4, partial: 0, pending: 0, unavailable: 0 },
    active_runs: 0,
    refreshing_runs: 0,
    ...overrides,
  };
}

describe('metricValue', () => {
  it('reads every metric the agents reported', () => {
    const usage = aggregate();
    expect(metricValue(usage, 'turns')).toBe(4);
    expect(metricValue(usage, 'tokens_in')).toBe(40_086);
    expect(metricValue(usage, 'tokens_out')).toBe(413);
    expect(reportedTokens(usage)).toBe(40_086 + 413);
  });

  it('keeps an unreported metric unknown rather than zero', () => {
    const unread = aggregate({ totals: null, runs_with_snapshot: 0 });
    // Turns are counted from the database, so they are known without usage.
    expect(metricValue(unread, 'turns')).toBe(4);
    expect(metricValue(unread, 'tokens_in')).toBeNull();
    expect(reportedTokens(unread)).toBeNull();
    const partly = aggregate({ totals: { ...aggregate().totals!, tokens_out: null } });
    expect(metricValue(partly, 'tokens_out')).toBeNull();
  });
});

describe('number formats', () => {
  it('shortens only counts too long for a headline', () => {
    expect(compactCount(9_907)).toBe('9,907');
    expect(compactCount(22_512)).toBe('22.5K');
    expect(compactCount(87_297_535)).toBe('87.3M');
    expect(compactCount(1_027_441_902)).toBe('1.03B');
    expect(compactCount(null)).toBe('—');
  });

  it('offers the whole count behind a shortened headline', () => {
    expect(metricDisplay(aggregate(), 'tokens_in')).toEqual({ display: '40.1K', exact: '40,086' });
    expect(metricDisplay(aggregate(), 'tokens_out')).toEqual({ display: '413', exact: null });
    expect(metricDisplay(aggregate({ totals: null }), 'tokens_out')).toEqual({
      display: '—',
      exact: null,
    });
  });

  it('formats a chart value as the headline shortens it', () => {
    expect(formatMetric(25_712_000)).toBe('25.7M');
    expect(formatMetric(null)).toBe('—');
  });
});

describe('the previous window', () => {
  it('is equally long, ends where the selection starts and keeps its identities', () => {
    expect(
      previousWindow({
        since: '2026-09-21T09:00:00.000Z',
        until: '2026-09-28T09:00:00.000Z',
        user_id: 'owner-one',
      }),
    ).toEqual({
      since: '2026-09-14T09:00:00.000Z',
      until: '2026-09-21T09:00:00.000Z',
      user_id: 'owner-one',
    });
  });

  it('is not read for a window that is not one', () => {
    expect(previousWindow({})).toBeNull();
    expect(
      previousWindow({ since: '2026-09-28T00:00:00.000Z', until: '2026-09-21T00:00:00.000Z' }),
    ).toBeNull();
  });

  it('is named by its length when that is whole days', () => {
    const week = { since: '2026-09-21T00:00:00.000Z', until: '2026-09-28T00:00:00.000Z' };
    expect(previousLabel(week)).toBe('previous 7 days');
    expect(
      previousLabel({ since: '2026-09-27T00:00:00.000Z', until: '2026-09-28T00:00:00.000Z' }),
    ).toBe('previous day');
    expect(
      previousLabel({ since: '2026-09-27T00:00:00.000Z', until: '2026-09-28T12:00:00.000Z' }),
    ).toBe('previous window');
  });

  it('names the UTC days a cost is compared with, which are not a window', () => {
    expect(previousDaysName({ first_day: '2026-08-26', last_day: '2026-09-02' })).toBe(
      'previous 8 UTC days',
    );
    expect(previousDaysName({ first_day: '2026-09-02', last_day: '2026-09-02' })).toBe(
      'previous UTC day',
    );
    expect(dayRange('2026-09-03', '2026-09-10')).toBe('Sep 3 – Sep 10');
    expect(dayRange('2026-09-03', '2026-09-03')).toBe('Sep 3');
  });

  it('measures a change only against a recorded, non-zero value', () => {
    expect(change(110, 100)).toBe('+10%');
    expect(change(95, 100)).toBe('−5%');
    expect(change(100.2, 100)).toBe('0%');
    // Past tenfold, how many times: the staging week read "+87,180%" for 41 → 35.8K.
    expect(change(35_800, 41)).toBe('873×');
    expect(change(999, 100)).toBe('+899%');
    expect(change(5, 0)).toBeNull();
    expect(change(null, 100)).toBeNull();
    expect(change(100, null)).toBeNull();
  });

  it('reads a change from a near-zero baseline as the previous value, not the change', () => {
    // The two changes an administrator saw: 7 turns to 490, and 700 tokens to 517,559.
    // The change itself, past tenfold a multiple, stays for the tooltip.
    expect(changeReading(490, 7)).toEqual({ text: 'from 7', absolute: true, relative: '70×' });
    expect(changeReading(517_559, 700)).toEqual({
      text: 'from 700',
      absolute: true,
      relative: '739×',
    });
    // Nothing before is a baseline too, though no change describes it.
    expect(changeReading(5, 0)).toEqual({ text: 'from 0', absolute: true, relative: null });
    // The previous value is shortened as the headline shortens a value.
    expect(changeReading(2_000_000, 120_400)).toMatchObject({ text: 'from 120K' });
    expect(changeReading(500, 3, (value) => `$${value}`)).toMatchObject({ text: 'from $3' });
  });

  it('reads the change itself from a tenth of the current value up, and for a fall', () => {
    expect(NEAR_ZERO_BASELINE).toBe(0.1);
    // At tenfold the change is a multiple, as `change` reads it.
    expect(changeReading(100, 10)).toEqual({ text: '10×', absolute: false, relative: '10×' });
    expect(changeReading(99, 10)).toEqual({ text: '+890%', absolute: false, relative: '+890%' });
    expect(changeReading(101, 10)).toMatchObject({ text: 'from 10', absolute: true });
    expect(changeReading(110, 100)).toMatchObject({ text: '+10%', absolute: false });
    expect(changeReading(7, 490)).toMatchObject({ text: '−99%', absolute: false });
    expect(changeReading(0, 0)).toBeNull();
    expect(changeReading(null, 7)).toBeNull();
    expect(changeReading(7, null)).toBeNull();
  });
});

describe('cachedShare', () => {
  it('is the share of input tokens read from the cache', () => {
    expect(cachedShare(aggregate())).toBeCloseTo(30_000 / 40_086);
  });

  it('is not shown when either side is partly unreported or they disagree', () => {
    const unreported = aggregate({
      unknown_rows: { ...aggregate().unknown_rows!, cache_read: 1 },
    });
    expect(cachedShare(unreported)).toBeNull();
    const larger = aggregate({ totals: { ...aggregate().totals!, cache_read: 50_000 } });
    expect(cachedShare(larger)).toBeNull();
    expect(cachedShare(aggregate({ totals: null }))).toBeNull();
  });
});

describe('notFinal', () => {
  it('says nothing when every turn is counted', () => {
    expect(notFinal(aggregate())).toEqual({ clauses: [], detail: [] });
  });

  it('names queued or running and not fully counted turns, and never an unrecorded cost', () => {
    const { clauses, detail } = notFinal(
      aggregate({
        active_runs: 1,
        runs_with_snapshot: 3,
        status_counts: { available: 1, partial: 1, pending: 1, unavailable: 1 },
      }),
    );
    // No agent reports a cost, so its absence is not a gap in the numbers.
    // A queued turn is counted with the running ones: neither has finished.
    expect(clauses).toEqual(['1 turn queued or running', '3 turns not fully counted']);
    expect(detail).toEqual([
      '1 turn without usage yet',
      '1 turn whose agent reported no usage',
      '1 turn partly counted',
    ]);
  });
});

describe('share', () => {
  it('measures by reported tokens when the selection has any', () => {
    const whole = aggregate({
      totals: { ...aggregate().totals!, tokens_in: 3_000, tokens_out: 1_000 },
    });
    const group = aggregate({
      totals: { ...aggregate().totals!, tokens_in: 900, tokens_out: 100 },
    });
    expect(share(group, whole)).toBeCloseTo(0.25);
  });

  it('falls back to turns while nothing was reported', () => {
    expect(
      share(aggregate({ run_count: 1, totals: null }), aggregate({ run_count: 4, totals: null })),
    ).toBeCloseTo(0.25);
  });
});

describe('days', () => {
  it('names a UTC day briefly', () => {
    expect(shortDay('2026-09-23')).toBe('Sep 23');
    expect(shortDay('2026-09-23T23:30:00Z')).toBe('Sep 23');
    expect(shortDay('soon')).toBe('—');
  });

  it('tells a day cut by the window from a whole one', () => {
    const usage = aggregate();
    expect(
      isPartialDay({
        date: '2026-09-21',
        since: '2026-09-21T09:31:00Z',
        until: '2026-09-22T00:00:00Z',
        usage,
      }),
    ).toBe(true);
    expect(
      isPartialDay({
        date: '2026-09-22',
        since: '2026-09-22T00:00:00Z',
        until: '2026-09-23T00:00:00Z',
        usage,
      }),
    ).toBe(false);
  });

  it('labels every day of a week and five days of a longer window', () => {
    expect(tickIndexes(8)).toEqual([0, 1, 2, 3, 4, 5, 6, 7]);
    expect(tickIndexes(31)).toEqual([0, 8, 15, 23, 30]);
    expect(tickIndexes(91)).toEqual([0, 23, 45, 68, 90]);
  });
});

describe("the chart's bars", () => {
  /** The inks a bar draws at full strength, as it rests or (`group-hover:`) under the pointer. */
  const solidInks = (classes: string, state: '' | 'group-hover:') =>
    classes
      .split(' ')
      .filter((name) => (state ? name.startsWith(state) : !name.includes(':')))
      .map((name) => name.slice(state.length))
      .flatMap((name) => /^(?:bg|border|outline)-([a-z-]+)$/.exec(name)?.[1] ?? []);
  const bars = [false, true].flatMap((shown) =>
    [false, true].map((partial) => ({ shown, partial, classes: dayBarClass(shown, partial, 40) })),
  );

  it('draw every day, a part of one included, at 3:1 or more on every surface, not in the accent', () => {
    for (const { shown, partial, classes } of bars) {
      // Opacity would carry the edge below the ink's contrast.
      expect(classes).not.toMatch(/opacity-/);
      expect(classes).not.toMatch(/accent|crimson/);
      for (const state of ['', 'group-hover:'] as const) {
        const inks = solidInks(classes, state);
        if (state === '') expect(inks.length, classes).toBeGreaterThan(0);
        for (const ink of inks) {
          for (const theme of THEMES) {
            for (const [name, ground] of Object.entries(surfaces(theme))) {
              expect(
                contrast(themeColor(theme, ink), ground),
                `${ink} (shown ${shown}, partial ${partial}, ${state || 'resting'}), ${theme}, on ${name}`,
              ).toBeGreaterThanOrEqual(NON_TEXT);
            }
          }
        }
      }
    }
  });

  it('tell the day read out, and a part of a day, apart from the rest', () => {
    expect(new Set(bars.map((bar) => bar.classes)).size).toBe(4);
    expect(solidInks(dayBarClass(true, false, 40), '')).toEqual(['foreground']);
    expect(solidInks(dayBarClass(false, false, 40), '')).toEqual(['muted']);
    expect(solidInks(dayBarClass(true, true, 40), '')).toEqual(['foreground']);
    expect(solidInks(dayBarClass(false, true, 40), '')).toEqual(['muted']);
  });

  it('outline a part of a day inside its edge, so a bar is only as tall as its value', () => {
    for (const { classes } of bars) {
      // A border would add its width to the bar's height.
      expect(classes).not.toMatch(/(^|\s)border/);
      const width = /(?:^|\s)outline-(\d+)(?:\s|$)/.exec(classes)?.[1];
      if (width) expect(classes.split(' ')).toContain(`-outline-offset-${width}`);
    }
  });

  it('draw nothing for a day with nothing to draw, a part of a day included', () => {
    for (const shown of [false, true]) {
      for (const partial of [false, true]) expect(dayBarClass(shown, partial, 0)).toBe('');
    }
  });
});
