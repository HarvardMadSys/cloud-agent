'use client';

// The Admin measurements page's timings over one run.

import { useCallback } from 'react';

import { Select } from '@/components/ui/Select';
import {
  summarizeProfilingRun,
  type MeasurementSummaryResponse,
  type ProfilingRun,
} from '@/lib/api/adminMeasurements';

import { CARD, ErrorNotice, INPUT, number } from '../shared';
import { RowsSkeleton } from './RowsSkeleton';
import { MIN_PERCENTILE_SAMPLES, timingRows, type FormattedDuration } from './present';
import { runLabel } from './runLabel';
import { useAdminRead } from './useAdminRead';

export function TimingsPanel({
  runId,
  runs,
  onPick,
  onDenied,
  refreshKey,
}: {
  runId: string;
  runs: ProfilingRun[];
  onPick: (runId: string) => void;
  onDenied: () => void;
  refreshKey: number;
}) {
  const read = useCallback(
    (signal: AbortSignal, _nonce: number) => summarizeProfilingRun(runId, [], signal),
    [runId],
  );
  const { data, error, loading, stale } = useAdminRead<MeasurementSummaryResponse>(
    read,
    refreshKey,
    onDenied,
  );
  const rows = data ? timingRows(data) : [];
  const run = runs.find((entry) => entry.run_id === runId) ?? null;

  return (
    <section aria-labelledby="timings-heading" className="mt-8">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h3
          id="timings-heading"
          className="text-base font-semibold text-gray-900 dark:text-gray-50"
        >
          Timings
        </h3>
        {runs.length > 1 || (runs.length === 1 && !run) ? (
          <label className="flex items-center gap-2 text-xs text-gray-500 dark:text-gray-400">
            Run
            <Select
              className={`${INPUT} w-64 py-1.5`}
              value={runId}
              onValueChange={onPick}
              options={[
                ...(run ? [] : [{ value: runId, label: runId }]),
                ...runs.map((entry) => ({ value: entry.run_id, label: runLabel(entry) })),
              ]}
            />
          </label>
        ) : (
          <span className="text-xs text-gray-500 dark:text-gray-400" title={runId}>
            Run {run ? runLabel(run) : runId}
          </span>
        )}
      </div>

      {error && (
        <ErrorNotice>
          {error}
          {stale && ' Couldn’t refresh; showing the previous read.'}
        </ErrorNotice>
      )}

      {loading && !data ? (
        <div className={`${CARD} mt-3`}>
          <RowsSkeleton rows={2} />
        </div>
      ) : (
        data && (
          <>
            <div className={`${CARD} mt-3 overflow-x-auto`}>
              {rows.length === 0 ? (
                <p className="px-5 py-5 text-sm text-gray-500 dark:text-gray-400">
                  No samples stored for this run yet.
                </p>
              ) : (
                <table className="w-full min-w-[720px] text-left text-sm">
                  <thead className="border-b border-gray-100 bg-gray-50/70 text-xs uppercase text-gray-500 dark:border-white/5 dark:bg-white/[0.02] dark:text-gray-400">
                    <tr>
                      <th className="px-5 py-3 font-medium">Operation</th>
                      <th className="px-5 py-3 text-right font-medium">Samples</th>
                      <th className="px-5 py-3 text-right font-medium">Min</th>
                      <th
                        className="px-5 py-3 text-right font-medium"
                        title="Half the samples were faster"
                      >
                        Median
                      </th>
                      <th
                        className="px-5 py-3 text-right font-medium"
                        title="95% of the samples were faster"
                      >
                        p95
                      </th>
                      <th className="px-5 py-3 text-right font-medium">Max</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-gray-100 dark:divide-white/5">
                    {rows.map((row) => (
                      <tr key={row.key}>
                        <th scope="row" className="px-5 py-3 font-normal" title={row.title}>
                          <span className="font-medium text-gray-900 dark:text-gray-100">
                            {row.label}
                          </span>
                          {row.detail && (
                            <span className="ml-2 text-xs text-gray-500 dark:text-gray-400">
                              {row.detail}
                            </span>
                          )}
                        </th>
                        <td className="whitespace-nowrap px-5 py-3 text-right tabular-nums text-gray-700 dark:text-gray-300">
                          {number(row.samples)}
                          {row.excluded && (
                            <span
                              className="ml-1.5 cursor-help text-xs text-amber-700 dark:text-amber-400"
                              title={row.excluded.title}
                            >
                              ({row.excluded.label})
                            </span>
                          )}
                        </td>
                        <TimingCell value={row.min} />
                        <TimingCell value={row.p50} />
                        <TimingCell value={row.p95} />
                        <TimingCell value={row.max} />
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>
            {rows.some((row) => row.few) && (
              <p className="mt-2 text-xs text-gray-500 dark:text-gray-400">
                A row with fewer than {number(MIN_PERCENTILE_SAMPLES)} counted samples gives only a
                rough figure.
              </p>
            )}
          </>
        )
      )}
    </section>
  );
}

function TimingCell({ value }: { value: FormattedDuration }) {
  return (
    <td
      className="whitespace-nowrap px-5 py-3 text-right tabular-nums text-gray-900 dark:text-gray-100"
      title={
        value.exact ??
        'No sample completed with collection closed, so there is nothing to compute this from.'
      }
    >
      {value.display}
    </td>
  );
}
