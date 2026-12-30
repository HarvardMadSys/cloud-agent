'use client';

import { useState } from 'react';

import { bucketLabel, tickIndexes } from '@/lib/api/usagePresent';
import { useLocale } from '@/components/providers/LocaleProvider';
import type { OperatorModelUsage } from '@/lib/api/adminOperatorModels';
import { formatUsd } from '@/lib/money';
import { dayBar } from '@/design/colors/charts';

import { costByDay } from './connectionForm';

/** One bar per UTC day. The table under it says the same in words, so a reader's voice skips it. */
export function CostChart({
  usage,
  from,
  to,
}: {
  usage: OperatorModelUsage;
  from: string;
  to: string;
}) {
  const { t, locale } = useLocale();
  const [pointed, setPointed] = useState<number | null>(null);
  const days = costByDay(usage, from, to);
  const peak = Math.max(...days.map(({ cost }) => cost));
  if (peak <= 0) return null;
  const ticks = new Set(tickIndexes(days.length));
  // The day pointed at, otherwise the latest.
  const shown = Math.min(pointed ?? days.length - 1, days.length - 1);
  const name = (day: string) =>
    bucketLabel(day, 'day', locale, from.slice(0, 4) !== to.slice(0, 4));
  return (
    <div aria-hidden="true" data-testid="cost-chart" className="[container-type:inline-size]">
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 text-[13px] leading-5">
        <span className="text-secondary">{t('adminModels.usage.costByDay')}</span>
        <span className="tabular-nums">
          {name(days[shown].day)} · {formatUsd(days[shown].cost)}
        </span>
      </div>
      <div
        className="mt-3 flex h-28 items-end gap-[3px] border-b border-border"
        onMouseLeave={() => setPointed(null)}
      >
        {days.map(({ day, cost }, index) => (
          <div
            key={day}
            onMouseEnter={() => setPointed(index)}
            className="group flex h-full min-w-0 flex-1 items-end justify-center"
          >
            {cost > 0 ? (
              <span
                className={`block w-full max-w-16 rounded-t transition-colors motion-reduce:transition-none ${dayBar(index === shown, false, cost, 'cost')}`}
                style={{ height: `${Math.max(2, (cost / peak) * 100)}%` }}
              />
            ) : null}
          </div>
        ))}
      </div>
      <div className="relative mt-1.5 h-4 text-xs text-muted">
        {days.map(({ day }, index) => {
          if (!ticks.has(index)) return null;
          const at = ((index + 0.5) / days.length) * 100;
          // Under its bar; one of the outer bars' names stands inside the chart's edges.
          const edge = `clamp(0px, calc(${at}cqw - 50%), calc(100cqw - 100%))`;
          return (
            <span
              key={day}
              className="absolute left-0 top-0 whitespace-nowrap"
              style={{ transform: `translateX(${edge})` }}
            >
              {name(day)}
            </span>
          );
        })}
      </div>
    </div>
  );
}
