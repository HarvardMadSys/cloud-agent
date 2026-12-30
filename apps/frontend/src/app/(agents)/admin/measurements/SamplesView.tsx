'use client';

import { useCallback, useRef, useState } from 'react';

import { useAdminView } from '../adminKept';
import { Below } from '../outlines';
import { ReadNotice } from '../ReadNotice';
import { profilingRuns } from '../reads/measurements';
import { useAdminRead } from '../useAdminRead';
import { MeasurementsHead, type ViewTabs } from './MeasurementsHead';
import type { TimingRow } from './present';
import { Samples } from './Samples';
import { EMPTY_SELECTION, namesRecords, type MeasurementSelection } from './selection';
import { Timings } from './Timings';

/**
 * The list of runs, and the run to read: the one the link names, else the newest. A link that names
 * records is read across every run, wherever they are. `known` is false until there is a list, kept
 * or new, to say which is newest.
 */
function useRunToRead(selection: MeasurementSelection, refreshKey: number, onDenied: () => void) {
  const runs = useAdminRead(useAdminView(profilingRuns), refreshKey, onDenied);
  const newest = runs.data?.runs[0]?.run_id ?? null;
  if (selection.run !== null) return { runs, runId: selection.run, known: true };
  if (namesRecords(selection)) return { runs, runId: null, known: true };
  return { runs, runId: newest, known: runs.answered };
}

/**
 * What measurement timed while it was turned on: its switch, one run's timings, and every sample.
 */
export function SamplesView({
  selection,
  change,
  tabs,
  onDenied,
}: {
  selection: MeasurementSelection;
  /** Pass a stable function. */
  change: (patch: Partial<MeasurementSelection>) => void;
  tabs: ViewTabs;
  onDenied: () => void;
}) {
  const [refreshKey, setRefreshKey] = useState(0);
  const { runs, runId, known } = useRunToRead(selection, refreshKey, onDenied);
  const [timed, setTimed] = useState(false);
  const onTimed = useCallback(() => setTimed(true), []);

  const samples = useRef<HTMLHeadingElement>(null);
  const openSamples = useCallback(
    ({ narrows }: TimingRow) => {
      change({ ...EMPTY_SELECTION, run: selection.run, ...narrows });
      samples.current?.scrollIntoView?.({ block: 'start' });
      samples.current?.focus({ preventScroll: true });
    },
    [change, selection.run],
  );

  const list = { onDenied, refreshKey, unsettled: runs.loading };
  return (
    <>
      <MeasurementsHead
        tabs={tabs}
        refreshing={runs.loading}
        onRefresh={() => setRefreshKey((value) => value + 1)}
        refreshKey={refreshKey}
        onDenied={onDenied}
      />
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
          onPick={(run) => change({ run, measurement: null })}
          onOpen={openSamples}
          onAnswered={onTimed}
          {...list}
        />
      )}
      {known && (
        // The timings above them can have any number of rows, and names of several lines.
        <Below ready={timed || runId === null}>
          <Samples
            selection={selection}
            runId={runId}
            titleRef={samples}
            everyRun={selection.run === null && namesRecords(selection)}
            update={change}
            {...list}
          />
        </Below>
      )}
    </>
  );
}
