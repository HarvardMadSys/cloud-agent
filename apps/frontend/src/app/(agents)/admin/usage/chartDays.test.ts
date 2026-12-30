import { describe, expect, it } from 'vitest';

import type { AdminUsageDay, AdminUsageDayCost } from '@/lib/api/adminUsage';
import { inYear } from '@/test/inYear';

import { chartDays, latestDay, partDay, type ChartDay } from './chartDays';

inYear(2026);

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
      name: '3 Sep',
      turns: 1,
      value: 7_133_250,
      partial: false,
      full: '$7.13',
      short: '$7.13',
      exact: '$7.13325 estimated',
      reading: '3 Sep · $7.13 estimated · 88 requests',
    });
    for (const cut of [day('2026-09-03', 0, 15), day('2026-09-03', 4, 0, 15)]) {
      const shown = costOf(cut, cost);
      expect(shown.partial).toBe(false);
      expect(shown.reading).toBe('3 Sep (whole UTC day) · $7.13 estimated · 88 requests');
      // Its turns are those of the window.
      expect(chartDays([cut], 'turns', null, READ_AT)[0].partial).toBe(true);
    }
  });

  it('is of a part of the day on the day it was read', () => {
    const today = day('2026-09-10', 3, 0, 15);
    const cost = costing('2026-09-10', 1_000_000);
    expect(costOf(today, cost)).toMatchObject({
      partial: true,
      reading: '10 Sep (part of the day) · $1.00 estimated · 1 request',
    });
    // A window that ends on an earlier day, read later.
    expect(costOf(today, cost, READ_AT + 86_400_000).partial).toBe(false);
  });

  it('tells a day without requests from one of free models', () => {
    const date = '2026-09-03';
    expect(costOf(day(date), costing(date, 0, 0)).reading).toBe(
      '3 Sep · no requests to provided models',
    );
    expect(costOf(day(date), costing(date, 0, 2_210)).reading).toBe(
      '3 Sep · $0.00 estimated · 2,210 requests',
    );
  });

  it('is unknown where no request has a price, and says how many have none beside others', () => {
    const date = '2026-09-03';
    expect(costOf(day(date), costing(date, 0, 7, 7))).toMatchObject({
      value: null,
      partial: false,
      full: '—',
      short: '—',
      exact: null,
      reading: '3 Sep · 7 requests, no price',
    });
    expect(costOf(day(date), costing(date, 1_200_000, 1_210, 1_003))).toMatchObject({
      value: 1_200_000,
      reading: '3 Sep · $1.20 estimated · 1,210 requests, 1,003 with no price',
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
      expect(today.reading).toMatch(/^10 Sep \(part of the day\) · /);
      expect(rest).toEqual(
        ['11 Sep', '12 Sep'].map((reading) => ({
          name: reading,
          turns: 0,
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

describe('one user’s part of a day', () => {
  const chartDay = (value: number | null, turns: number): ChartDay => ({
    name: '3 Sep',
    turns,
    value,
    partial: false,
    full: String(value),
    short: String(value),
    exact: `${value} in full`,
    reading: `3 Sep · ${turns} turns`,
  });

  it('is told beside all of the day', () => {
    expect(partDay(chartDay(168, 168), chartDay(42, 42), 'turns')).toEqual({
      share: 0.25,
      exact: '42 in full of 168 in full',
      reading: '3 Sep · 42 of 168 turns',
    });
    expect(partDay(chartDay(900, 168), chartDay(90, 42), 'tokens_in').reading).toBe(
      '3 Sep · 90 of 900 · 42 of 168 turns',
    );
    expect(partDay(chartDay(8, 168), chartDay(2, 42), 'cost').reading).toBe(
      '3 Sep · 2 of 8 estimated',
    );
  });

  it('is never more than all of it, and says nothing that is not known', () => {
    // A turn can start between the two reads.
    expect(partDay(chartDay(3, 3), chartDay(4, 4), 'turns')).toMatchObject({
      share: 1,
      reading: '3 Sep · 4 of 4 turns',
    });
    expect(partDay(chartDay(8, 9), undefined, 'cost')).toEqual({
      share: null,
      exact: null,
      reading: 'All turns, 3 Sep · 9 turns',
    });
    expect(partDay(chartDay(8, 9), chartDay(null, 2), 'tokens_out')).toMatchObject({
      share: null,
      exact: null,
      reading: '3 Sep · 2 of 9 turns, no usage reported yet',
    });
    // Nobody reported any: the turns are still theirs.
    expect(partDay({ ...chartDay(0, 9), value: null }, chartDay(null, 0), 'tokens_out')).toEqual({
      share: null,
      exact: null,
      reading: '3 Sep · 0 of 9 turns, no usage reported yet',
    });
  });

  it('tells what the cost of the part leaves out', () => {
    expect(partDay(chartDay(8, 9), { ...chartDay(2, 3), unpriced: 1 }, 'cost').reading).toBe(
      '3 Sep · 2 of 8 estimated, 1 request with no price',
    );
    const unpriced = { ...chartDay(null, 3), reading: '3 Sep · 4 requests, no price' };
    expect(partDay(chartDay(8, 9), unpriced, 'cost')).toEqual({
      share: null,
      exact: null,
      reading: '3 Sep · 4 requests, no price',
    });
    // The relay's whole day can have a cost where the window has no turns of it.
    expect(partDay(chartDay(8, 0), chartDay(2, 0), 'cost').reading).toBe(
      '3 Sep · 2 of 8 estimated',
    );
  });
});
