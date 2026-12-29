import { describe, expect, it } from 'vitest';

import type { AdminUsageDay, AdminUsageDayCost } from '@/lib/api/adminUsage';

import { chartDays, latestDay } from './chartDays';

const READ_AT = Date.parse('2026-09-10T15:00:00Z');

/** Turns were created from `from` to `to` o'clock of the day. */
function day(date: string, turns = 1, from = 0, to = 24): AdminUsageDay {
  const at = (hour: number) => new Date(Date.parse(date) + hour * 3_600_000).toISOString();
  return {
    date,
    since: at(from),
    until: at(to),
    usage: {
      run_count: turns,
      totals: null,
      unknown_rows: { tokens_in: 0, tokens_out: 0, cache_read: 0, cache_write: 0, reasoning: 0 },
      status_counts: { available: turns, partial: 0, pending: 0, unavailable: 0 },
      active_runs: 0,
    },
  };
}

const costing = (
  date: string,
  cost_microusd: number,
  requests = 1,
  unpriced_requests = 0,
): AdminUsageDayCost => ({ date, cost_microusd, requests, unpriced_requests });

const costOf = (shown: AdminUsageDay, cost: AdminUsageDayCost, readAt = READ_AT) =>
  chartDays([shown], 'cost', [cost], readAt)[0];

describe('the estimated cost of a day', () => {
  it('is of the whole UTC day, also where the window starts or ends within it', () => {
    const cost = costing('2026-09-03', 7_133_250, 88);
    expect(costOf(day('2026-09-03'), cost)).toEqual({
      value: 7_133_250,
      partial: false,
      full: '$7.13',
      short: '$7.13',
      exact: '$7.13325 estimated',
      reading: 'Sep 3 · $7.13 estimated · 88 requests',
    });
    for (const cut of [day('2026-09-03', 0, 15), day('2026-09-03', 4, 0, 15)]) {
      const shown = costOf(cut, cost);
      expect(shown.partial).toBe(false);
      expect(shown.reading).toBe('Sep 3 (whole UTC day) · $7.13 estimated · 88 requests');
      // Its turns are those of the window.
      expect(chartDays([cut], 'turns', null, READ_AT)[0].partial).toBe(true);
    }
  });

  it('is of a part of the day on the day it was read', () => {
    const today = day('2026-09-10', 3, 0, 15);
    const cost = costing('2026-09-10', 1_000_000);
    expect(costOf(today, cost)).toMatchObject({
      partial: true,
      reading: 'Sep 10 (part of the day) · $1.00 estimated · 1 request',
    });
    // A window that ends on an earlier day, read later.
    expect(costOf(today, cost, READ_AT + 86_400_000).partial).toBe(false);
  });

  it('tells a day without requests from one of free models', () => {
    const date = '2026-09-03';
    expect(costOf(day(date), costing(date, 0, 0)).reading).toBe(
      'Sep 3 · no requests to provided models',
    );
    expect(costOf(day(date), costing(date, 0, 2_210)).reading).toBe(
      'Sep 3 · $0.00 estimated · 2,210 requests',
    );
  });

  it('is unknown where no request has a price, and says how many have none beside others', () => {
    const date = '2026-09-03';
    expect(costOf(day(date), costing(date, 0, 7, 7))).toEqual({
      value: null,
      partial: false,
      full: '—',
      short: '—',
      exact: null,
      reading: 'Sep 3 · 7 requests, no price',
    });
    expect(costOf(day(date), costing(date, 1_200_000, 1_210, 1_003))).toMatchObject({
      value: 1_200_000,
      reading: 'Sep 3 · $1.20 estimated · 1,210 requests, 1,003 with no price',
    });
  });

  it('is shortened over a narrow bar, and never rounded to nothing', () => {
    const date = '2026-09-03';
    const amounts = [1, 4_999, 5_000, 99_990_000, 99_999_999, 1_234_567_890, 12_345_678_900];
    const shown = amounts.map((amount) => costOf(day(date), costing(date, amount)));
    expect(shown.map(({ full }) => full)).toEqual([
      '<$0.01',
      '<$0.01',
      '$0.01',
      '$99.99',
      '$100.00',
      '$1,234.57',
      '$12,345.68',
    ]);
    expect(shown.map(({ short }) => short)).toEqual([
      '<$0.01',
      '<$0.01',
      '$0.01',
      '$99.99',
      '$100',
      '$1,235',
      '$12.3K',
    ]);
    expect(shown[5].exact).toBe('$1,234.56789 estimated');
  });
});

describe('a window that ends after the day it was read on', () => {
  const days = ['2026-09-09', '2026-09-10', '2026-09-11', '2026-09-12'].map((date) =>
    day(date, date <= '2026-09-10' ? 3 : 0),
  );
  const costs = days.map(({ date }) => costing(date, 0, 0));

  it.each(['turns', 'tokens_in', 'cost'] as const)(
    'says nothing of days to come in %s',
    (measure) => {
      const [before, today, ...rest] = chartDays(days, measure, costs, READ_AT);
      expect(before.partial).toBe(false);
      expect(today.partial).toBe(true);
      expect(today.reading).toMatch(/^Sep 10 \(part of the day\) · /);
      expect(rest).toEqual(
        ['Sep 11', 'Sep 12'].map((reading) => ({
          value: 0,
          partial: false,
          full: '',
          short: '',
          exact: null,
          reading,
        })),
      );
    },
  );

  it('is shown at its latest day that has begun', () => {
    expect(latestDay(days, READ_AT)).toBe(1);
    expect(latestDay(days.slice(0, 1), READ_AT)).toBe(0);
    // All of it is to come.
    expect(latestDay(days.slice(2), READ_AT)).toBe(1);
  });
});
