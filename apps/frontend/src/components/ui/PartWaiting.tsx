'use client';

import { useT } from '@/components/providers';
import { StatusLine } from '@/components/ui/ErrorText';
import { usePageIsEarlier } from '@/lib/earlierRelease';
import type { Waiting } from '@/lib/onDemand';

/** What stands in a dialog for a part whose code is downloading, or could not be. */
export function PartWaiting({ failed, retry }: Waiting) {
  const t = useT();
  const earlier = usePageIsEarlier() && failed;
  return (
    <div className="mt-4 text-sm">
      <StatusLine error={failed} quietClassName="text-gray-500 dark:text-gray-400">
        {t(earlier ? 'deployment.earlier' : failed ? 'common.partFailed' : 'common.loading')}
      </StatusLine>
      {retry ? (
        <button
          type="button"
          onClick={earlier ? () => window.location.reload() : retry}
          className="ui-button ui-button-secondary mt-3"
        >
          {t(earlier ? 'deployment.reload' : 'common.retry')}
        </button>
      ) : null}
    </div>
  );
}
