'use client';

import { useT } from '@/components/providers';

/** Where a completed turn's reply would be, when it ended without one (`endedWithoutReply`). */
export function NoReplyNotice() {
  const t = useT();
  return <p className="my-2 text-xs text-secondary">{t('transcript.noReply')}</p>;
}
