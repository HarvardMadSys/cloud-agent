// How the Usage page's numbers read: shortened, compared with the window before, and qualified when
// they are not final.

import type { AdminUsageAggregate, AdminUsageDay, AdminUsageFilters } from '@/lib/api/adminUsage';

const DAY_MS = 86_400_000;

export type UsageMetric = 'turns' | 'tokens_in' | 'tokens_out';

export const IDENTITY_LABELS = {
  user_id: 'User',
  model: 'Model',
  runtime: 'Agent',
  repo: 'Repository',
} as const;

/** Null means no agent reported the metric, never zero, which would understate the total. */
export function metricValue(aggregate: AdminUsageAggregate, metric: UsageMetric): number | null {
  if (metric === 'turns') return aggregate.run_count;
  const totals = aggregate.totals;
  if (!totals) return null;
  return totals[metric] ?? null;
}

const COMPACT = new Intl.NumberFormat('en-US', {
  notation: 'compact',
  maximumSignificantDigits: 3,
});

/** 9,907 stays whole; 397,212,004 reads 397M. */
export function compactCount(value: number | null | undefined): string {
  if (typeof value !== 'number' || !Number.isFinite(value)) return '—';
  return Math.abs(value) < 10_000 ? value.toLocaleString('en-US') : COMPACT.format(value);
}

export function metricDisplay(
  aggregate: AdminUsageAggregate,
  metric: UsageMetric,
): { display: string; exact: string | null } {
  const value = metricValue(aggregate, metric);
  const display = compactCount(value);
  const whole = value === null ? null : value.toLocaleString('en-US');
  return { display, exact: whole !== display ? whole : null };
}

/** Null while neither was reported. */
export function reportedTokens(aggregate: AdminUsageAggregate): number | null {
  const totals = aggregate.totals;
  if (!totals || (totals.tokens_in == null && totals.tokens_out == null)) return null;
  return (totals.tokens_in ?? 0) + (totals.tokens_out ?? 0);
}

/** The same selection one window earlier. Null for a window that cannot be read. */
export function previousWindow(filters: AdminUsageFilters): AdminUsageFilters | null {
  const since = Date.parse(filters.since ?? '');
  const until = Date.parse(filters.until ?? '');
  if (!Number.isFinite(since) || !Number.isFinite(until) || !(since < until)) return null;
  return {
    ...filters,
    since: new Date(since - (until - since)).toISOString(),
    until: new Date(since).toISOString(),
  };
}

/** `previous 7 days`, or `previous window`. */
export function previousLabel(filters: AdminUsageFilters): string {
  const span = Date.parse(filters.until ?? '') - Date.parse(filters.since ?? '');
  const days = span / DAY_MS;
  if (!Number.isInteger(days) || days < 1) return 'previous window';
  return days === 1 ? 'previous day' : `previous ${days} days`;
}

/** `Sep 3 – Sep 10`, or `Sep 3` alone. */
export function dayRange(firstDay: string, lastDay: string): string {
  return firstDay === lastDay ? shortDay(firstDay) : `${shortDay(firstDay)} – ${shortDay(lastDay)}`;
}

/** `previous 8 UTC days`: the relay records cost by whole UTC day. */
export function previousDaysName(days: { first_day: string; last_day: string }): string {
  const count = Math.round((Date.parse(days.last_day) - Date.parse(days.first_day)) / DAY_MS) + 1;
  return `previous ${count === 1 ? 'UTC day' : `${count} UTC days`}`;
}

/**
 * `+18%` or `−5%`, or `873×` past tenfold. Null when a side is unrecorded or the previous value is
 * zero.
 */
export function change(current: number | null, previous: number | null): string | null {
  if (current === null || previous === null || previous <= 0) return null;
  const percent = Math.round(((current - previous) / previous) * 100);
  if (percent === 0) return '0%';
  if (current >= previous * 10) return `${Math.round(current / previous).toLocaleString('en-US')}×`;
  return `${percent > 0 ? '+' : '−'}${Math.abs(percent).toLocaleString('en-US')}%`;
}

/**
 * Below this share of the current value the previous one is near zero, and `+6,900%` says how
 * little there was rather than how much changed: the previous value is shown instead.
 */
export const NEAR_ZERO_BASELINE = 0.1;

