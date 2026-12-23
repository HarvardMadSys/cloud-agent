'use client';

// The selected request's stored items in the order it carried them, as one strip (its DNA). The
// server lists them by size.

import { useLocale } from '@/components/providers';
import type { CompositionEntryApi } from '@/lib/api/agents';
import { formatTokens } from '@/lib/metricFormat';
import { entryLabel } from '../RequestComposition';
import { filterEntries } from '../requestPresent';
import { itemKey } from './items';
import { partOf, swatchOf } from './palette';

export function ItemsStrip({ entries }: { entries: CompositionEntryApi[] }) {
  const { t } = useLocale();
  const total = entries.reduce((sum, entry) => sum + entry.tokens, 0);
  if (total <= 0) return null;
  const carried = filterEntries(entries, null, '', 'transcript');
  let start = 0;
  return (
    <div className="mb-4 mt-1">
      <p className="mb-1.5 text-[12px] leading-5 text-secondary">{t('dashboard.browser.dna')}</p>
      <svg
        role="img"
        aria-label={t('dashboard.browser.dna')}
        viewBox="0 0 100 10"
        preserveAspectRatio="none"
        className="block h-2.5 w-full rounded"
      >
        {carried.map((entry) => {
          const x = start;
          const width = (entry.tokens / total) * 100;
          start += width;
          return (
            <rect
              key={itemKey(entry)}
              data-part={partOf(entry.category)}
              x={x}
              y={0}
              width={width}
              height={10}
              className={`stroke-surface ${swatchOf(entry.category).fill}`}
              strokeWidth={width > 0.8 ? 1 : 0}
              vectorEffect="non-scaling-stroke"
            >
              <title>{`${entryLabel(entry, t)} · ${formatTokens(entry.tokens)}`}</title>
            </rect>
          );
        })}
      </svg>
    </div>
  );
}
