'use client';

// Each bar is a link to that UTC day in Activity.

import Link from 'next/link';
import { useState } from 'react';

import { tickIndexes } from '@/components/features/usage/usagePresent';
import { Section } from '@/components/ui/Section';
import { SegmentedControl } from '@/components/ui/SegmentedControl';
import type { AdminUsageDay, AdminUsageFilters } from '@/lib/api/adminUsage';
import { compactCount } from '@/lib/metricFormat';

import { number } from '../shared';
import { dayBarClass, isPartialDay, metricValue, shortDay, type UsageMetric } from './dashboard';
import { FittedFigure } from './FittedFigure';
import { activityHref, runsHref } from './present';

const CHART_METRICS: { value: UsageMetric; label: string }[] = [
  { value: 'turns', label: 'Turns' },
  { value: 'tokens_in', label: 'Input tokens' },
  { value: 'tokens_out', label: 'Output tokens' },
];

/** So many days have the room to say each one's value over its bar. */
const FEW_DAYS = 8;
/** What `FittedFigure` over a bar goes by. */
const CHART = '[container-type:inline-size]';
/** On the narrowest phones seven days stand closer than their labels are wide. */
const SECOND_LABEL = '[@container(max-width:21rem)]:hidden';
const VALUE = '[@container(max-width:21rem)]:tracking-tighter';

export function MeasureControl({
  value,
  onChange,
}: {
  value: UsageMetric;
  onChange: (metric: UsageMetric) => void;
}) {
  return (
    <SegmentedControl
      kind="pressed"
      label="Chart"
      items={CHART_METRICS}
      value={value}
      onChange={onChange}
    />
  );
}

export function DailyChart({
  days,
  filters,
}: {
  days: AdminUsageDay[];
  filters: AdminUsageFilters;
}) {
  const [metric, setMetric] = useState<UsageMetric>('turns');
  const [pointed, setPointed] = useState<number | null>(null);
  if (days.length === 0) return null;
  const values = days.map((day) => metricValue(day.usage, metric));
  const peak = Math.max(0, ...values.map((value) => value ?? 0));
  const few = days.length <= FEW_DAYS;
  const width = few ? 'w-3/5 max-w-14' : 'w-full max-w-16';
  const ticks = new Set(tickIndexes(days.length, FEW_DAYS));
  // The day pointed at, otherwise the latest.
  const shown = pointed !== null && pointed < days.length ? pointed : days.length - 1;
  const label = CHART_METRICS.find((item) => item.value === metric)?.label ?? '';
  return (
    <Section
      title="Per day"
      label={`${label} per day`}
      actions={<MeasureControl value={metric} onChange={setMetric} />}
    >
      <p className="text-right text-xs leading-5 tabular-nums text-secondary">
        {dayReading(days[shown], metric)}
      </p>
      <div className={`relative mt-1 h-44 border-b border-border ${CHART}`}>
        {!few && (
          <>
            <div className="absolute inset-x-0 top-0 border-t border-dashed border-border-strong" />
            <span className="absolute left-0 top-1 text-xs tabular-nums text-muted">
              {compactCount(peak)}
            </span>
          </>
        )}
        <div className="flex h-full items-end gap-[3px] pt-6">
          {days.map((day, index) => {
            const value = values[index];
            const height = peak > 0 && value ? Math.max(2, (value / peak) * 100) : 0;
            // A day with turns but no recorded value is unknown, not zero.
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
                title={value === null ? undefined : `${shortDay(day.date)}: ${number(value)}`}
                onMouseEnter={() => setPointed(index)}
                onMouseLeave={() => setPointed(null)}
                onFocus={() => setPointed(index)}
                onBlur={() => setPointed(null)}
                className="group relative flex h-full min-w-0 flex-1 items-end justify-center focus-visible:outline-none"
              >
                {unknown ? (
                  <span className={`block border-t-2 border-dotted border-muted ${width}`} />
                ) : (
                  <span
                    data-shown={index === shown || undefined}
                    className={`block rounded-t transition-colors ${width} group-focus-visible:ring-2 group-focus-visible:ring-focus ${dayBarClass(
                      index === shown,
                      isPartialDay(day),
                      height,
                    )}`}
                    style={{ height: `${height}%` }}
                  />
                )}
                {few && (
                  <span
                    className={`absolute inset-x-0 mb-1 text-center text-xs leading-4 tabular-nums text-secondary ${VALUE}`}
                    style={{ bottom: `${height}%` }}
                  >
                    <BarValue value={unknown ? null : (value ?? 0)} metric={metric} />
                  </span>
                )}
              </Link>
            );
          })}
        </div>
      </div>
      <div className={`relative mt-1.5 h-4 text-xs tabular-nums text-muted ${CHART}`}>
        {days.map((day, index) =>
          ticks.has(index) ? (
            <span
              key={day.date}
              className={`absolute top-0 whitespace-nowrap text-center ${
                few && (days.length - index) % 2 === 0 ? SECOND_LABEL : ''
              }`}
              style={tickPosition(index, days.length)}
            >
              {shortDay(day.date)}
            </span>
          ) : null,
        )}
      </div>
    </Section>
  );
}

/** Turns in full, or shortened as tokens are where their bars are too narrow for it. */
function BarValue({ value, metric }: { value: number | null; metric: UsageMetric }) {
  const short = compactCount(value);
  const full = metric === 'turns' && value !== null ? number(value) : short;
  return <FittedFigure full={full} short={short} />;
}

/** At both ends the label's box is as wide as its day, so a wider label stays inside the chart. */
function tickPosition(index: number, total: number): React.CSSProperties {
  const minWidth = `${100 / total}%`;
  if (index === 0) return { left: 0, minWidth };
  if (index === total - 1) return { right: 0, minWidth };
  return { left: `${((index + 0.5) / total) * 100}%`, transform: 'translateX(-50%)' };
}

/** `Sep 23 · 1.2M · 17 turns`. */
function dayReading(day: AdminUsageDay, metric: UsageMetric): string {
  const name = `${shortDay(day.date)}${isPartialDay(day) ? ' (part of the day)' : ''}`;
  const turns = day.usage.run_count;
  if (turns === 0) return `${name} · no turns`;
  const value = metricValue(day.usage, metric);
  const turnText = `${number(turns)} turn${turns === 1 ? '' : 's'}`;
  if (metric === 'turns') return `${name} · ${turnText}`;
  if (value === null) return `${name} · ${turnText}, no usage reported yet`;
  return `${name} · ${compactCount(value)} · ${turnText}`;
}
