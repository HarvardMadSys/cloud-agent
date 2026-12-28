'use client';

import type { ReactNode } from 'react';

import { useT } from '@/components/providers';
import { RestoredLines, RestoreFilesAction } from '../restore/RunFiles';
import { ReplyActionsPlace, useHasReplyActionsRoom } from './replyActions';
import { TURN_ACTION } from './turnAction';

/**
 * The row every turn ends with, whether stored or newest: its actions, its reply's Copy and Fork
 * from here, Restore files, View execution, and Measurements in Detailed. Under it stands what was
 * done to the files since. Its row key is the turn's, so a reader holding on the footer stays there
 * while the rows above change.
 */
export function TurnActionRow({
  jobId,
  actions,
  onOpenRun,
  onOpenMeasurements,
  className = '',
}: {
  jobId: string;
  actions?: ReactNode;
  /** Opens the inspector's Run details on this turn. */
  onOpenRun?: () => void;
  /** Opens them on what was measured of the turn: for a reader of Detailed. */
  onOpenMeasurements?: () => void;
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
        <RestoreFilesAction jobId={jobId} />
        {onOpenRun ? (
          <button type="button" onClick={onOpenRun} className={TURN_ACTION}>
            {t('transcript.viewExecution')}
          </button>
        ) : null}
        {onOpenMeasurements ? (
          <button type="button" onClick={onOpenMeasurements} className={TURN_ACTION}>
            {t('stepDetails.tab.measurements')}
          </button>
        ) : null}
      </div>
      <RestoredLines jobId={jobId} />
    </div>
  );
}
