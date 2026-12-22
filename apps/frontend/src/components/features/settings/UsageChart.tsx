'use client';

import { useState } from 'react';
import { useLocale } from '@/components/providers';
import type { UsageBucket } from '@/lib/api/ownerUsage';
import type { TranslationKey } from '@/lib/i18n/translate';
import {
  CHART_METRICS,
  bucketLabel,
  crossesYear,
  dayValue,
  formatDayValue,
  tickIndexes,
  type ChartDay,
  type ChartMetric,
} from './usagePresent';
import { SEGMENTED, segmentClass } from './UsageParts';

const CHART_LABEL: Record<ChartMetric, TranslationKey> = {
  tokens: 'settings.usage.chart.tokens',
  running: 'settings.usage.chart.running',
  cpu: 'settings.usage.chart.cpu',
  memory: 'settings.usage.chart.memory',
};

const CHART_TITLE: Record<UsageBucket, TranslationKey> = {
  day: 'settings.usage.chartLabel',
  week: 'usage.chart.byWeek',
  month: 'usage.chart.byMonth',
};

/**
 * One bar per bucket, drawn as the server summed it; nothing here adds buckets together. Without
 * `days`, which are still being read, the chart keeps its place and its switcher.
 */
export function UsageChart({ days, bucket }: { days: ChartDay[] | null; bucket: UsageBucket }) {
  const { t, locale } = useLocale();
  const [metric, setMetric] = useState<ChartMetric>('tokens');
  const [pointed, setPointed] = useState<number | null>(null);
  if (days?.length === 0) return null;
  const title = t(CHART_TITLE[bucket], { metric: t(CHART_LABEL[metric]) });
  const values = (days ?? []).map((day) => dayValue(day, metric));
  const withYear = crossesYear((days ?? []).map((day) => day.date));
  const name = (day: ChartDay) => bucketLabel(day.date, bucket, locale, withYear);
  const reading = (day: ChartDay, value: number | null) => {
    const partial = bucket === 'day' ? t('settings.usage.today') : t('usage.chart.soFar');
    return `${name(day)}${day.whole ? '' : ` (${partial})`} · ${
      value === null ? t('settings.usage.notRecorded') : formatDayValue(metric, value)
    }`;
  };
  let shown: string | null = null;
  if (days) {
    const index = pointed !== null && pointed < days.length ? pointed : days.length - 1;
    shown = reading(days[index], values[index]);
  }
  return (
    <section aria-label={title} aria-busy={!days} className="bg-surface px-4 py-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <MetricSwitch metric={metric} onChange={setMetric} />
        <p aria-hidden="true" className="text-[13px] leading-5 tabular-nums text-muted">
          {/* As wide as a reading, so that it wraps under the switcher where one does. */}
          {shown ?? <span className="inline-block w-44">{'\u00a0'}</span>}
        </p>
      </div>
      <Bars days={days} values={values} metric={metric} pointed={pointed} onPoint={setPointed} />
      <DateTicks days={days ?? []} name={name} />
      {days ? (
        <table className="sr-only">
          <caption>{title}</caption>
          <tbody>
            {days.map((day, index) => (
              <tr key={day.date}>
                <td>{reading(day, values[index])}</td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : null}
    </section>
  );
}

function MetricSwitch({
  metric,
  onChange,
}: {
  metric: ChartMetric;
  onChange: (metric: ChartMetric) => void;
}) {
  const { t } = useLocale();
  return (
    // Scrolls sideways when narrow; its padding leaves room for a focus ring.
    <div className="-m-1 min-w-0 overflow-x-auto p-1 [scrollbar-width:none]">
      <div role="group" aria-label={t('settings.usage.chartMetric')} className={SEGMENTED}>
        {CHART_METRICS.map((item) => (
          <button
            key={item}
            type="button"
            aria-pressed={item === metric}
            onClick={(event) => {
              onChange(item);
              reveal(event.currentTarget);
            }}
            onFocus={(event) => reveal(event.currentTarget)}
            className={segmentClass(item === metric)}
          >
            {t(CHART_LABEL[item])}
          </button>
        ))}
      </div>
    </div>
  );
}

function Bars({
  days,
  values,
  metric,
  pointed,
  onPoint,
}: {
  days: ChartDay[] | null;
  values: (number | null)[];
  metric: ChartMetric;
  pointed: number | null;
  onPoint: (index: number | null) => void;
}) {
  const peak = Math.max(0, ...values.map((value) => value ?? 0));
  return (
    <div aria-hidden="true" className="relative mt-4 h-36 border-b border-border">
      <div className="absolute inset-x-0 top-0 border-t border-dashed border-border" />
      {days ? (
        <span className="absolute left-0 top-1 text-[12px] tabular-nums text-muted">
          {formatDayValue(metric, peak)}
        </span>
      ) : null}
      <div className={`flex h-full items-end pt-6 ${values.length > 60 ? 'gap-px' : 'gap-[2px]'}`}>
        {(days ?? []).map((day, index) => {
          const value = values[index];
          const height = peak > 0 && value ? Math.max(2, (value / peak) * 100) : 0;
          return (
            <div
              key={day.date}
              onMouseEnter={() => onPoint(index)}
              onMouseLeave={() => onPoint(null)}
              className="group flex h-full min-w-0 flex-1 items-end justify-center"
            >
              {value === null ? (
                // Unknown, not zero: marked rather than drawn as an empty bar.
                <span className="block w-full max-w-8 border-t-2 border-dotted border-muted" />
              ) : (
                <span
                  className={`block w-full max-w-8 rounded-t-[3px] transition-colors motion-reduce:transition-none ${
                    index === pointed ? 'bg-accent' : 'bg-accent/40 group-hover:bg-accent'
                  } ${day.whole ? '' : 'opacity-60'}`}
                  style={{ height: `${height}%` }}
                />
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}

function DateTicks({ days, name }: { days: ChartDay[]; name: (day: ChartDay) => string }) {
  const ticks = new Set(tickIndexes(days.length));
  const phoneTicks = new Set(tickIndexes(days.length, 4));
  return (
    <div
      aria-hidden="true"
      className="relative mt-1.5 h-4 text-[12px] tabular-nums text-muted [container-type:inline-size]"
    >
      {days.map((day, index) =>
        ticks.has(index) ? (
          <span
            key={day.date}
            className={`absolute left-0 top-0 whitespace-nowrap ${phoneTicks.has(index) ? '' : 'max-sm:hidden'}`}
            style={{ transform: tickOffset(index, days.length) }}
          >
            {name(day)}
          </span>
        ) : null,
      )}
    </div>
  );
}

/** Scrolls the switcher to a button it cuts; a browser leaves a partly shown one as it is. */
function reveal(button: HTMLButtonElement) {
  button.scrollIntoView?.({ block: 'nearest', inline: 'nearest' });
}

/**
 * Where a bucket's label sits: centred under its bar, and moved off centre only
 * as far as it takes to stay inside the chart. In `translateX` a percentage is
 * the label's own width; `cqw` is the chart's.
 */
function tickOffset(index: number, total: number): string {
  const bar = ((index + 0.5) / total) * 100;
  return `translateX(clamp(0px, ${bar}cqw - 50%, 100cqw - 100%))`;
}
