// How the Admin Usage page's numbers read: shortened for a headline, compared
// with the window before, and qualified when they are not final. Which turns
// they count and where their links lead is in `present.ts`.
//
// Separate from `page.tsx` because Next type-checks a page's exports, and
// tested directly rather than only through the rendered page.

import type { AdminUsageAggregate, AdminUsageDay, AdminUsageFilters } from '@/lib/api/adminUsage';

const DAY_MS = 86_400_000;

/**
 * What a selection can be measured by: its turns and the tokens their agents
 * reported. There is no cost or model-call count: agents report neither, and
 * each owner's provider bills its own connection.
 */
export type UsageMetric = 'turns' | 'tokens_in' | 'tokens_out';

/** How the toolbar names each identity a selection can be narrowed to. */
export const IDENTITY_LABELS = {
  user_id: 'User',
  model: 'Model',
  runtime: 'Agent',
  repo: 'Repository',
} as const;

/**
 * One metric of an aggregate as a number.
 *
 * Null means no agent reported the metric, never zero: a turn whose agent
 * reported nothing has no known tokens, and adding it as 0 would understate
 * the total.
 */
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

/** A count short enough for a headline: 9,907 stays whole, 397,212,004 reads 397M. */
export function compactCount(value: number | null | undefined): string {
  if (typeof value !== 'number' || !Number.isFinite(value)) return '—';
  return Math.abs(value) < 10_000 ? value.toLocaleString('en-US') : COMPACT.format(value);
}

/** A metric's value as the headline shows it, with the exact figure when it was shortened. */
export function metricDisplay(
  aggregate: AdminUsageAggregate,
  metric: UsageMetric,
): { display: string; exact: string | null } {
  const value = metricValue(aggregate, metric);
  const display = compactCount(value);
  const whole = value === null ? null : value.toLocaleString('en-US');
  return { display, exact: whole !== display ? whole : null };
}

/** A chart value, shortened as the headline shortens it. */
export function formatMetric(value: number | null): string {
  return value === null ? '—' : compactCount(value);
}

/** Input and output tokens together, or null while neither was reported. */
export function reportedTokens(aggregate: AdminUsageAggregate): number | null {
  const totals = aggregate.totals;
  if (!totals || (totals.tokens_in == null && totals.tokens_out == null)) return null;
  return (totals.tokens_in ?? 0) + (totals.tokens_out ?? 0);
}

/**
 * The same selection one window earlier: equally long, ending where this one
 * starts, with the same identities. Null for a window that cannot be read.
 */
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

/** How a tooltip names the previous window: `previous 7 days`, or `previous window`. */
export function previousLabel(filters: AdminUsageFilters): string {
  const span = Date.parse(filters.until ?? '') - Date.parse(filters.since ?? '');
  const days = span / DAY_MS;
  if (!Number.isInteger(days) || days < 1) return 'previous window';
  return days === 1 ? 'previous day' : `previous ${days} days`;
}

/** UTC calendar days as a tooltip names them: `Sep 3 – Sep 10`, or `Sep 3` alone. */
export function dayRange(firstDay: string, lastDay: string): string {
  return firstDay === lastDay ? shortDay(firstDay) : `${shortDay(firstDay)} – ${shortDay(lastDay)}`;
}

/**
 * How the headline names the UTC days a cost is compared with:
 * `previous 8 UTC days`; its tooltip adds the days themselves ({@link dayRange}).
 * The relay records cost by whole UTC day, so the comparison is days rather
 * than the previous window.
 */
export function previousDaysName(days: { first_day: string; last_day: string }): string {
  const count = Math.round((Date.parse(days.last_day) - Date.parse(days.first_day)) / DAY_MS) + 1;
  return `previous ${count === 1 ? 'UTC day' : `${count} UTC days`}`;
}

/**
 * The change from the previous window, as `+18%` or `−5%`, or `873×` past tenfold.
 *
 * Null when there is nothing to measure against: an unrecorded value on either
 * side, or a previous value of zero, which no percentage describes.
 */
