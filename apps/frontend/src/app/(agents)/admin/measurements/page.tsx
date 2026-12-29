'use client';

import Link from 'next/link';
import { useCallback, useRef, useState } from 'react';

import { useAdminView } from '../adminKept';
import { AdminPage } from '../AdminPage';
import { Notice } from '../console';
import { Below } from '../outlines';
import { ReadNotice } from '../ReadNotice';
import { profilingRuns } from '../reads/measurements';
import { AdminRequired } from '../shared';
import { useAdminRead } from '../useAdminRead';
import { useQueryFilters } from '../useQueryFilters';
import { MeasurementsHead, PlainHead } from './MeasurementsHead';
import type { TimingRow } from './present';
import { Samples } from './Samples';
import {
  EMPTY_SELECTION,
  MEASUREMENTS_PATH,
  namesRecords,
  selectionFromQuery,
  selectionQuery,
  type MeasurementSelection,
} from './selection';
import { Timings } from './Timings';

/**
 * The list of runs, and the run to read: the one the link names, else the newest. A link that names
 * records is read across every run, wherever they are. `known` is false until there is a list, kept
 * or new, to say which is newest.
 */
function useRunToRead(
  selection: MeasurementSelection,
  refreshKey: number,
  onDenied: () => void,
  enabled: boolean,
) {
  const runs = useAdminRead(useAdminView(profilingRuns), refreshKey, onDenied, enabled);
  const newest = runs.data?.runs[0]?.run_id ?? null;
  if (selection.run !== null) return { runs, runId: selection.run, known: true };
  if (namesRecords(selection)) return { runs, runId: null, known: true };
  return { runs, runId: newest, known: runs.answered };
}

type LinkedSelection = ReturnType<typeof selectionFromQuery>;

const queryFromLink = ({ selection, error }: LinkedSelection) =>
  error ? null : selectionQuery(selection);
const openSample = ({ selection }: LinkedSelection) => selection.measurement;
const about = ({ selection: { job_id, thread_id, attempt_id, interaction_id } }: LinkedSelection) =>
  job_id ?? thread_id ?? attempt_id ?? interaction_id;

export default function AdminMeasurementsPage() {
  // A link this page cannot serve is shown as it is until the admin chooses to read something else.
  const [{ selection, error: linkError }, setLink] = useQueryFilters(
    selectionFromQuery,
    queryFromLink,
    openSample,
    about,
  );
  const [denied, setDenied] = useState(false);
  const [refreshKey, setRefreshKey] = useState(0);
  const onDenied = useCallback(() => setDenied(true), []);
  const update = useCallback(
    (patch: Partial<MeasurementSelection>) =>
      setLink((current) => ({ selection: { ...current.selection, ...patch }, error: null })),
    [setLink],
  );

  const { runs, runId, known } = useRunToRead(selection, refreshKey, onDenied, !linkError);
  const [timed, setTimed] = useState(false);
  const onTimed = useCallback(() => setTimed(true), []);

  const samples = useRef<HTMLDivElement>(null);
  const openSamples = useCallback(
    ({ narrows }: TimingRow) => {
      setLink(({ selection: { run } }) => ({
        selection: { ...EMPTY_SELECTION, run, ...narrows },
        error: null,
      }));
      samples.current?.scrollIntoView?.({ block: 'start' });
      samples.current?.focus({ preventScroll: true });
    },
    [setLink],
  );

  if (denied) return <AdminRequired />;

  const head = {
    refreshing: runs.loading,
    onRefresh: () => setRefreshKey((value) => value + 1),
  };
  if (linkError)
    return (
      <AdminPage section="measurements">
        <PlainHead {...head} />
        <Notice error>
          {linkError} Nothing was read.{' '}
          <Link className="underline" href={MEASUREMENTS_PATH}>
            Show all measurements
          </Link>
        </Notice>
      </AdminPage>
    );

  const list = { onDenied, refreshKey, unsettled: runs.loading };
  return (
    <AdminPage section="measurements">
      <MeasurementsHead {...head} refreshKey={refreshKey} onDenied={onDenied} />
      <ReadNotice
        error={
          runs.error &&
          (runs.stale
            ? `The list of runs could not be read again. ${runs.error}`
            : `The list of runs could not be read, so samples are shown from every run. ${runs.error}`)
        }
        stale={runs.stale}
        what="runs"
        onRetry={runs.retry}
      />
      {(!known || runId !== null) && (
        <Timings
          runId={runId}
          runs={runs.data?.runs ?? []}
          onPick={(run) => update({ run, measurement: null })}
          onOpen={openSamples}
          onAnswered={onTimed}
          {...list}
        />
      )}
      {known && (
        // The timings above them can have any number of rows, and names of several lines.
        <Below ready={timed || runId === null}>
          <div ref={samples} tabIndex={-1} className="scroll-mt-4 outline-none">
            <Samples
              selection={selection}
              runId={runId}
              everyRun={selection.run === null && namesRecords(selection)}
              update={update}
              {...list}
            />
          </div>
        </Below>
      )}
    </AdminPage>
  );
}
