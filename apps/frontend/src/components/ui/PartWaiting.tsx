'use client';

import { useT } from '@/components/providers';
import { StatusLine } from '@/components/ui/ErrorText';
import type { Waiting } from '@/lib/onDemand';

/** What stands in a dialog for a part whose code is downloading, or could not be. */
export function PartWaiting({ failed, retry }: Waiting) {
  const t = useT();
  return (
    <div className="mt-4 text-sm">
      <StatusLine error={failed} quietClassName="text-gray-500 dark:text-gray-400">
        {t(failed ? 'common.partFailed' : 'common.loading')}
      </StatusLine>
      {retry ? (
        <button type="button" onClick={retry} className="ui-button ui-button-secondary mt-3">
          {t('common.retry')}
        </button>
      ) : null}
    </div>
  );
}
