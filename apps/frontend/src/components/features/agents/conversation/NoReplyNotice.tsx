'use client';

import { useT } from '@/components/providers';

/**
 * Where a completed turn's reply would be, when it ended without one
 * (`endedWithoutReply`): said plainly, so the reader knows the answer is not
 * still to come. `followUp` adds the way on, for a turn the reader can still
 * answer.
 */
export function NoReplyNotice({ followUp }: { followUp: boolean }) {
  const t = useT();
  return (
    <p className="my-2 text-xs text-gray-500 dark:text-gray-400">
      {t('transcript.noReply')}
      {followUp ? ` ${t('transcript.noReplyFollowUp')}` : null}
    </p>
  );
}
