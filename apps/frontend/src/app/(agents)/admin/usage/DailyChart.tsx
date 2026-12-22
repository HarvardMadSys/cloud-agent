'use client';

// The Usage page's chart: one bar per UTC day for the metric chosen in the
// tabs above it, with the day under the pointer or the keyboard read out at
// the end of the tab row. Each bar is a link to that day in Activity.

import Link from 'next/link';
import { useState } from 'react';

import {
  SLIDING_INDICATOR,
  SLIDING_STRIP,
  useSlidingIndicator,
} from '@/components/ui/useSlidingIndicator';
import type { AdminUsageDay, AdminUsageFilters } from '@/lib/api/adminUsage';

import { FINE_PRINT, VIEW_TAB } from '../console';
import { number } from '../shared';
import {
  dayBarClass,
  formatMetric,
  isPartialDay,
  metricValue,
  shortDay,
  tickIndexes,
  type UsageMetric,
} from './dashboard';
import { activityHref, runsHref } from './present';

const CHART_METRICS: { metric: UsageMetric; label: string }[] = [
  { metric: 'tokens_in', label: 'Input tokens' },
  { metric: 'tokens_out', label: 'Output tokens' },
  { metric: 'turns', label: 'Turns' },
];

//: A view tab that is a pressed button: the chart's metrics are one group of toggles.
//: Its underline is one rule that slides between them (`useSlidingIndicator`),
//: and the tab's own until that is placed.
const METRIC_TAB = `${VIEW_TAB} aria-pressed:border-foreground aria-pressed:font-medium aria-pressed:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus group-data-[sliding]/strip:aria-pressed:border-b-transparent`;

export function DailyChart({
  days,
  filters,
}: {
  days: AdminUsageDay[];
  filters: AdminUsageFilters;
}) {
  const [metric, setMetric] = useState<UsageMetric>('tokens_in');
  const [pointed, setPointed] = useState<number | null>(null);
  // `days.length === 0` because the tabs are not drawn without a day.
  const rule = useSlidingIndicator<HTMLDivElement>(metric, days.length === 0);
  if (days.length === 0) return null;
  const values = days.map((day) => metricValue(day.usage, metric));
  const peak = Math.max(0, ...values.map((value) => value ?? 0));
  const ticks = new Set(tickIndexes(days.length));
  // The day being read out: the one pointed at, otherwise the latest.
  const shown = pointed !== null && pointed < days.length ? pointed : days.length - 1;
  const label = CHART_METRICS.find((item) => item.metric === metric)?.label ?? '';
  return (
    <section aria-label={`${label} by day`}>
      <div className="flex flex-wrap items-center gap-x-5 border-b border-border">
        <div
          ref={rule.strip}
          role="group"
          aria-label="Chart"
          className={`flex flex-wrap gap-x-5 ${SLIDING_STRIP}`}
        >
          {CHART_METRICS.map((item) => (
            <button
              key={item.metric}
              type="button"
              aria-pressed={item.metric === metric}
              onClick={() => setMetric(item.metric)}
              className={METRIC_TAB}
            >
              {item.label}
            </button>
          ))}
          <span
            ref={rule.indicator}
            aria-hidden="true"
            className={`${SLIDING_INDICATOR} -mt-0.5 h-0.5 bg-foreground`}
          />
        </div>
        <p className="ml-auto py-2 text-xs leading-5 tabular-nums text-foreground">
          {dayReading(days[shown], metric)}
        </p>
      </div>
      <div className="relative mt-5 h-44 border-b border-border">
        <div className="absolute inset-x-0 top-0 border-t border-dashed border-border-strong" />
        <span className="absolute left-0 top-1 text-xs tabular-nums text-muted">
          {formatMetric(peak)}
        </span>
        <div className="flex h-full items-end gap-[3px] pt-6">
          {days.map((day, index) => {
            const value = values[index];
            const height = peak > 0 && value ? Math.max(2, (value / peak) * 100) : 0;
            // A day with turns but no recorded value is unknown, not zero, so
            // it is marked instead of drawn as an empty bar.
            const unknown = value === null && day.usage.run_count > 0;
            const href = runsHref(filters, {
              dimension: 'day',
              since: day.since,
              until: day.until,
            });
            return (
              <Link
                key={day.date}
                href={href ?? activityHref(filters)}
                prefetch={false}
                aria-label={dayReading(day, metric)}
                onMouseEnter={() => setPointed(index)}
                onMouseLeave={() => setPointed(null)}
                onFocus={() => setPointed(index)}
                onBlur={() => setPointed(null)}
                className="group flex h-full min-w-0 flex-1 items-end justify-center focus-visible:outline-none"
              >
                {unknown ? (
                  <span className="block w-full max-w-16 border-t-2 border-dotted border-muted" />
                ) : (
                  <span
                    data-shown={index === shown || undefined}
                    className={`block w-full max-w-16 rounded-t transition-colors group-focus-visible:ring-2 group-focus-visible:ring-focus ${dayBarClass(
                      index === shown,
                      isPartialDay(day),
                      height,
                    )}`}
                    style={{ height: `${height}%` }}
                  />
                )}
              </Link>
            );
          })}
        </div>
      </div>
      <div className="relative mt-1.5 h-4 text-xs tabular-nums text-muted">
        {days.map((day, index) =>
          ticks.has(index) ? (
            <span
              key={day.date}
              className="absolute top-0 whitespace-nowrap"
              style={tickPosition(index, days.length)}
            >
              {shortDay(day.date)}
            </span>
          ) : null,
        )}
      </div>
      <p className={`${FINE_PRINT} mt-3`}>
        UTC days. A bar opens that day in Activity; a name in the lists below narrows the page to
        it.
      </p>
    </section>
  );
}

/** Where a day's label sits: under its bar, kept inside the chart at both ends. */
function tickPosition(index: number, total: number): React.CSSProperties {
  if (index === 0) return { left: 0 };
  if (index === total - 1) return { right: 0 };
  return { left: `${((index + 0.5) / total) * 100}%`, transform: 'translateX(-50%)' };
}

/** One day as the chart reads it out: `Sep 23 · 1.2M · 17 turns`. */
function dayReading(day: AdminUsageDay, metric: UsageMetric): string {
  const name = `${shortDay(day.date)}${isPartialDay(day) ? ' (part of the day)' : ''}`;
  const turns = day.usage.run_count;
  if (turns === 0) return `${name} · no turns`;
  const value = metricValue(day.usage, metric);
  const turnText = `${number(turns)} turn${turns === 1 ? '' : 's'}`;
  if (metric === 'turns') return `${name} · ${turnText}`;
  if (value === null) return `${name} · ${turnText}, no usage reported yet`;
  return `${name} · ${formatMetric(value)} · ${turnText}`;
}
