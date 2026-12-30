'use client';

import { clockTime } from '@/components/features/admin/dates';

import { Time } from '../shared';

/** Said while a page shows an older read of the pool, with when that read was. */
export function StaleReadNote({ observedAt }: { observedAt: string | null | undefined }) {
  return (
    <p aria-live="polite" className="mt-3 text-xs text-status-warning">
      Refresh failed — showing the last successful read
      {observedAt && (
        <>
          {' from '}
          <Time value={observedAt}>{clockTime(observedAt)}</Time>
        </>
      )}
      .
    </p>
  );
}