export interface ChangeReading {
  /** `+18%`, `10×`, or `from 7` over a near-zero baseline. */
  text: string;
  /** True when `text` names the previous value rather than the change. */
  absolute: boolean;
  /** The change even where `text` is the previous value, for a tooltip. */
  relative: string | null;
}

export function changeReading(
  current: number | null,
  previous: number | null,
  format: (value: number) => string = compactCount,
): ChangeReading | null {
  if (current === null || previous === null) return null;
  const relative = change(current, previous);
  if (previous < current * NEAR_ZERO_BASELINE) {
    return { text: `from ${format(previous)}`, absolute: true, relative };
  }
  return relative === null ? null : { text: relative, absolute: false, relative };
}

/** Null unless both sides are fully reported and counted the same way. */
export function cachedShare(aggregate: AdminUsageAggregate): number | null {
  const totals = aggregate.totals;
  const unknown = aggregate.unknown_rows;
  if (!totals || totals.tokens_in == null || totals.cache_read == null) return null;
  if (unknown && (unknown.tokens_in > 0 || unknown.cache_read > 0)) return null;
  if (totals.tokens_in <= 0 || totals.cache_read > totals.tokens_in) return null;
  return totals.cache_read / totals.tokens_in;
}

function count(value: number, noun: string): string {
  return `${value.toLocaleString('en-US')} ${noun}${value === 1 ? '' : 's'}`;
}

/**
 * What keeps these numbers from being final: `clauses` for the page's one line, `detail` for its
 * tooltip.
 */
export function notFinal(aggregate: AdminUsageAggregate): { clauses: string[]; detail: string[] } {
  const statuses = aggregate.status_counts;
  const clauses: string[] = [];
  if (aggregate.active_runs) {
    clauses.push(`${count(aggregate.active_runs, 'turn')} queued or running`);
  }
  const incomplete = aggregate.run_count - (statuses.available ?? 0);
  if (incomplete > 0) clauses.push(`${count(incomplete, 'turn')} not fully counted`);

  const detail: string[] = [];
  if (statuses.pending) detail.push(`${count(statuses.pending, 'turn')} without usage yet`);
  if (statuses.unavailable) {
    detail.push(`${count(statuses.unavailable, 'turn')} whose agent reported no usage`);
  }
  if (statuses.partial) detail.push(`${count(statuses.partial, 'turn')} partly counted`);
  return { clauses, detail };
}

/** Measured by reported tokens when the selection has any, else by turns. */
export function share(group: AdminUsageAggregate, whole: AdminUsageAggregate): number {
  for (const measure of [reportedTokens, (usage: AdminUsageAggregate) => usage.run_count]) {
    const total = measure(whole);
    if (total !== null && total > 0) {
      return Math.min(1, Math.max(0, (measure(group) ?? 0) / total));
    }
  }
  return 0;
}

/** `Sep 23`, in UTC. */
export function shortDay(value: string | null | undefined): string {
  const time = Date.parse(value ?? '');
  if (!Number.isFinite(time)) return '—';
  return new Date(time).toLocaleDateString('en-US', {
    month: 'short',
    day: 'numeric',
    timeZone: 'UTC',
  });
}

/** The window covers only part of this UTC day, as its first and last days can. */
export function isPartialDay(day: AdminUsageDay): boolean {
  return Date.parse(day.until) - Date.parse(day.since) < DAY_MS;
}

/**
 * Both inks keep 3:1 contrast in both themes. A partly covered day is outlined rather than faded,
 * so its edge keeps that contrast, inside the bar so it adds no height.
 */
export function dayBarClass(shown: boolean, partial: boolean, height: number): string {
  if (height <= 0) return '';
  if (partial) {
    return shown
      ? 'outline outline-2 -outline-offset-2 outline-foreground bg-foreground/25'
      : 'outline outline-2 -outline-offset-2 outline-muted bg-muted/25 group-hover:outline-foreground group-hover:bg-foreground/25';
  }
  return shown ? 'bg-foreground' : 'bg-muted group-hover:bg-foreground';
}

/** Every day up to eight, otherwise five spread evenly. */
export function tickIndexes(days: number): number[] {
  if (days <= 8) return Array.from({ length: days }, (_, index) => index);
  const ticks = 5;
  const step = (days - 1) / (ticks - 1);
  return Array.from({ length: ticks }, (_, index) => Math.round(index * step));
}
