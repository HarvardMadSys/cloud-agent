'use client';

import { useCallback } from 'react';

import {
  getMeasurementWriterStatus,
  type MeasurementWriterStatus,
} from '@/lib/api/adminMeasurements';

import { number } from '../shared';
import { useAdminRead } from './useAdminRead';

/**
 * Samples this server process lost before storing them, when it lost any.
 *
 * Nothing is shown otherwise: a healthy writer is not something the reader
 * needs to read about. The counters are this replica's, not the fleet's.
 */
export function WriterLoss({ onDenied, refreshKey }: { onDenied: () => void; refreshKey: number }) {
  const read = useCallback(
    (signal: AbortSignal, _nonce: number) => getMeasurementWriterStatus(signal),
    [],
  );
  const { data } = useAdminRead<MeasurementWriterStatus>(read, refreshKey, onDenied);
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
    <p
      className="mt-3 text-xs text-amber-700 dark:text-amber-400"
      title={`${breakdown}. Counted by the server process that answered this page, not across every replica.`}
    >
      {number(lost)} sample{lost === 1 ? ' was' : 's were'} lost on this server before they could be
      stored.
    </p>
  );
}
