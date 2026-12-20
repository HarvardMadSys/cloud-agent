'use client';

// One sample of the Admin measurements page: where its time went.

import Link from 'next/link';
import { useCallback } from 'react';

import { getMeasurement, type MeasurementDetail } from '@/lib/api/adminMeasurements';

import { ErrorNotice } from '../shared';
import { coverageLine, measuredBetween, partialReasons } from './present';
import { RowsSkeleton } from './RowsSkeleton';
import type { MeasurementSelection } from './selection';
import { Timeline } from './Timeline';
import { useAdminRead } from './useAdminRead';

export function SampleBreakdown({
  measurementId,
  runId,
  update,
  onDenied,
  refreshKey,
}: {
  measurementId: string;
  runId: string | null;
  update: (patch: Partial<MeasurementSelection>) => void;
  onDenied: () => void;
  refreshKey: number;
}) {
  const read = useCallback(
    (signal: AbortSignal, _nonce: number) => getMeasurement(measurementId, signal),
    [measurementId],
  );
  const { data, error, loading, stale } = useAdminRead<MeasurementDetail>(
    read,
    refreshKey,
    onDenied,
  );
  return (
    <div>
      {error && (
        <ErrorNotice>
          {error}
          {stale && ' Couldn’t refresh; showing the previous read.'}
        </ErrorNotice>
      )}
      {loading && !data ? (
        <RowsSkeleton rows={3} />
      ) : (
        data && <BreakdownBody detail={data} runId={runId} update={update} />
      )}
    </div>
  );
}

const LINK = 'text-crimson hover:underline dark:text-crimson-light';

function BreakdownBody({
  detail,
  runId,
  update,
}: {
  detail: MeasurementDetail;
  runId: string | null;
  update: (patch: Partial<MeasurementSelection>) => void;
}) {
  const record = detail.record;
  const reasons = partialReasons(record);
  const between = measuredBetween(record);
  const runtime = detail.runtime_id
    ? `${detail.runtime_id}${detail.runtime_version ? ` ${detail.runtime_version}` : ''}`
    : null;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-gray-500 dark:text-gray-400">
        {detail.thread_id && (
          <Link
            className={LINK}
            href={`/admin/sessions/${encodeURIComponent(detail.thread_id)}`}
            title={detail.thread_id}
          >
            Session
          </Link>
        )}
        {detail.job_id && (
          <Link
            className={LINK}
            href={`/admin/runs/${encodeURIComponent(detail.job_id)}`}
            title={detail.job_id}
          >
            Turn
          </Link>
        )}
        {detail.host_id && <span>{detail.host_id}</span>}
        {runtime && <span>{runtime}</span>}
        {detail.execution_profile && <span>{detail.execution_profile}</span>}
        {detail.operation === 'terminal.open' && (
          <button
            type="button"
            className={LINK}
            onClick={() =>
              update({
                ...(runId ? { run: runId } : {}),
                interaction_id: detail.interaction_id,
                measurement: null,
              })
            }
          >
            Every request of this terminal opening
          </button>
        )}
      </div>

      {reasons.length > 0 && (
        <div
          role="alert"
          className="rounded-lg bg-amber-50 px-3 py-2 text-xs text-amber-900 dark:bg-amber-500/10 dark:text-amber-200"
        >
          <ul className="list-disc space-y-0.5 pl-4">
            {reasons.map((reason) => (
              <li key={reason}>{reason}</li>
            ))}
          </ul>
        </div>
      )}

      <div>
        <p className="text-xs text-gray-500 dark:text-gray-400">
          <span className="font-medium text-gray-700 dark:text-gray-300">Where the time went</span>
          {between && (
            <>
              {' · '}
              <span className="cursor-help" title={coverageLine(record.coverage_scope)}>
                {between}
              </span>
            </>
          )}
        </p>
        <Timeline record={record} />
      </div>

      <details className="text-xs">
        <summary className="cursor-pointer select-none text-gray-500 hover:text-gray-900 dark:text-gray-400 dark:hover:text-gray-100">
          Raw record
        </summary>
        <pre className="mt-2 max-h-96 overflow-auto rounded-lg bg-white p-3 font-mono text-[12px] leading-relaxed text-gray-700 ring-1 ring-inset ring-gray-200 dark:bg-gray-950 dark:text-gray-300 dark:ring-white/10">
          {JSON.stringify(detail, null, 2)}
        </pre>
      </details>
    </div>
  );
}
