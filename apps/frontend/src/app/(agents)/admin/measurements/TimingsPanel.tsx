'use client';

// The Admin measurements page's timings over one run.

import { useCallback } from 'react';

import { Select } from '@/components/ui/Select';
import {
  summarizeProfilingRun,
  type MeasurementSummaryResponse,
  type ProfilingRun,
} from '@/lib/api/adminMeasurements';

import {
  DATA_ROW,
  DATA_TABLE,
  DATA_TD,
  DATA_TH,
  FILTER_ROW,
  FINE_PRINT,
  NUMERIC,
  TABLE_SCROLL,
} from '../console';
import { ErrorNotice, INPUT, number } from '../shared';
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
    <section aria-labelledby="timings-heading" className="flex flex-col gap-3">
      <div className={FILTER_ROW}>
        <h3 id="timings-heading" className="sr-only">
          Timings
        </h3>
        {runs.length > 1 || (runs.length === 1 && !run) ? (
          <label className="flex items-center gap-2 text-xs text-secondary">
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
          <span className="text-sm leading-5 text-secondary" title={runId}>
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
        <RowsSkeleton rows={2} />
      ) : (
        data && (
          <>
            {rows.length === 0 ? (
              <p className="text-sm text-secondary">No samples stored for this run yet.</p>
            ) : (
              <div className={TABLE_SCROLL}>
                <table className={`${DATA_TABLE} min-w-[680px]`}>
                  <thead>
                    <tr>
                      <th scope="col" className={`${DATA_TH} w-[34%]`}>
                        Operation
                      </th>
                      <th scope="col" className={`${DATA_TH} ${NUMERIC}`}>
                        Samples
                      </th>
                      <th scope="col" className={`${DATA_TH} ${NUMERIC}`}>
                        Min
                      </th>
                      <th
                        scope="col"
                        className={`${DATA_TH} ${NUMERIC}`}
                        title="Half the samples were faster"
                      >
                        Median
                      </th>
                      <th
                        scope="col"
                        className={`${DATA_TH} ${NUMERIC}`}
                        title="95% of the samples were faster"
                      >
                        p95
                      </th>
                      <th scope="col" className={`${DATA_TH} ${NUMERIC}`}>
                        Max
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((row) => (
                      <tr key={row.key} className={DATA_ROW}>
                        <th scope="row" className={`${DATA_TD} font-normal`} title={row.title}>
                          <span className="font-medium text-foreground">{row.label}</span>
                          {row.detail && (
                            <span className="ml-2 text-xs text-secondary">{row.detail}</span>
                          )}
                        </th>
                        <td className={`${DATA_TD} ${NUMERIC} whitespace-nowrap text-foreground`}>
                          {number(row.samples)}
                          {row.excluded && (
                            <span
                              className="ml-1.5 cursor-help text-xs text-status-warning"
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
              </div>
            )}
            {rows.some((row) => row.few) && (
              <p className={FINE_PRINT}>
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
      className={`${DATA_TD} ${NUMERIC} whitespace-nowrap text-foreground`}
      title={
        value.exact ??
        'No sample completed with collection closed, so there is nothing to compute this from.'
      }
    >
      {value.display}
    </td>
  );
}
