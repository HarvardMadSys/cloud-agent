import type { AdminUsageAggregate, AdminUsageDay } from '@/lib/api/adminUsage';
import type {
  ContainerState,
  OwnerResourceDay,
  OwnerResourceTotals,
  UsageBucket,
  UsageRange,
} from '@/lib/api/ownerUsage';

export const CHART_METRICS = ['tokens', 'running', 'cpu', 'memory'] as const;
export type ChartMetric = (typeof CHART_METRICS)[number];

/** States in the order the summary names them; a zero count is left out. */
export const STATE_ORDER: ContainerState[] = [
  'running',
  'starting',
  'stopping',
  'stopped',
  'stored',
  'deleting',
  'unavailable',
];

const HOUR = 3600;
const GIB = 1024 ** 3;

function finite(value: number | null | undefined): number | null {
  return typeof value === 'number' && Number.isFinite(value) && value >= 0 ? value : null;
}

/** A number with as many decimals as its size needs: 0.05, 1.3, 14. */
export function decimal(value: number): string {
  const digits = value === 0 || value >= 10 ? 0 : value >= 1 ? 1 : 2;
  return value.toLocaleString('en-US', { maximumFractionDigits: digits });
}

/** Docker's binary units, named as people say them: 4 GB is 4 GiB. */
export function formatMemory(bytes: number | null | undefined): string {
  const value = finite(bytes);
  if (value === null) return '—';
  if (value >= GIB) return `${decimal(value / GIB)} GB`;
  return `${Math.round(value / 1024 ** 2).toLocaleString('en-US')} MB`;
}

const COMPACT = new Intl.NumberFormat('en-US', { notation: 'compact', maximumFractionDigits: 1 });

/** 9,907 stays whole; 1,234,567 reads 1.2M. */
export function compactCount(value: number | null | undefined): string {
  const amount = finite(value);
  if (amount === null) return '—';
  return amount < 10_000 ? amount.toLocaleString('en-US') : COMPACT.format(amount);
}

/** Hours of running time, or minutes when under one hour. */
export function duration(seconds: number): { unit: 'hours' | 'minutes'; value: string } {
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return { unit: 'minutes', value: String(minutes) };
  return { unit: 'hours', value: decimal(minutes / 60) };
}

export function coreHours(totals: Pick<OwnerResourceTotals, 'cpu_core_seconds'>): number {
  return totals.cpu_core_seconds / HOUR;
}

export function gibHours(totals: Pick<OwnerResourceTotals, 'memory_byte_seconds'>): number {
  return totals.memory_byte_seconds / HOUR / GIB;
}

/**
 * Whether CPU and memory describe noticeably less than the running time: measurement skips gaps in
 * host reports. Small differences are sampling, not missing data.
 */
export function partlyMeasured(totals: OwnerResourceTotals): boolean {
  return totals.running_seconds > 60 && totals.measured_seconds < totals.running_seconds * 0.9;
}

/** Input and output tokens together; null when either is unknown. */
export function tokenTotal(usage: AdminUsageAggregate): number | null {
  const tokensIn = finite(usage.totals?.tokens_in);
  const tokensOut = finite(usage.totals?.tokens_out);
  return tokensIn === null || tokensOut === null ? null : tokensIn + tokensOut;
}

/**
 * The share of input tokens read from the cache. Only a ratio both sides fully report is shown.
 * Input already includes cached input.
 */
export function cachedShare(usage: AdminUsageAggregate): number | null {
  const totals = usage.totals;
  const unknown = usage.unknown_rows;
  if (!totals || totals.tokens_in == null || totals.cache_read == null) return null;
  if (unknown && (unknown.tokens_in > 0 || unknown.cache_read > 0)) return null;
  if (totals.tokens_in <= 0 || totals.cache_read > totals.tokens_in) return null;
  return totals.cache_read / totals.tokens_in;
}

/** `42%`; a share above zero and below 1% reads `<1%`, as in Context, and an unknown one a dash. */
export function formatShare(share: number | null): string {
  if (share === null || !Number.isFinite(share)) return '—';
  return share > 0 && share < 0.01 ? '<1%' : `${Math.round(share * 100)}%`;
}

/** Whether a known reasoning total leaves out calls that did not report one. */
export function reasoningPartly(usage: AdminUsageAggregate): boolean {
  return usage.totals?.reasoning != null && (usage.unknown_rows?.reasoning ?? 0) > 0;
}

export interface ChartDay {
  date: string;
  /** False for the bucket that ends now, which is still going. */
  whole: boolean;
  tokens: AdminUsageDay | null;
  resources: OwnerResourceDay | null;
}

/** Join the two histories by UTC date, in the resources' order. */
export function chartDays(
  tokens: AdminUsageDay[] | undefined,
  resources: OwnerResourceDay[] | undefined,
): ChartDay[] {
  const tokensByDate = new Map((tokens ?? []).map((day) => [day.date, day]));
  const resourcesByDate = new Map((resources ?? []).map((day) => [day.date, day]));
  const dates = resources?.length ? resources : (tokens ?? []);
  return dates.map((day) => ({
    date: day.date,
    // A bucket clipped by the range's start is still whole; one clipped by now is not.
    whole: Date.parse(day.until) % 86_400_000 === 0,
    tokens: tokensByDate.get(day.date) ?? null,
    resources: resourcesByDate.get(day.date) ?? null,
  }));
}

