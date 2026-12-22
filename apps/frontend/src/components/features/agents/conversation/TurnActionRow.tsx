'use client';

import type { ReactNode } from 'react';

import { useT } from '@/components/providers';

/**
 * The row every turn ends with, whether stored or newest: what it is doing while it runs, then its
 * actions with View execution last. Its row key is the turn's, so a reader holding on the footer
 * stays there while the rows above change.
 */
export function TurnActionRow({
  jobId,
  status,
  actions,
  onOpenRun,
  className = '',
}: {
  jobId: string;
  status?: ReactNode;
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
              // Its margin takes back its padding, so its label starts on the
              // column's edge, alone or wrapped onto a line of its own.
              className="ui-focus-ring -mx-1.5 inline-flex min-h-8 shrink-0 items-center rounded-md px-1.5 text-[12px] font-medium text-secondary transition-colors hover:bg-surface-hover hover:text-foreground [@media(pointer:coarse)]:min-h-11"
            >
              {t('transcript.viewExecution')}
            </button>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
