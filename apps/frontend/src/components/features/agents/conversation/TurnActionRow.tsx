'use client';

import type { ReactNode } from 'react';

import { useT } from '@/components/providers';

/**
 * The row every turn ends with, whatever its state and whether it is stored or
 * the newest: what the turn is doing while it runs, then its actions in one
 * order with View execution last, all on the left where the reply's lines
 * start. The newest turn
 * (`OutcomeCard`) and a stored one (`HistoryTurn`) both draw it, so a reader
 * finds each action in the same place under every turn.
 *
 * Its row key is the turn's, so a reader holding on the footer stays there
 * while the turn's rows above it change.
 */
export function TurnActionRow({
  jobId,
  status,
  actions,
  onOpenRun,
  className = '',
}: {
  jobId: string;
  /** What the turn is doing while it runs, above its actions. */
  status?: ReactNode;
  /** The turn's actions, in the order `RunActions` draws them. */
  actions?: ReactNode;
  /** Opens the inspector's Run details on this turn. */
  onOpenRun?: () => void;
  className?: string;
}) {
  const t = useT();
  if (!status && !actions && !onOpenRun) return null;
  return (
    <div data-block-key={`${jobId}:footer`} className={`mt-3 ${className}`}>
      {status}
      {actions || onOpenRun ? (
        <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
          {actions}
          {onOpenRun ? (
            <button
              type="button"
              onClick={onOpenRun}
              // Alone, its label starts on the column's edge; after other actions
              // it keeps the row's own gap.
              className={`ui-focus-ring ${actions ? '' : '-mx-1.5'} inline-flex min-h-8 shrink-0 items-center rounded-md px-1.5 text-[12px] font-medium text-secondary transition-colors hover:bg-surface-hover hover:text-foreground [@media(pointer:coarse)]:min-h-11`}
            >
              {t('transcript.viewExecution')}
            </button>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