export function change(current: number | null, previous: number | null): string | null {
  if (current === null || previous === null || previous <= 0) return null;
  const percent = Math.round(((current - previous) / previous) * 100);
  if (percent === 0) return '0%';
  // Past tenfold a percentage stops reading as one ("+87,180%"); say how many times.
  if (current >= previous * 10) return `${Math.round(current / previous).toLocaleString('en-US')}×`;
  return `${percent > 0 ? '+' : '−'}${Math.abs(percent).toLocaleString('en-US')}%`;
}

/**
 * How small the previous value may be, as a share of the current one, and
 * still be read as a change. Below a tenth of it the baseline is near zero:
 * 7 turns becoming 490 reads `70×` (`+6,900%`), which says how little there
 * was before rather than how much changed, so the previous value is shown
 * instead, and the change moves to the tooltip.
 */
export const NEAR_ZERO_BASELINE = 0.1;

/** The change from the previous window as the headline shows it. */
export interface ChangeReading {
  /** `+18%`, `10×` at tenfold, or `from 7` when the previous value is a near-zero baseline. */
  text: string;
  /** True when `text` names the previous value rather than the change. */
  absolute: boolean;
  /**
   * The change as {@link change} reads it, for a tooltip, even where `text`
   * is the previous value.
   */
  relative: string | null;
}

/**
 * How the headline reads a change: as {@link change} reads it, or, from a
 * near-zero baseline (see {@link NEAR_ZERO_BASELINE}), as the previous value:
 * `from 7`, `from 0`. Null when either side is unrecorded, or both are zero.
 */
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

/**
 * The share of input tokens read from the cache.
 *
 * Only a ratio both sides fully report is shown: a request that did not report
 * one of the two would make it a guess, and a cache read larger than the input
 * means the two were not counted the same way.
 */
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
 * What keeps these numbers from being final.
 *
 * `clauses` is the one line the page shows, and only when it is not empty:
 * turns not finished, whether still queued or running (`active_runs`, every
 * turn in neither final state), and turns not fully counted. `detail` is the
 * breakdown behind it, for a tooltip.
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

/**
 * A group's share of the selection, for the bar beside it.
 *
 * Measured by reported tokens when the selection has any, else by turns, so
 * a selection whose agents reported nothing still ranks by use.
 */
export function share(group: AdminUsageAggregate, whole: AdminUsageAggregate): number {
  for (const measure of [reportedTokens, (usage: AdminUsageAggregate) => usage.run_count]) {
    const total = measure(whole);
    if (total !== null && total > 0) {
      return Math.min(1, Math.max(0, (measure(group) ?? 0) / total));
    }
  }
  return 0;
}

/** `Sep 23`, for a UTC calendar date or an instant. */
export function shortDay(value: string | null | undefined): string {
  const time = Date.parse(value ?? '');
  if (!Number.isFinite(time)) return '—';
  return new Date(time).toLocaleDateString('en-US', {
    month: 'short',
    day: 'numeric',
    timeZone: 'UTC',
  });
}

/** True when the window covers only part of this UTC day, as its first and last days can. */
export function isPartialDay(day: AdminUsageDay): boolean {
  return Date.parse(day.until) - Date.parse(day.since) < DAY_MS;
}

/**
 * A bar of the chart: each day in the muted ink, at 3:1 or more on the page in
 * both themes, and the day read out above the chart (the latest, or the one
 * pointed at) in the foreground ink. Neither is the accent, which marks the
 * brand and the primary action only. A day the window covers only part of is
 * outlined in its ink over a quarter of it, not faded, so its edge keeps the
 * ink's contrast. The outline is drawn inside the bar's edge, so it adds no
 * height: a bar of a few pixels stays as tall as its value, and is filled by
 * its outline. A day with nothing to draw takes no bar at all.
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

/** Which days get a label under the chart: every one up to eight, otherwise five spread evenly. */
export function tickIndexes(days: number): number[] {
  if (days <= 8) return Array.from({ length: days }, (_, index) => index);
  const ticks = 5;
  const step = (days - 1) / (ticks - 1);
  return Array.from({ length: ticks }, (_, index) => Math.round(index * step));
}
