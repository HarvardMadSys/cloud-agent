'use client';

import { useT } from '@/components/providers';
import { Button } from '@/components/ui/Button';
import { StatusLine } from '@/components/ui/ErrorText';
import { usePageIsEarlier } from '@/lib/earlierRelease';
import type { Waiting } from '@/lib/onDemand';

/**
 * What stands in a dialog for a part whose code is downloading, or could not be. `textId` names the
 * words, for a dialog that says them as focus enters: a status drawn with its text is often unread.
 */
export function PartWaiting({ failed, retry, textId }: Waiting & { textId?: string }) {
  const t = useT();
  const earlier = usePageIsEarlier() && failed;
  return (
    <div className="mt-4 text-sm">
      <StatusLine id={textId} error={failed} quietClassName="text-gray-500 dark:text-gray-400">
        {t(earlier ? 'deployment.earlier' : failed ? 'common.partFailed' : 'common.loading')}
      </StatusLine>
      {retry ? (
        <Button onClick={earlier ? () => window.location.reload() : retry} className="mt-3">
          {t(earlier ? 'deployment.reload' : 'common.retry')}
        </Button>
      ) : null}
    </div>
  );
}
