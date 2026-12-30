'use client';

import { useLayoutEffect, useMemo } from 'react';

import { ListArea, ListStale } from '@/components/features/admin/list/ListHead';
import { ListTable } from '@/components/features/admin/list/ListTable';
import { FormField } from '@/components/ui/FormField';
import { Section } from '@/components/ui/Section';
import { Select } from '@/components/ui/Select';
import type { ProfilingRun } from '@/lib/api/adminMeasurements';

import { useAdminView } from '../adminKept';
import { profilingSummary } from '../reads/measurements';
import { useHostNames } from '../serverNames';
import { useAdminRead } from '../useAdminRead';
import { LISTED_OPERATIONS, timingRows, type TimingRow } from './present';
import { runLabel } from './runLabel';
import { timesWords, timingColumns } from './timingColumns';

const WORDS = {
  name: 'Operation',
  one: 'sample',
  many: 'samples',
  nothing: 'No sample completed with collection closed, so there is nothing to compute this from.',
};
const columnsOf = (onOpen: (row: TimingRow) => void) => timingColumns(WORDS, onOpen);

/** At the end of the heading, as wide and as tall whether it names the run or offers others. */
const RUN = 'flex min-h-8 w-72 items-center [@media(pointer:coarse)]:min-h-11';

const TABLE = {
  name: 'admin:measurements:timings',
  label: 'Timings',
  what: 'timings',
  // As a run that measured every operation has.
  outlineRows: LISTED_OPERATIONS.length,
  rowKey: (row: TimingRow) => row.key,
  empty: 'No samples stored for this run yet.',
};
const OUTLINE_COLUMNS = columnsOf(() => {});

interface TableProps {
  /** Pass a stable function: every row is drawn again with another. */
  onOpen: (row: TimingRow) => void;
  onDenied: () => void;
  refreshKey: number;
  /** The list may still say that the run is gone, so no error about it is shown yet. */
  unsettled: boolean;
  /** Once a run's timings are known, or cannot be: the table then has its height. */
  onAnswered: () => void;
}

/** How long each operation took in one run. A row opens its samples. */
export function Timings({
  runId,
  runs,
  onPick,
  ...table
}: TableProps & {
  /** Null while the run to show is not known. */
  runId: string | null;
  runs: ProfilingRun[];
  onPick: (runId: string) => void;
}) {
  return (
    <Section
      id="timings-heading"
      title="Timings"
      about={timesWords(WORDS.many)}
      ruled={false}
      actions={
        <div className={RUN}>
          {runId === null ? null : <RunPicker runId={runId} runs={runs} onPick={onPick} />}
        </div>
      }
    >
      <ListArea>
        {runId === null ? (
          <ListTable {...TABLE} columns={OUTLINE_COLUMNS} rows={null} loading />
        ) : (
          <TimingsTable key={runId} runId={runId} {...table} />
        )}
      </ListArea>
    </Section>
  );
}

function TimingsTable({
  runId,
  onOpen,
  onDenied,
  refreshKey,
  unsettled,
  onAnswered,
}: TableProps & { runId: string }) {
  const view = useAdminView(profilingSummary, runId);
  const read = useAdminRead(view, refreshKey, onDenied);
  const { data, answered } = read;
  const error = unsettled ? null : read.error;
  // Before the frame that shows them, so that kept timings hold nothing back.
  useLayoutEffect(() => {
    if (answered) onAnswered();
  }, [answered, onAnswered]);
  const rows = useMemo(() => (data ? timingRows(data) : null), [data]);
  const columns = useMemo(() => columnsOf(onOpen), [onOpen]);
  return (
    <>
      {data && error !== null ? (
        <ListStale readAt={data.read_at} reason={error} busy={read.loading} onRetry={read.retry} />
      ) : null}
      <ListTable
        {...TABLE}
        columns={columns}
        rows={rows}
        loading={data === null && (read.loading || unsettled)}
        error={error}
        onRetry={read.retry}
      />
    </>
  );
}

function RunPicker({
  runId,
  runs,
  onPick,
}: {
  runId: string;
  runs: ProfilingRun[];
  onPick: (runId: string) => void;
}) {
  const servers = useHostNames();
  const run = runs.find((entry) => entry.run_id === runId);
  if (runs.length === (run ? 1 : 0))
    return (
      <span className="truncate text-[13px] text-muted sm:ml-auto" title={runId}>
        Run {run ? runLabel(run, servers) : runId}
      </span>
    );
  return (
    <FormField layout="inline" label="Run" className="w-full">
      <Select
        className="ui-input min-w-0 flex-1 px-2.5 text-[13px]"
        value={runId}
        onValueChange={onPick}
        options={[
          // One that the address names may not be among the newest.
          ...(run ? [] : [{ value: runId, label: runId }]),
          ...runs.map((entry) => ({ value: entry.run_id, label: runLabel(entry, servers) })),
        ]}
      />
    </FormField>
  );
}
