'use client';

// The few items that take the most room, whatever their category. Each opens to its first
// words, its whole text and its step.

import { useState } from 'react';
import { useLocale } from '@/components/providers';
import type { CompositionEntryApi } from '@/lib/api/agents';
import { formatTokens } from '@/lib/metricFormat';
import type { OpenPoint, OpenTurn } from '../ContextSections';
import { EntryText, entryLabel } from '../RequestComposition';
import { shareText } from './DashCard';
import { itemKey, largestItems } from './items';
import { labelOf, partOf, swatchOf } from './palette';
import { PartRow } from './PartRow';

export function LargestItems({
  entries,
  total,
  jobId,
  onOpenPoint,
  onOpenTurn,
}: {
  entries: CompositionEntryApi[];
  /** The request's ledger estimate, which the shares are of. */
  total: number;
  jobId: string;
  onOpenPoint: OpenPoint;
  onOpenTurn: OpenTurn;
}) {
  const { t } = useLocale();
  const [open, setOpen] = useState<string | null>(null);
  const items = largestItems(entries);
  if (items.length === 0) return null;
  return (
    <div className="mt-5">
      <h4 className="text-[13px] font-semibold text-foreground">
        {t('dashboard.browser.largest')}
      </h4>
      <ul className="mt-1">
        {items.map((entry) => {
          const key = itemKey(entry);
          const label = entryLabel(entry, t);
          const category = t(labelOf(entry.category));
          return (
            <PartRow
              key={key}
              glideKey={key}
              part={partOf(entry.category)}
              bg={swatchOf(entry.category).bg}
              name={label}
              title={label === category ? label : `${category} · ${label}`}
              change={
                <span className="whitespace-nowrap">
                  {t('contextRequest.entry.turn', { turn: entry.turn_no })}
                </span>
              }
              tokens={formatTokens(entry.tokens)}
              share={shareText(entry.tokens, total)}
              length={entry.tokens / items[0].tokens}
              open={open === key}
              onToggle={() => setOpen(open === key ? null : key)}
            >
              {entry.truncated ? (
                <p className="text-secondary">{t('contextRequest.entry.storedClipped')}</p>
              ) : null}
              <EntryText
                entry={entry}
                jobId={jobId}
                onOpenPoint={onOpenPoint}
                onOpenTurn={onOpenTurn}
              />
            </PartRow>
          );
        })}
      </ul>
    </div>
  );
}
