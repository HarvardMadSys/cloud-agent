'use client';

// The Admin measurements page's list of samples, filtered by the selection, with one sample open.

import { useCallback, useEffect, useRef, useState } from 'react';

import { Select } from '@/components/ui/Select';
import {
  listMeasurements,
  type MeasurementFilters,
  type MeasurementPage,
  type MeasurementSummary,
} from '@/lib/api/adminMeasurements';
import { useOpenedAfterMount } from '@/lib/useOpenedAfterMount';
import { getErrorMessage } from '@/lib/utils/errors';

import {
  DATA_TABLE,
  DATA_TD,
  DATA_TH,
  NUMERIC,
  SECTION_HEADING,
  Status,
  TABLE_SCROLL,
} from '../console';
import { accessDenied, BUTTON, dateTime, ErrorNotice, timeTitle } from '../shared';
import { RowsSkeleton } from './RowsSkeleton';
import { SampleBreakdown } from './SampleBreakdown';
import {
  LISTED_OPERATIONS,
  duration,
  operationLabel,
  operationName,
  sampleResult,
} from './present';
import { filterChips, parseAttemptId, type MeasurementSelection } from './selection';
import { useAdminRead } from './useAdminRead';

/** The operation menu's value when a link selected several operations at once. */
const SEVERAL = '\u0000several';

