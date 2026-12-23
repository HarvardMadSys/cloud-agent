'use client';

import Link from 'next/link';
import { useCallback, useState } from 'react';

import { PageHeader } from '@/components/ui/PageHeader';
import { RefreshButton } from '@/components/ui/RefreshButton';

import { ReadNotice } from '../ReadNotice';
import { useAdminView } from '../adminKept';
import { AdminPage } from '../AdminPage';
import { profilingRuns } from '../reads/measurements';
import { FINE_PRINT, Notice } from '../console';
import { AdminRequired } from '../shared';
import { MeasurementControlPanel } from './MeasurementControlPanel';
import { SamplesPanel } from './SamplesPanel';
import { TimingsOutline, TimingsPanel } from './TimingsPanel';
import { WriterLoss } from './WriterLoss';
import { SERVER_SIDE_NOTE } from './present';
import {
  MEASUREMENTS_PATH,
  namesRecords,
  selectionFromQuery,
  selectionQuery,
  type MeasurementSelection,
} from './selection';
import { useAdminRead } from '../useAdminRead';
import { useQueryFilters } from '../useQueryFilters';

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

const queryFromLink = ({ selection, error }: ReturnType<typeof selectionFromQuery>) =>
  error ? null : selectionQuery(selection);

export default function AdminMeasurementsPage() {
  // A link this page cannot serve is shown as it is until the admin chooses to read something else.
  const [{ selection, error: linkError }, setLink] = useQueryFilters(
    selectionFromQuery,
    queryFromLink,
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

  if (denied) return <AdminRequired />;

  return (
    <AdminPage section="measurements">
      <div className="flex flex-wrap items-start gap-x-6 gap-y-3">
        <div className="min-w-0 flex-1 basis-80">
          <PageHeader
            oneLine
            title="Measurements"
            description="Explore operation timings and investigate slow sandbox interactions."
          />
        </div>
        {!linkError && <MeasurementControlPanel onDenied={onDenied} refreshKey={refreshKey} />}
        <RefreshButton onClick={() => setRefreshKey((value) => value + 1)} />
      </div>

      <div className="flex flex-col gap-1">
        <ServerSideLine />
        {!linkError && <WriterLoss onDenied={onDenied} refreshKey={refreshKey} />}
      </div>

      {linkError ? (
        <Notice error>
          {linkError} Nothing was read.{' '}
          <Link className="underline" href={MEASUREMENTS_PATH}>
            Show all measurements
          </Link>
        </Notice>
      ) : (
        <>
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
          {!known && <TimingsOutline />}
          {runId && (
            <TimingsPanel
              key={runId}
              runId={runId}
              runs={runs.data?.runs ?? []}
              onPick={(run) => update({ run, measurement: null })}
              onDenied={onDenied}
              refreshKey={refreshKey}
              unsettled={runs.loading}
            />
          )}
          {known && (
            <SamplesPanel
              selection={selection}
              runId={runId}
              update={update}
              onDenied={onDenied}
              refreshKey={refreshKey}
              unsettled={runs.loading}
            />
          )}
        </>
      )}
    </AdminPage>
  );
}

function ServerSideLine() {
  return (
    <>
      <h2 className="sr-only">Measurements</h2>
      <p className={FINE_PRINT}>
        How long sandbox startup, terminal opening and file access take,{' '}
        <span
          className="cursor-help underline decoration-dotted underline-offset-2"
          title={SERVER_SIDE_NOTE}
        >
          timed on the server
        </span>
        .
      </p>
    </>
  );
}
