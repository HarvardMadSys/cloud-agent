'use client';

// The key under the trend: its categories, then its lines, then what the shown requests lack.

import type { ReactNode } from 'react';
import { useLocale } from '@/components/providers';
import { TERM_CLASS } from '@/components/ui/Term';
import { formatTokens } from '@/lib/metricFormat';
import { HATCH } from '@/design/colors/context';
import { DURATION } from '@/design/colors/context';
import { labelOf, partOf, swatchOf } from './palette';
import type { Overlay } from './TrendControls';
import { gapRuns, windowRuns, type TrendColumn } from './trendModel';
import { FOLDED_KEY, type useDnaBands } from './useDnaBands';

function Entry({
  mark,
  part,
  title,
  children,
}: {
  mark: string;
  part?: string;
  title?: string;
  children: ReactNode;
}) {
  return (
    <span
      data-part-row={part}
      title={title}
      className="-mx-1 inline-flex items-center gap-1.5 rounded px-1"
    >
      <span aria-hidden="true" className={`shrink-0 ${mark}`} />
      {children}
    </span>
  );
}

export function TrendLegend({
  keys,
  columns,
  visible,
  top,
  delta,
  dna,
  overlay,
}: {
  keys: string[];
  /** Every column: a category none of them has is not named. */
  columns: TrendColumn[];
  visible: TrendColumn[];
  /** The scale's top in Total: a larger window is above the plot. */
  top: number;
  delta: boolean;
  /** The items drawn, while DNA is on. */
  dna: ReturnType<typeof useDnaBands> | null;
  overlay: Overlay;
}) {
  const { t } = useLocale();
  const drawn = keys.filter((_, k) => columns.some((column) => Boolean(column.cats?.[k])));
  const missing = visible.filter((column) => !column.cats).length;
  // In Delta a gap is also the change to or from such a request.
  const unsized = delta ? 0 : visible.filter((column) => column.observed === null).length;
  const folded = dna !== null && [...dna.bands.values()].some((v) => v[0]?.[0] === FOLDED_KEY);
  // The window and the gap are drawn in Total only, the gap only over areas.
  const windows = delta ? [] : [...new Set(windowRuns(visible).map((run) => run.window))];
  const gap = !delta && dna === null && gapRuns(visible, Number, Number).length > 0;
  return (
    <div className="mt-2 flex flex-wrap items-center gap-x-3.5 gap-y-1 text-[12px] leading-5 text-secondary">
      {drawn.map((key) => (
        <Entry key={key} part={partOf(key)} mark={`h-2 w-2 rounded-sm ${swatchOf(key).bg}`}>
          {t(labelOf(key))}
        </Entry>
      ))}
      {folded ? (
        <Entry part={FOLDED_KEY} mark={`h-2 w-2 rounded-sm ${swatchOf(FOLDED_KEY).bg}`}>
          {t('dashboard.cat.folded')}
        </Entry>
      ) : null}
      <Entry mark="h-0.5 w-3 rounded-full bg-foreground">
        {t('dashboard.trend.observedLegend')}
      </Entry>
      {gap ? (
        <Entry mark={`h-2 w-3 rounded-sm ${HATCH}`} title={t('dashboard.trend.gapTip')}>
          <span className={TERM_CLASS}>{t('dashboard.window.uncoveredShort')}</span>
        </Entry>
      ) : null}
      {windows.map((window) => (
        <Entry key={window} mark="w-3 border-t border-dashed border-muted">
          {t(window > top ? 'dashboard.trend.windowAbove' : 'dashboard.trend.windowLegend')}
          <span className="tabular-nums text-foreground">{formatTokens(window)}</span>
        </Entry>
      ))}
      {overlay === 'duration' ? (
        <Entry mark={`h-2 w-2 rounded-sm ${DURATION.bg}`}>
          {t('dashboard.trend.durationLegend')}
        </Entry>
      ) : null}
      {missing > 0 ? <span>{t('dashboard.trend.missing', { count: missing })}</span> : null}
      {unsized > 0 ? <span>{t('dashboard.trend.unsized', { count: unsized })}</span> : null}
      {dna?.loading ? <span>{t('dashboard.trend.dnaLoading')}</span> : null}
    </div>
  );
}
