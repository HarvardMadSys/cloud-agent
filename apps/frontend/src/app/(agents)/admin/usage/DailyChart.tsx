'use client';

// Each bar is a link to that UTC day in Activity.

import Link from 'next/link';
import { useState } from 'react';

import { tickIndexes } from '@/lib/api/usagePresent';
import { Section } from '@/components/ui/Section';
import { SegmentedControl } from '@/components/ui/SegmentedControl';
import type { AdminUsageDay, AdminUsageDayCost, AdminUsageFilters } from '@/lib/api/adminUsage';

import { chartDays, latestDay, type ChartMeasure } from './chartDays';
import { dayBarClass, shortDay } from './dashboard';
import { FittedFigure } from './FittedFigure';
import { activityHref, runsHref } from './present';

const REPORTED: { value: ChartMeasure; label: string; name: string }[] = [
  { value: 'turns', label: 'Turns', name: 'Turns' },
  { value: 'tokens_in', label: 'Input tokens', name: 'Input tokens' },
  { value: 'tokens_out', label: 'Output tokens', name: 'Output tokens' },
];
const WITH_COST = [...REPORTED, { value: 'cost', label: 'Cost', name: 'Estimated cost' } as const];

/** So many days have the room to say each one's value over its bar. */
const FEW_DAYS = 8;
/** What `FittedFigure` over a bar goes by. */
const CHART = '[container-type:inline-size]';
/** On the narrowest phones seven days stand closer than their labels are wide. */
const SECOND_LABEL = '[@container(max-width:21rem)]:hidden';
const VALUE = '[@container(max-width:21rem)]:tracking-tighter';

export function MeasureControl({
  value,
  cost,
  onChange,
}: {
  value: ChartMeasure;
  cost: boolean;
  onChange: (measure: ChartMeasure) => void;
}) {
  return (
    <SegmentedControl
      kind="pressed"
      label="Chart"
      items={cost ? WITH_COST : REPORTED}
      value={value}
      onChange={onChange}
    />
  );
}

export function DailyChart({
  days,
  costs,
  readAt,
  filters,
}: {
  days: AdminUsageDay[];
  /** Null where the relay recorded none, and from a server that does not give them by day. */
  costs: AdminUsageDayCost[] | null;
  /** When the answer was read. */
  readAt: number;
  filters: AdminUsageFilters;
}) {
  const [chosen, setChosen] = useState<ChartMeasure>('turns');
  const [pointed, setPointed] = useState<number | null>(null);
  if (days.length === 0) return null;
  const measure = chosen === 'cost' && !costs ? 'turns' : chosen;
  const read = chartDays(days, measure, costs, readAt);
  const peak = Math.max(0, ...read.map(({ value }) => value ?? 0));
  const few = days.length <= FEW_DAYS;
  const width = few ? 'w-3/5 max-w-14' : 'w-full max-w-16';
  const ticks = new Set(tickIndexes(days.length, FEW_DAYS));
  // The day pointed at, otherwise the latest.
  const shown = pointed !== null && pointed < days.length ? pointed : latestDay(days, readAt);
  const name = WITH_COST.find((item) => item.value === measure)?.name ?? '';
  return (
    <Section
      title="Per day"
      label={`${name} per day`}
      actions={<MeasureControl value={measure} cost={costs !== null} onChange={setChosen} />}
    >
      <p className="text-right text-xs leading-5 tabular-nums text-secondary">
        {read[shown].reading}
      </p>
      <div className={`relative mt-1 h-44 border-b border-border ${CHART}`}>
        {!few && (
          <>
            <div className="absolute inset-x-0 top-0 border-t border-dashed border-border-strong" />
            <span className="absolute left-0 top-1 text-xs tabular-nums text-muted">
              {read.find(({ value }) => value === peak)?.short ?? '0'}
            </span>
          </>
        )}
        <div className="flex h-full items-end gap-[3px] pt-6">
          {days.map((day, index) => {
            const { value, partial, exact, reading } = read[index];
            const height = peak > 0 && value ? Math.max(2, (value / peak) * 100) : 0;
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
                aria-label={reading}
                title={exact === null ? undefined : `${shortDay(day.date)}: ${exact}`}
                onMouseEnter={() => setPointed(index)}
                onMouseLeave={() => setPointed(null)}
                onFocus={() => setPointed(index)}
                onBlur={() => setPointed(null)}
                className="group relative flex h-full min-w-0 flex-1 items-end justify-center focus-visible:outline-none"
              >
                {value === null ? (
                  <span className={`block border-t-2 border-dotted border-muted ${width}`} />
                ) : (
                  <span
                    data-shown={index === shown || undefined}
                    className={`block rounded-t transition-colors ${width} group-focus-visible:ring-2 group-focus-visible:ring-focus ${dayBarClass(
                      index === shown,
                      partial,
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
                    <FittedFigure full={read[index].full} short={read[index].short} />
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

/** At both ends the label's box is as wide as its day, so a wider label stays inside the chart. */
function tickPosition(index: number, total: number): React.CSSProperties {
  const minWidth = `${100 / total}%`;
  if (index === 0) return { left: 0, minWidth };
  if (index === total - 1) return { right: 0, minWidth };
  return { left: `${((index + 0.5) / total) * 100}%`, transform: 'translateX(-50%)' };
}
