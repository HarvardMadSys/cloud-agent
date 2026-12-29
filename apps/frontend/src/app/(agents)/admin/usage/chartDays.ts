// What the chart says about each day, in each of its measures.

import type { AdminUsageDay, AdminUsageDayCost } from '@/lib/api/adminUsage';
import { compactCount } from '@/lib/metricFormat';
import { formatUsd } from '@/lib/money';

import { number } from '../shared';
import {
  hasNoPrice,
  isPartialDay,
  metricValue,
  shortDay,
  shortUsd,
  type UsageMetric,
} from './dashboard';

export type ChartMeasure = UsageMetric | 'cost';

export interface ChartDay {
  /** Null where it is unknown, not zero: the turns reported nothing, or no request has a price. */
  value: number | null;
  partial: boolean;
  /** What stands over its bar, and over one too narrow for it. */
  full: string;
  short: string;
  /** Null where there is none to say. */
  exact: string | null;
  /** `Sep 23 · 1.2M · 17 turns`. */
  reading: string;
}

const count = (value: number, noun: string) => `${number(value)} ${noun}${value === 1 ? '' : 's'}`;

function reportedDay(day: AdminUsageDay, metric: UsageMetric): ChartDay {
  const reported = metricValue(day.usage, metric);
  const value = reported === null && day.usage.run_count > 0 ? null : (reported ?? 0);
  const short = compactCount(value);
  return {
    value,
    partial: isPartialDay(day),
    full: metric === 'turns' && value !== null ? number(value) : short,
    short,
    exact: reported === null ? null : number(reported),
    reading: reportedReading(day, metric, value),
  };
}

function reportedReading(day: AdminUsageDay, metric: UsageMetric, value: number | null): string {
  const name = `${shortDay(day.date)}${isPartialDay(day) ? ' (part of the day)' : ''}`;
  if (day.usage.run_count === 0) return `${name} · no turns`;
  const turns = count(day.usage.run_count, 'turn');
  if (metric === 'turns') return `${name} · ${turns}`;
  if (value === null) return `${name} · ${turns}, no usage reported yet`;
  return `${name} · ${compactCount(value)} · ${turns}`;
}

const HALF_A_CENT = 5_000;

const dollars = (microusd: number, write = formatUsd) =>
  microusd > 0 && microusd < HALF_A_CENT ? '<$0.01' : write(microusd);

const NO_REQUESTS = { cost_microusd: 0, requests: 0, unpriced_requests: 0 };

/** The relay records whole UTC days, so only the day the answer was read on is not complete. */
function costDay(day: AdminUsageDay, costs: Map<string, AdminUsageDayCost>, readAt: number) {
  const recorded = costs.get(day.date) ?? NO_REQUESTS;
  const { cost_microusd: cost, requests, unpriced_requests: unpriced } = recorded;
  const partial = day.date === utcDay(readAt);
  const whole = isPartialDay(day) ? ' (whole UTC day)' : '';
  const name = `${shortDay(day.date)}${partial ? ' (part of the day)' : whole}`;
  if (hasNoPrice(recorded)) {
    const reading = `${name} · ${count(requests, 'request')}, no price`;
    return { value: null, partial, full: '—', short: '—', exact: null, reading };
  }
  const without = unpriced ? `, ${number(unpriced)} with no price` : '';
  return {
    value: cost,
    partial,
    full: dollars(cost),
    short: dollars(cost, shortUsd),
    exact: `${formatUsd(cost, { precise: true })} estimated`,
    reading:
      requests === 0
        ? `${name} · no requests to provided models`
        : `${name} · ${dollars(cost)} estimated · ${count(requests, 'request')}${without}`,
  };
}

const utcDay = (time: number) => new Date(time).toISOString().slice(0, 10);

/** Of a day to come there is nothing to say. */
const dayToCome = (day: AdminUsageDay): ChartDay => ({
  value: 0,
  partial: false,
  full: '',
  short: '',
  exact: null,
  reading: shortDay(day.date),
});

/** The day to show first: the last that has begun, or the last of days that are all to come. */
export function latestDay(days: AdminUsageDay[], readAt: number): number {
  const latest = days.findLastIndex(({ date }) => date <= utcDay(readAt));
  return latest === -1 ? days.length - 1 : latest;
}

/** `costs` is null where there is none to show, and then nobody can choose it. */
export function chartDays(
  days: AdminUsageDay[],
  measure: ChartMeasure,
  costs: AdminUsageDayCost[] | null,
  readAt: number,
): ChartDay[] {
  const byDate = new Map((costs ?? []).map((cost) => [cost.date, cost]));
  return days.map((day) => {
    if (day.date > utcDay(readAt)) return dayToCome(day);
    if (measure === 'cost') return costDay(day, byDate, readAt);
    // A window can end after it was read, and so do its turns of that day.
    const until = new Date(Math.min(Date.parse(day.until), readAt)).toISOString();
    return reportedDay({ ...day, until }, measure);
  });
}