/** One day's value of a metric, in the unit its tiles use. Null is unknown, not zero. */
export function dayValue(day: ChartDay, metric: ChartMetric): number | null {
  if (metric === 'tokens') {
    if (!day.tokens) return null;
    return day.tokens.usage.run_count === 0 ? 0 : tokenTotal(day.tokens.usage);
  }
  if (!day.resources) return null;
  if (metric === 'running') return day.resources.running_seconds / HOUR;
  if (day.resources.measured_seconds === 0) return day.resources.running_seconds > 0 ? null : 0;
  return metric === 'cpu' ? coreHours(day.resources) : gibHours(day.resources);
}

/** A chart value in the metric's own words, without the unit. */
export function formatDayValue(metric: ChartMetric, value: number | null): string {
  if (value === null) return '—';
  return metric === 'tokens' ? compactCount(value) : decimal(value);
}

/** `Oct 9`, for a UTC calendar date; `Oct 9, 2025` with `withYear`. */
function shortDay(date: string, locale: string, withYear = false): string {
  const time = Date.parse(`${date}T00:00:00Z`);
  if (!Number.isFinite(time)) return date;
  return new Date(time).toLocaleDateString(locale, {
    month: 'short',
    day: 'numeric',
    ...(withYear ? { year: 'numeric' } : {}),
    timeZone: 'UTC',
  });
}

/** A bucket's name: its day, the Monday its week starts, or its month. */
export function bucketLabel(
  date: string,
  bucket: UsageBucket,
  locale: string,
  withYear: boolean,
): string {
  if (bucket !== 'month') return shortDay(date, locale, withYear);
  const time = Date.parse(`${date}T00:00:00Z`);
  if (!Number.isFinite(time)) return date;
  return new Date(time).toLocaleDateString(locale, {
    month: 'short',
    ...(withYear ? { year: 'numeric' } : {}),
    timeZone: 'UTC',
  });
}

/** Whether a chart's buckets span more than one calendar year. */
export function crossesYear(dates: string[]): boolean {
  return dates.length > 1 && dates[0].slice(0, 4) !== dates[dates.length - 1].slice(0, 4);
}

/** The range's first and last UTC days, as the reader's language writes dates. */
export function rangeSpan(period: UsageRange, locale: string): { since: string; until: string } {
  const sinceDay = period.since.slice(0, 10);
  // `until` is now, or a midnight that ends the previous day.
  const untilMs = Date.parse(period.until) - 1;
  const untilDay = Number.isFinite(untilMs)
    ? new Date(untilMs).toISOString().slice(0, 10)
    : sinceDay;
  const withYear = sinceDay.slice(0, 4) !== untilDay.slice(0, 4) || period.preset === 'all';
  return {
    since: shortDay(sinceDay, locale, withYear),
    until: shortDay(untilDay, locale, withYear),
  };
}

/**
 * Which days get a label under the chart: every one up to `most`, otherwise at most five spread
 * evenly.
 */
export function tickIndexes(days: number, most = 8): number[] {
  if (days <= most) return Array.from({ length: days }, (_, index) => index);
  const count = Math.min(5, most);
  const step = (days - 1) / (count - 1);
  return Array.from({ length: count }, (_, index) => Math.round(index * step));
}

/**
 * The reader's clock time at the 00:00 UTC that starts ``atMs``'s day, such as
 * `8:00` in Beijing; null when the reader's clock already reads UTC there.
 */
export function utcMidnightLocal(atMs: number, locale: string, timeZone?: string): string | null {
  const at = new Date(atMs);
  if (!Number.isFinite(at.getTime())) return null;
  const midnight = Date.UTC(at.getUTCFullYear(), at.getUTCMonth(), at.getUTCDate());
  const options: Intl.DateTimeFormatOptions = { hour: 'numeric', minute: '2-digit' };
  const local = new Intl.DateTimeFormat(locale, { ...options, timeZone }).format(midnight);
  const utc = new Intl.DateTimeFormat(locale, { ...options, timeZone: 'UTC' }).format(midnight);
  return local === utc ? null : local;
}

/** `in 18 minutes`, `3 hours ago`, in the reader's language. */
export function relativeTime(iso: string, nowMs: number, locale: string): string {
  const seconds = (Date.parse(iso) - nowMs) / 1000;
  if (!Number.isFinite(seconds)) return '—';
  const format = new Intl.RelativeTimeFormat(locale, { numeric: 'always' });
  const minutes = Math.round(seconds / 60);
  if (Math.abs(minutes) < 60) return format.format(minutes, 'minute');
  const hours = Math.round(seconds / HOUR);
  if (Math.abs(hours) < 24) return format.format(hours, 'hour');
  return format.format(Math.round(seconds / 86_400), 'day');
}
