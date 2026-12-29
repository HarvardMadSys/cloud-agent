'use client';

import { Callout } from '@/components/ui/Callout';

import { useAdminView } from '../adminKept';
import { measurementWriter } from '../reads/measurements';
import { number } from '../shared';
import { useAdminRead } from '../useAdminRead';

/** Nothing is shown for a healthy writer. The counters are this replica's, not the fleet's. */
export function WriterLoss({ onDenied, refreshKey }: { onDenied: () => void; refreshKey: number }) {
  const { data } = useAdminRead(useAdminView(measurementWriter), refreshKey, onDenied);
  if (!data) return null;
  const counts = data.counts;
  const parts: [string, number][] = [
    ['rejected', counts.rejected],
    ['conflicting', counts.conflict],
    ['dropped with the queue full', counts.dropped_full],
    ['timed out', counts.dropped_timeout],
    ['dropped at shutdown', counts.dropped_shutdown],
    ['failed to write', counts.failed],
  ];
  const lost = parts.reduce((total, [, count]) => total + count, 0);
  if (lost === 0) return null;
  const breakdown = parts
    .filter(([, count]) => count > 0)
    .map(([label, count]) => `${number(count)} ${label}`)
    .join(', ');
  return (
    <Callout
      as="p"
      role="status"
      title="Counted by the server process that answered this page, not across every replica."
    >
      {number(lost)} sample{lost === 1 ? ' was' : 's were'} lost on this server before they could be
      stored: {breakdown}.
    </Callout>
  );
}
