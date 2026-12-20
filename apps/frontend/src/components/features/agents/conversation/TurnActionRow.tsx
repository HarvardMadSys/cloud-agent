'use client';

import type { ReactNode } from 'react';

import { useT } from '@/components/providers';

/**
 * The row every turn ends with, whatever its state and whether it is stored or
 * the newest: what the turn is doing while it runs, then its actions in one
 * order, on the left, and View execution at the right. The newest turn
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
    <div data-block-key={`${jobId}:footer`} className={`mt-3 flex items-start gap-3 ${className}`}>
      <div className="min-w-0 flex-1">
        {status}
        {actions ? (
          <div className="flex flex-wrap items-center gap-x-3 gap-y-2">{actions}</div>
        ) : null}
      </div>
      {onOpenRun ? (
        <button
          type="button"
          onClick={onOpenRun}
          className="inline-flex min-h-8 shrink-0 items-center rounded-md px-1.5 text-[11px] font-medium text-gray-500 transition-colors hover:bg-gray-100 hover:text-gray-900 dark:text-gray-400 dark:hover:bg-white/10 dark:hover:text-gray-100 [@media(pointer:coarse)]:min-h-11"
        >
          {t('transcript.viewExecution')}
        </button>
      ) : null}
    </div>
  );
}
