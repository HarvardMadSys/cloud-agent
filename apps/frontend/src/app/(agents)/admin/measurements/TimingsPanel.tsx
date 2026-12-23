'use client';

import { FormField } from '@/components/ui/FormField';
import { Select } from '@/components/ui/Select';
import type { ProfilingRun } from '@/lib/api/adminMeasurements';
import { EmptyState } from '@/components/ui/EmptyState';
import { Bone } from '@/components/ui/Bone';
import { DATA_ROW, DATA_TABLE, DATA_TD, DATA_TH, NUMERIC } from '@/components/ui/dataTable';
import { TableScroll } from '@/components/ui/TableScroll';

import { useAdminView } from '../adminKept';
import { profilingSummary } from '../reads/measurements';
import { FILTER_ROW, FINE_PRINT, Notice } from '../console';
import { INPUT, number } from '../shared';
import {
  LISTED_OPERATIONS,
  MIN_PERCENTILE_SAMPLES,
  timingRows,
  type FormattedDuration,
} from './present';
import { runLabel } from './runLabel';
import { useAdminRead } from './useAdminRead';

function ReadFailure({ error, stale }: { error: string | null; stale: boolean }) {
  if (!error) return null;
  return (
    <Notice error>
      {error}
      {stale && ' Couldn’t refresh; showing the previous read.'}
    </Notice>
  );
}

/** As tall as the menu of runs, whether or not there is one. */
const RUN_ROW = `${FILTER_ROW} min-h-8 [@media(pointer:coarse)]:min-h-11`;

export function TimingsPanel({
  runId,
  runs,
  onPick,
  onDenied,
  refreshKey,
  unsettled,
}: {
  runId: string;
  runs: ProfilingRun[];
  onPick: (runId: string) => void;
  onDenied: () => void;
  refreshKey: number;
  /** The list may still say that the run is gone, so no error about it is shown yet. */
  unsettled: boolean;
}) {
  const view = useAdminView(profilingSummary, runId);
  const { data, error, loading, stale } = useAdminRead(view, refreshKey, onDenied);
  const rows = data ? timingRows(data) : [];
  const run = runs.find((entry) => entry.run_id === runId) ?? null;

  return (
    <section aria-labelledby="timings-heading" className="flex flex-col gap-3">
      <div className={RUN_ROW}>
        <h3 id="timings-heading" className="sr-only">
          Timings
        </h3>
        {runs.length > 1 || (runs.length === 1 && !run) ? (
          <FormField layout="inline" label="Run">
            <Select
              className={`${INPUT} w-64`}
              value={runId}
              onValueChange={onPick}
              options={[
                ...(run ? [] : [{ value: runId, label: runId }]),
                ...runs.map((entry) => ({ value: entry.run_id, label: runLabel(entry) })),
              ]}
            />
          </FormField>
        ) : (
          <span className="text-sm leading-5 text-secondary" title={runId}>
            Run {run ? runLabel(run) : runId}
          </span>
        )}
      </div>

      {!unsettled && <ReadFailure error={error} stale={stale} />}

      {loading && !data ? (
        <RowsOutline />
      ) : (
        data && (
          <>
            {rows.length === 0 ? (
              <EmptyState>No samples stored for this run yet.</EmptyState>
            ) : (
              <TableScroll label="Timings table">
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
              </TableScroll>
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

/** The table's height with one row per operation, as a run that measured them all has. */
function RowsOutline() {
  return (
    <div aria-hidden>
      <div className="h-9 border-b border-border" />
      {LISTED_OPERATIONS.map((operation) => (
        <div key={operation} className={`${DATA_TD} last:border-b-0`}>
          <Bone className="h-5" />
        </div>
      ))}
    </div>
  );
}

/** The panel's outline while the run it is about is not known. */
export function TimingsOutline() {
  return (
    <div className="flex flex-col gap-3">
      <div className={RUN_ROW} />
      <RowsOutline />
    </div>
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
