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
import { getErrorMessage } from '@/lib/utils/errors';

import { accessDenied, BUTTON, CARD, dateTime, ErrorNotice, timeTitle } from '../shared';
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
    <section aria-labelledby="samples-heading" className="mt-8">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h3
          id="samples-heading"
          className="text-base font-semibold text-gray-900 dark:text-gray-50"
        >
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
        <div className="mt-3 flex flex-wrap items-center gap-2 text-xs">
          <span className="text-gray-500 dark:text-gray-400">
            {runId ? 'Only' : 'From every run, only'}
          </span>
          {chips.map((chip) => (
            <span
              key={chip.label}
              className="inline-flex max-w-full items-center gap-1 rounded-full bg-gray-100 py-0.5 pl-2.5 pr-1 text-gray-700 dark:bg-white/5 dark:text-gray-300"
            >
              <span className="truncate">{chip.label}</span>
              <button
                type="button"
                className="rounded-full px-1 text-muted hover:bg-gray-200 hover:text-gray-700 dark:hover:bg-white/10 dark:hover:text-gray-200"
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
        <div className={`${CARD} mt-3 px-5 py-4`}>
          <div className="mb-3 flex items-center justify-between gap-3">
            <p className="truncate text-sm font-medium text-gray-900 dark:text-gray-100">
              Sample {open}
            </p>
            <button
              type="button"
              className="text-xs text-gray-500 hover:text-gray-900 dark:text-gray-400 dark:hover:text-gray-100"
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
        <div className={`${CARD} mt-3`}>
          <RowsSkeleton rows={4} />
        </div>
      ) : (
        data && (
          <>
            <div className={`${CARD} mt-3 overflow-x-auto`}>
              {rows.length === 0 ? (
                <p
                  className="px-5 py-5 text-sm text-gray-500 dark:text-gray-400"
                  title={data.empty_reason}
                >
                  {narrowed
                    ? 'No samples match these filters.'
                    : 'No samples yet. Turn measurement on, then use a sandbox, open a terminal or browse files.'}
                </p>
              ) : (
                <table className="w-full min-w-[720px] text-left text-sm">
                  <thead className="border-b border-gray-100 bg-gray-50/70 text-xs uppercase text-gray-500 dark:border-white/5 dark:bg-white/[0.02] dark:text-gray-400">
                    <tr>
                      <th className="px-5 py-3 font-medium">Operation</th>
                      <th className="px-5 py-3 text-right font-medium">Duration</th>
                      <th className="px-5 py-3 font-medium">Result</th>
                      <th className="px-5 py-3 font-medium">Time</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-gray-100 dark:divide-white/5">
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
              )}
            </div>
            {moreError && <ErrorNotice>{moreError}</ErrorNotice>}
            {next && (
              <div className="mt-5 flex justify-center">
                <button
                  type="button"
                  className={BUTTON}
                  disabled={moreLoading}
                  onClick={() => void loadMore()}
                >
                  {moreLoading ? 'Loading…' : 'Load more samples'}
                </button>
              </div>
            )}
          </>
        )
      )}
    </section>
  );
}

const RESULT_TONE = {
  ok: 'text-gray-500 dark:text-gray-400',
  warn: 'text-amber-700 dark:text-amber-400',
  bad: 'text-red-600 dark:text-red-400',
} as const;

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
  const result = sampleResult(row);
  const toggle = () => update({ measurement: open ? null : row.measurement_id });
  return (
    <>
      <tr
        className={`cursor-pointer transition-colors hover:bg-gray-50/70 dark:hover:bg-white/[0.03] ${
          open ? 'bg-gray-50/70 dark:bg-white/[0.03]' : ''
        }`}
        onClick={toggle}
      >
        <th scope="row" className="px-5 py-3 font-normal">
          {/* The button is the keyboard's way in; its click reaches the row. */}
          <button
            type="button"
            aria-expanded={open}
            className="flex items-center gap-2 text-left font-medium text-gray-900 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-crimson dark:text-gray-100"
          >
            <span
              aria-hidden
              className={`text-[10px] text-muted transition-transform ${open ? 'rotate-90' : ''}`}
            >
              ▶
            </span>
            {operationLabel(row)}
          </button>
        </th>
        <td
          className="whitespace-nowrap px-5 py-3 text-right tabular-nums text-gray-900 dark:text-gray-100"
          title={measured.exact ?? undefined}
        >
          {measured.display}
        </td>
        <td className={`whitespace-nowrap px-5 py-3 text-xs ${RESULT_TONE[result.tone]}`}>
          <span title={result.title}>{result.label}</span>
        </td>
        <td
          className="whitespace-nowrap px-5 py-3 text-xs text-gray-500 dark:text-gray-400"
          title={`${timeTitle(row.observed_at) ?? ''}\nReceived ${dateTime(row.received_at)}`}
        >
          {dateTime(row.observed_at)}
        </td>
      </tr>
      {open && (
        <tr>
          <td colSpan={4} className="bg-gray-50/70 px-5 pb-5 pt-2 dark:bg-white/[0.03]">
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
