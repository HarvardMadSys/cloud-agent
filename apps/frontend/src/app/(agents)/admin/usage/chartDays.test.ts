import { describe, expect, it } from 'vitest';

import type { AdminUsageDay, AdminUsageDayCost } from '@/lib/api/adminUsage';

import { chartDays } from './chartDays';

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

const costing = (date: string, cost_microusd: number, requests = 1): AdminUsageDayCost => ({
  date,
  cost_microusd,
  requests,
});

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

  it('tells a day without requests from one whose models have no price', () => {
    const date = '2026-09-03';
    expect(costOf(day(date), costing(date, 0, 0)).reading).toBe(
      'Sep 3 · no requests to provided models',
    );
    expect(costOf(day(date), costing(date, 0, 2_210)).reading).toBe(
      'Sep 3 · $0.00 estimated · 2,210 requests',
    );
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