export function SamplesPanel({
  selection,
  runId,
  ready,
  update,
  onDenied,
  refreshKey,
}: {
  selection: MeasurementSelection;
  runId: string | null;
  ready: boolean;
  update: (patch: Partial<MeasurementSelection>) => void;
  onDenied: () => void;
  refreshKey: number;
}) {
  const filters: MeasurementFilters = {
    run_id: runId ?? undefined,
    operation: selection.operation,
    request_kind: selection.request_kind,
    coverage_scope: selection.coverage_scope,
    outcome: selection.outcome ?? undefined,
    collection_complete: selection.collection_complete ?? undefined,
    job_id: selection.job_id ?? undefined,
    thread_id: selection.thread_id ?? undefined,
    // The URL reader refuses an attempt id it cannot parse before this panel
    // mounts, so this never widens a read by dropping one.
    attempt_id: parseAttemptId(selection.attempt_id ?? '').attemptId ?? undefined,
    interaction_id: selection.interaction_id ?? undefined,
  };
  // Keyed by value, so expanding a sample -- which changes the selection but
  // not the filters -- does not re-read the list.
  const filterKey = JSON.stringify(filters);
  const read = useCallback(
    (signal: AbortSignal, _nonce: number) =>
      listMeasurements(JSON.parse(filterKey) as MeasurementFilters, signal),
    [filterKey],
  );
  const { data, error, loading, stale } = useAdminRead<MeasurementPage>(
    read,
    refreshKey,
    onDenied,
    ready,
  );

  const [more, setMore] = useState<{
    rows: MeasurementSummary[];
    next: string | null;
  } | null>(null);
  const [moreLoading, setMoreLoading] = useState(false);
  const [moreError, setMoreError] = useState<string | null>(null);
  const moreRequest = useRef<AbortController | null>(null);
  useEffect(() => {
    // A new first page starts the list again.
    moreRequest.current?.abort();
    setMore(null);
    setMoreLoading(false);
    setMoreError(null);
  }, [data]);
  useEffect(() => () => moreRequest.current?.abort(), []);

  const rows = data ? [...data.measurements, ...(more?.rows ?? [])] : [];
  const next = more ? more.next : (data?.next_cursor ?? null);

  async function loadMore() {
    if (!next || moreLoading) return;
    moreRequest.current?.abort();
    const controller = new AbortController();
    moreRequest.current = controller;
    setMoreLoading(true);
    setMoreError(null);
    try {
      const page = await listMeasurements(
        { ...(JSON.parse(filterKey) as MeasurementFilters), after: next },
        controller.signal,
      );
      if (controller.signal.aborted) return;
      setMore((current) => ({
        rows: [...(current?.rows ?? []), ...page.measurements],
        next: page.next_cursor,
      }));
    } catch (e) {
      if (controller.signal.aborted) return;
      if (accessDenied(e)) onDenied();
      else setMoreError(getErrorMessage(e));
    } finally {
      if (!controller.signal.aborted) setMoreLoading(false);
    }
  }

  const chips = filterChips(selection);
  const operationValue =
    selection.operation.length === 0
      ? ''
      : selection.operation.length === 1
        ? selection.operation[0]
        : SEVERAL;
  const unlistedOperation =
    operationValue !== '' &&
    operationValue !== SEVERAL &&
    !LISTED_OPERATIONS.includes(operationValue);
  const open = selection.measurement;
  const openElsewhere =
    open !== null && data !== null && !rows.some((row) => row.measurement_id === open);
  const narrowed = chips.length > 0 || selection.operation.length > 0;

  return (
    <section aria-labelledby="samples-heading" className="mt-3 flex flex-col gap-3">
      <div className="flex flex-wrap items-center gap-3">
        <h3 id="samples-heading" className={`${SECTION_HEADING} flex-1`}>
          Samples
        </h3>
        <Select
          aria-label="Operation"
          className="ui-input min-h-11 w-52 shrink-0 py-1.5"
          value={operationValue}
          onValueChange={(value) => {
            if (value === SEVERAL) return;
            update({ operation: value ? [value] : [], measurement: null });
          }}
          options={[
            { value: '', label: 'All operations' },
            ...LISTED_OPERATIONS.map((operation) => ({
              value: operation,
              label: operationName(operation),
            })),
            ...(operationValue === SEVERAL
              ? [{ value: SEVERAL, label: selection.operation.map(operationName).join(', ') }]
              : []),
            ...(unlistedOperation ? [{ value: operationValue, label: operationValue }] : []),
          ]}
        />
      </div>

      {chips.length > 0 && (
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <span className="text-secondary">{runId ? 'Only' : 'From every run, only'}</span>
          {chips.map((chip) => (
            <span
              key={chip.label}
              className="inline-flex max-w-full items-center gap-1 rounded-full bg-surface-muted py-0.5 pl-2.5 pr-1 text-foreground"
            >
              <span className="truncate">{chip.label}</span>
              <button
                type="button"
                className="rounded-full px-1 text-muted transition-colors hover:bg-surface-hover hover:text-foreground"
                aria-label={`Remove filter: ${chip.label}`}
                onClick={() => update({ ...chip.clear, measurement: null })}
              >
                ×
              </button>
            </span>
          ))}
        </div>
      )}

      {error && (
        <ErrorNotice>
          {error}
          {stale && ' Couldn’t refresh; showing the previous read.'}
        </ErrorNotice>
      )}

      {openElsewhere && open && (
        <div className="border-y border-border py-4">
          <div className="mb-3 flex items-center justify-between gap-3">
            <p className="truncate text-sm font-medium text-foreground">Sample {open}</p>
            <button
              type="button"
              className="text-xs text-secondary transition-colors hover:text-foreground"
              onClick={() => update({ measurement: null })}
            >
              Close
            </button>
          </div>
          <SampleBreakdown
            measurementId={open}
            runId={runId}
            update={update}
            onDenied={onDenied}
            refreshKey={refreshKey}
          />
        </div>
      )}

      {(loading || !ready) && !data ? (
        <RowsSkeleton rows={4} />
      ) : (
        data && (
          <>
            {rows.length === 0 ? (
              <p className="text-sm text-secondary" title={data.empty_reason}>
                {narrowed
                  ? 'No samples match these filters.'
                  : 'No samples yet. Turn measurement on, then use a sandbox, open a terminal or browse files.'}
              </p>
            ) : (
              <div className={TABLE_SCROLL}>
                <table className={`${DATA_TABLE} min-w-[680px]`}>
                  <thead>
                    <tr>
                      <th scope="col" className={`${DATA_TH} w-[34%]`}>
                        Operation
                      </th>
                      <th scope="col" className={`${DATA_TH} ${NUMERIC}`}>
                        Duration
                      </th>
                      <th scope="col" className={DATA_TH}>
                        Result
                      </th>
                      <th scope="col" className={DATA_TH}>
                        Host
                      </th>
                      <th scope="col" className={`${DATA_TH} ${NUMERIC}`}>
                        Time
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((row) => (
                      <SampleRow
                        key={row.measurement_id}
                        row={row}
                        open={open === row.measurement_id}
                        runId={runId}
                        update={update}
                        onDenied={onDenied}
                        refreshKey={refreshKey}
                      />
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            {moreError && <ErrorNotice>{moreError}</ErrorNotice>}
            {next && (
              <button
                type="button"
                className={`${BUTTON} self-start`}
                disabled={moreLoading}
                onClick={() => void loadMore()}
              >
                {moreLoading ? 'Loading…' : 'Load more samples'}
              </button>
            )}
          </>
        )
      )}
    </section>
  );
}

/** A result in words; one that is not plain success has a dot in front. */
function SampleResultWords({ row }: { row: MeasurementSummary }) {
  const result = sampleResult(row);
  const words = <span title={result.title}>{result.label}</span>;
  if (result.tone === 'ok') return <span className="text-secondary">{words}</span>;
  return <Status tone={result.tone === 'warn' ? 'warning' : 'bad'}>{words}</Status>;
}

function SampleRow({
  row,
  open,
  runId,
  update,
  onDenied,
  refreshKey,
}: {
  row: MeasurementSummary;
  open: boolean;
  runId: string | null;
  update: (patch: Partial<MeasurementSelection>) => void;
  onDenied: () => void;
  refreshKey: number;
}) {
  const measured = duration(row.duration_us);
  const toggle = () => update({ measurement: open ? null : row.measurement_id });
  const cell = `${DATA_TD} whitespace-nowrap ${open ? 'border-b-0' : ''}`;
  // A breakdown the reader opens fades in; one the page's address opened is
  // there with the page.
  const opened = useOpenedAfterMount(open);
  return (
    <>
      <tr
        className={`cursor-pointer transition-colors hover:bg-surface-muted/50 ${
          open ? 'bg-surface-muted/50' : ''
        }`}
        onClick={toggle}
      >
        <th scope="row" className={`${cell.replace('py-2.5', 'py-0')} font-normal`}>
          {/* The button is the keyboard's way in; its click reaches the row. */}
          <button
            type="button"
            aria-expanded={open}
            className="ui-focus-ring flex min-h-11 items-center gap-2 rounded-sm text-left font-medium text-foreground"
          >
            <span
              aria-hidden
              className={`text-xs text-muted transition-transform duration-snappy ease-spring-snappy ${open ? 'rotate-90' : ''}`}
            >
              ▶
            </span>
            {operationLabel(row)}
          </button>
        </th>
        <td className={`${cell} ${NUMERIC} text-foreground`} title={measured.exact ?? undefined}>
          {measured.display}
        </td>
        <td className={cell}>
          <SampleResultWords row={row} />
        </td>
        <td className={`${cell} text-muted`}>{row.host_id}</td>
        <td
          className={`${cell} ${NUMERIC} text-muted`}
          title={`${timeTitle(row.observed_at) ?? ''}\nReceived ${dateTime(row.received_at)}`}
        >
          {dateTime(row.observed_at)}
        </td>
      </tr>
      {open && (
        <tr>
          <td
            colSpan={5}
            className={`border-b border-border/60 bg-surface-muted/50 px-3 pb-5 pt-2 ${opened ? 'ui-enter' : ''}`}
          >
            {/* Zero intrinsic width: the breakdown fills the row without
                reflowing the columns above it. */}
            <div className="w-0 min-w-full">
              <SampleBreakdown
                measurementId={row.measurement_id}
                runId={runId}
                update={update}
                onDenied={onDenied}
                refreshKey={refreshKey}
              />
            </div>
          </td>
        </tr>
      )}
    </>
  );
}
