'use client';

// What one column of the trend stands for: beside the pointer as a card, and in words for a screen
// reader. The reported input is exact and comes first; the parts under it are an estimate and say
// so.

import { useLocale } from '@/components/providers';
import { formatDuration, formatTokens } from '@/lib/metricFormat';
import type { Translator } from '@/lib/i18n/translate';
import { signedTokens } from '../contextPresent';
import { labelOf, swatchOf } from './palette';
import type { Granularity, TrendColumn } from './trendModel';
import type { Overlay } from './TrendControls';

interface TipProps {
  column: TrendColumn;
  keys: string[];
  delta: boolean;
  granularity: Granularity;
  overlay: Overlay;
}

function tipTitle(column: TrendColumn, granularity: Granularity, t: Translator): string {
  return granularity === 'turn'
    ? t('dashboard.trend.tipTurn', { turn: column.turnNo, requests: column.requests })
    : t('dashboard.trend.tipStep', { index: column.index + 1, turn: column.turnNo });
}

function partsOf(column: TrendColumn, keys: string[]): { key: string; value: number }[] {
  return keys
    .map((key, k) => ({ key, value: column.cats?.[k] ?? 0 }))
    .filter((part) => part.value !== 0);
}

function stepWords(column: TrendColumn, t: Translator): string {
  return column.stepMs === null
    ? t('dashboard.trend.noDuration')
    : t('dashboard.trend.stepTime', { ms: formatDuration(column.stepMs) ?? '—' });
}

/** The shown column in words. The chart itself is a picture to a screen reader. */
export function TrendWords({ column, keys, delta, granularity, overlay }: TipProps) {
  const { t } = useLocale();
  const sign = (v: number) => (delta ? signedTokens(v, formatTokens) : formatTokens(v));
  return (
    <div className="sr-only">
      <p>
        {tipTitle(column, granularity, t)}
        {' · '}
        {column.observed === null
          ? t('context.sizeNotReported')
          : `${t('dashboard.trend.observed')} ${sign(column.observed)}`}
      </p>
      {column.cats ? (
        <p>
          <span>{t('dashboard.window.parts')}</span>{' '}
          {partsOf(column, keys)
            .map((part) => `${t(labelOf(part.key))} ${sign(part.value)}`)
            .join(' · ')}
        </p>
      ) : (
        <p>{t('dashboard.trend.noCategories')}</p>
      )}
      {overlay === 'duration' ? <p>{stepWords(column, t)}</p> : null}
    </div>
  );
}

/** The card's width and its distance from the pointer's column, in pixels. */
const TIP_W = 216;
const TIP_GAP = 14;

/** The hovered column's numbers, on the side of it that has room. */
export function TrendTip({
  column,
  keys,
  delta,
  granularity,
  overlay,
  at,
  width,
}: TipProps & {
  /** The column's place in the plot, and the plot's width. */
  at: number;
  width: number;
}) {
  const { t } = useLocale();
  const sign = (v: number) => (delta ? signedTokens(v, formatTokens) : formatTokens(v));
  const wanted = at > width / 2 ? at - TIP_GAP - TIP_W : at + TIP_GAP;
  const left = Math.max(0, Math.min(width - TIP_W, wanted));
  // From the top of the stack down, as the areas are drawn.
  const parts = partsOf(column, keys).reverse();
  return (
    <div
      aria-hidden="true"
      data-trend-tip=""
      className="pointer-events-none absolute left-0 top-0 z-10 rounded-xl border border-border bg-surface-raised p-3 text-[12px] leading-5 shadow-lg transition-transform duration-snappy ease-spring-snappy"
      style={{ width: TIP_W, transform: `translateX(${left}px)` }}
    >
      <p className="tabular-nums text-secondary">{tipTitle(column, granularity, t)}</p>
      <p className="text-[17px] font-semibold leading-6 tracking-[-0.02em] tabular-nums text-foreground">
        {column.observed === null ? t('context.sizeNotReported') : sign(column.observed)}
      </p>
      {column.cats ? (
        <>
          <p className="mt-1.5 border-t border-border pt-1.5 text-muted">
            {t('dashboard.window.parts')}
          </p>
          <ul>
            {parts.map((part) => (
              <li key={part.key} className="flex items-center gap-2">
                <span className={`h-2 w-2 shrink-0 rounded-sm ${swatchOf(part.key).bg}`} />
                <span className="min-w-0 flex-1 truncate text-foreground">
                  {t(labelOf(part.key))}
                </span>
                <span className="tabular-nums text-foreground">{sign(part.value)}</span>
              </li>
            ))}
          </ul>
        </>
      ) : (
        <p className="text-secondary">{t('dashboard.trend.noCategories')}</p>
      )}
      {overlay === 'duration' ? (
        <p className="mt-1.5 border-t border-border pt-1.5 text-secondary">
          {stepWords(column, t)}
        </p>
      ) : null}
    </div>
  );
}
