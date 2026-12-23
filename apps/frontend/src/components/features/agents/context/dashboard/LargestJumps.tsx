'use client';

// The requests that added the most to the context, over the whole conversation. Each one selects
// its request, which the trend, the bar and the browser then show.

import { useLocale } from '@/components/providers';
import type { ContextPointApi } from '@/lib/api/agents';
import { formatTokens } from '@/lib/metricFormat';
import { signedTokens } from '../contextPresent';
import { largestJumps } from './insights';
import { labelOf, partOf, swatchOf } from './palette';

export function LargestJumps({
  points,
  keys,
  selected,
  onSelect,
}: {
  points: ContextPointApi[];
  keys: string[];
  selected: number | null;
  onSelect: (index: number) => void;
}) {
  const { t, locale } = useLocale();
  const jumps = largestJumps(points, keys);
  // One rise is the whole trend, and the chart already shows it.
  if (jumps.length < 2) return null;
  const most = jumps[0].tokens;
  return (
    <div className="mt-5">
      <h4 className="text-[13px] font-semibold text-foreground">{t('dashboard.trend.jumps')}</h4>
      <ul className="mt-1">
        {jumps.map(({ point, tokens, category }) => {
          const swatch = swatchOf(category ?? 'other');
          return (
            <li
              key={point.index}
              data-part-row={category ? partOf(category) : undefined}
              className="-mx-2 rounded-md"
            >
              <button
                type="button"
                aria-pressed={selected === point.index}
                onClick={() => onSelect(point.index)}
                className="ui-focus-ring relative flex min-h-[2.3125rem] w-full items-center gap-2.5 rounded-md px-2 text-left text-[13px] hover:bg-surface-hover [@media(pointer:coarse)]:min-h-11"
              >
                <span
                  aria-hidden="true"
                  className={`h-2 w-2 shrink-0 rounded-sm ${category ? swatch.bg : 'border border-dashed border-muted'}`}
                />
                <span
                  className={`shrink-0 tabular-nums ${selected === point.index ? 'font-medium text-accent' : 'text-foreground'}`}
                >
                  {t('dashboard.browser.request', {
                    index: (point.index + 1).toLocaleString(locale),
                    turn: point.turn_no,
                  })}
                </span>
                <span className="min-w-0 flex-1 truncate text-secondary">
                  {category
                    ? t('dashboard.trend.jumpMostly', { category: t(labelOf(category)) })
                    : ''}
                </span>
                <span className="shrink-0 font-medium tabular-nums text-foreground">
                  {signedTokens(tokens, formatTokens)}
                </span>
                <span
                  aria-hidden="true"
                  className="absolute inset-x-2 bottom-0 h-px overflow-hidden bg-border"
                >
                  <span
                    className={`block h-full origin-left ${swatch.bg}`}
                    style={{ transform: `scaleX(${tokens / most})` }}
                  />
                </span>
              </button>
            </li>
          );
        })}
      </ul>
    </div>
  );
}
