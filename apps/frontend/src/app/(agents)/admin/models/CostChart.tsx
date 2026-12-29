'use client';

import { useState } from 'react';

import { bucketLabel, tickIndexes } from '@/components/features/usage/usagePresent';
import { useLocale } from '@/components/providers/LocaleProvider';
import type { OperatorModelUsage } from '@/lib/api/adminOperatorModels';
import { formatUsd } from '@/lib/money';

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
    <div aria-hidden="true">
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
                className={`block w-full max-w-16 rounded-t transition-colors motion-reduce:transition-none ${index === shown ? 'bg-foreground' : 'bg-muted group-hover:bg-foreground'}`}
                style={{ height: `${Math.max(2, (cost / peak) * 100)}%` }}
              />
            ) : null}
          </div>
        ))}
      </div>
      <div className="mt-1.5 flex gap-[3px] text-xs text-muted">
        {days.map(({ day }, index) => (
          <span key={day} className="flex min-w-0 flex-1 justify-center whitespace-nowrap">
            {ticks.has(index) ? name(day) : null}
          </span>
        ))}
      </div>
    </div>
  );
}
