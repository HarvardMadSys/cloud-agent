'use client';

import type { ReactNode, Ref } from 'react';

import { useT } from '@/components/providers';
import type { TranslationKey } from '@/lib/i18n/translate';
import { LoadedReportRoom } from '../goal/loadedReport';
import { ReplyActionsRoom } from './replyActions';

export interface TurnParts {
  /** Its number in the conversation. */
  displayNo: number;
  /** What the rail and the reading position find it by. A message being sent has none. */
  turnKey?: string;
  className?: string;
  sectionRef?: Ref<HTMLElement>;
  /** It is a message being sent, whose turn is not on the page yet. */
  outgoing?: boolean;
  /** The message it opens with. */
  opening: ReactNode;
  activityLabel?: TranslationKey;
  activityRef?: Ref<HTMLDivElement>;
  /** The rows of what the agent did. */
  rows?: ReactNode;
  /** What stands under them: a status, a notice or the stored replies. */
  underRows?: ReactNode;
  /** The files and images it left. */
  results?: ReactNode;
  /** Its last row. */
  end: ReactNode;
}

/**
 * One turn of the transcript. A message being sent, the newest turn and a stored one draw the same
 * elements in the same places, so a turn that becomes the next of these stays on the page: its
 * reply is not drawn again, its images are not read again, and what the reader opened stays open.
 */
export function TurnSection({
  displayNo,
  turnKey,
  className,
  sectionRef,
  outgoing,
  opening,
  activityLabel,
  activityRef,
  rows,
  underRows,
  results,
  end,
}: TurnParts) {
  const t = useT();
  return (
    <section
      ref={sectionRef}
      aria-label={t('turnNavigation.turn', { turn: displayNo })}
      data-turn-key={turnKey}
      data-outgoing-message={outgoing ? '' : undefined}
      className={className}
    >
      <LoadedReportRoom turnKey={turnKey}>
        <ReplyActionsRoom>
          {opening}
          <div
            ref={activityRef}
            aria-label={activityLabel && t(activityLabel, { turn: displayNo })}
            className="mt-2"
          >
            {rows}
            {underRows}
          </div>
          {results}
          {end}
        </ReplyActionsRoom>
      </LoadedReportRoom>
    </section>
  );
}
