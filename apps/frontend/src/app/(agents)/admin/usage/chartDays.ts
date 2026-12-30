// What the chart says about each day, in each of its measures.

import { utcDayName } from '@/components/features/admin/dates';
import type { AdminUsageDay, AdminUsageDayCost } from '@/lib/api/adminUsage';
import { compactCount } from '@/lib/metricFormat';
import { formatUsd } from '@/lib/money';

import { number } from '../shared';
import { hasNoPrice, isPartialDay, metricValue, shortUsd, type UsageMetric } from './dashboard';

export type ChartMeasure = UsageMetric | 'cost';

export interface ChartDay {
  /** `23 Sep`, and whether only a part of it counts. */
  name: string;
  turns: number;
  /** Requests that the cost of the day leaves out. */
  unpriced?: number;
  /** Null where it is unknown, not zero: the turns reported nothing, or no request has a price. */
  value: number | null;
  partial: boolean;
  /** What stands over its bar, and over one too narrow for it. */
  full: string;
  short: string;
  /** Null where there is none to say. */
  exact: string | null;
  /** `23 Sep · 1.2M · 17 turns`. */
  reading: string;
}

const count = (value: number, noun: string) => `${number(value)} ${noun}${value === 1 ? '' : 's'}`;

function reportedDay(day: AdminUsageDay, metric: UsageMetric): ChartDay {
  const reported = metricValue(day.usage, metric);
  const value = reported === null && day.usage.run_count > 0 ? null : (reported ?? 0);
  const short = compactCount(value);
  const name = `${utcDayName(day.date)}${isPartialDay(day) ? ' (part of the day)' : ''}`;
  return {
    name,
    turns: day.usage.run_count,
    value,
    partial: isPartialDay(day),
    full: metric === 'turns' && value !== null ? number(value) : short,
    short,
    exact: reported === null ? null : number(reported),
    reading: `${name} · ${reportedReading(day, metric, value)}`,
  };
}

function reportedReading(day: AdminUsageDay, metric: UsageMetric, value: number | null): string {
  if (day.usage.run_count === 0) return 'no turns';
  const turns = count(day.usage.run_count, 'turn');
  if (metric === 'turns') return turns;
  if (value === null) return `${turns}, no usage reported yet`;
  return `${compactCount(value)} · ${turns}`;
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
  const name = `${utcDayName(day.date)}${partial ? ' (part of the day)' : whole}`;
  if (hasNoPrice(recorded)) {
    const reading = `${name} · ${count(requests, 'request')}, no price`;
    const turns = day.usage.run_count;
    return { name, turns, value: null, partial, full: '—', short: '—', exact: null, reading };
  }
  const without = unpriced ? `, ${number(unpriced)} with no price` : '';
  return {
    name,
    turns: day.usage.run_count,
    unpriced: unpriced || undefined,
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
  name: utcDayName(day.date),
  turns: 0,
  value: 0,
  partial: false,
  full: '',
  short: '',
  exact: null,
  reading: utcDayName(day.date),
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

/** One day of all turns, with what one user or model had of it. */
export interface PartDay {
  /** Of the day's bar, from none to all of it. Null where the part is not known. */
  share: number | null;
  /** `23 Sep · 61 of 168 turns`. */
  reading: string;
  /** Both in full, for the tooltip. */
  exact: string | null;
}

export function partDay(
  whole: ChartDay,
  part: ChartDay | undefined,
  measure: ChartMeasure,
): PartDay {
  // Of a day on which nobody had anything there is no part to tell.
  if (whole.turns === 0 && whole.value === 0 && !part?.value)
    return { share: null, exact: null, reading: whole.reading };
  // Without the part of a day, what is told is of all turns, and says so.
  if (!part) return { share: null, exact: null, reading: `All turns, ${whole.reading}` };
  const turns = `${number(part.turns)} of ${count(Math.max(part.turns, whole.turns), 'turn')}`;
  if (part.value === null || whole.value === null) {
    const unknown = `${whole.name} · ${turns}, no usage reported yet`;
    return { share: null, exact: null, reading: measure === 'cost' ? part.reading : unknown };
  }
  // The two are read one after the other, so the later one can have a turn more.
  const all = part.value > whole.value ? part : whole;
  const share = whole.value > 0 ? Math.min(1, part.value / whole.value) : null;
  const exact = `${part.exact} of ${all.exact}`;
  const amount = `${part.short} of ${all.short}`;
  const told = {
    turns,
    cost: `${amount} estimated${part.unpriced ? `, ${count(part.unpriced, 'request')} with no price` : ''}`,
    tokens_in: `${amount} · ${turns}`,
    tokens_out: `${amount} · ${turns}`,
  }[measure];
  return { share, exact, reading: `${whole.name} · ${told}` };
}
