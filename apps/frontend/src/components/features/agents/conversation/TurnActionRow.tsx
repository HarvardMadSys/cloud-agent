'use client';

import type { ReactNode } from 'react';

import { useT } from '@/components/providers';
import { ReplyActionsPlace, useHasReplyActionsRoom } from './replyActions';

/** A turn action's look: no border or fill of its own, one ink and one height. */
export const TURN_ACTION = 'ui-button ui-button-ghost ui-button-quiet';

/**
 * The row every turn ends with, whether stored or newest: its actions, its reply's Copy and Fork
 * from here, View execution last. Its row key is the turn's, so a reader holding on the footer
 * stays there while the rows above change.
 */
export function TurnActionRow({
  jobId,
  actions,
  onOpenRun,
  className = '',
}: {
  jobId: string;
  actions?: ReactNode;
  /** Opens the inspector's Run details on this turn. */
  onOpenRun?: () => void;
  className?: string;
}) {
  const t = useT();
  const hasRoom = useHasReplyActionsRoom();
  if (!hasRoom && !actions && !onOpenRun) return null;
  return (
    <div
      data-block-key={`${jobId}:footer`}
      className={`mt-3 [&:not(:has(button,a))]:hidden ${className}`}
    >
      <div className="ui-quiet-row">
        {actions}
        <ReplyActionsPlace />
        {onOpenRun ? (
          <button type="button" onClick={onOpenRun} className={TURN_ACTION}>
            {t('transcript.viewExecution')}
          </button>
        ) : null}
      </div>
    </div>
  );
}
