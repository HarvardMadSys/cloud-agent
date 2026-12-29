// What the chart says about each day, in each of its measures.

import type { AdminUsageDay, AdminUsageDayCost } from '@/lib/api/adminUsage';
import { compactCount } from '@/lib/metricFormat';
import { formatUsd } from '@/lib/money';

import { number } from '../shared';
import { isPartialDay, metricValue, shortDay, type UsageMetric } from './dashboard';

export type ChartMeasure = UsageMetric | 'cost';

export interface ChartDay {
  /** Null for a day whose turns reported nothing: unknown, not zero. */
  value: number | null;
  partial: boolean;
  /** What stands over its bar, and over one too narrow for it. */
  full: string;
  short: string;
  /** Null where nothing was reported. */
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
const HUNDRED_DOLLARS = 100_000_000;

const dollars = (microusd: number) =>
  microusd > 0 && microusd < HALF_A_CENT ? '<$0.01' : formatUsd(microusd);

/** `$48.32`, `$1,235` or `$12.3K`. */
const shortDollars = (microusd: number) =>
  microusd < HUNDRED_DOLLARS - HALF_A_CENT
    ? dollars(microusd)
    : `$${compactCount(Math.round(microusd / 1_000_000))}`;

/** The relay records whole UTC days, so only the day the answer was read on is not complete. */
function costDay(day: AdminUsageDay, costs: Map<string, AdminUsageDayCost>, readAt: number) {
  const { cost_microusd: cost, requests } = costs.get(day.date) ?? {
    cost_microusd: 0,
    requests: 0,
  };
  const partial = day.date >= new Date(readAt).toISOString().slice(0, 10);
  const whole = isPartialDay(day) ? ' (whole UTC day)' : '';
  const name = `${shortDay(day.date)}${partial ? ' (part of the day)' : whole}`;
  return {
    value: cost,
    partial,
    full: dollars(cost),
    short: shortDollars(cost),
    exact: `${formatUsd(cost, { precise: true })} estimated`,
    reading:
      requests === 0
        ? `${name} · no requests to provided models`
        : `${name} · ${dollars(cost)} estimated · ${count(requests, 'request')}`,
  };
}

/** `costs` is null where there is none to show, and then nobody can choose it. */
export function chartDays(
  days: AdminUsageDay[],
  measure: ChartMeasure,
  costs: AdminUsageDayCost[] | null,
  readAt: number,
): ChartDay[] {
  if (measure !== 'cost') return days.map((day) => reportedDay(day, measure));
  const byDate = new Map((costs ?? []).map((cost) => [cost.date, cost]));
  return days.map((day) => costDay(day, byDate, readAt));
}
