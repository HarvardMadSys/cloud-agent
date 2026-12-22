'use client';

import Link from 'next/link';
import { useSearchParams } from 'next/navigation';
import { useCallback, useEffect, useRef, useState } from 'react';

import { useAuth } from '@/components/providers';
import { listProfilingRuns } from '@/lib/api/adminMeasurements';
import { PageHeader } from '@/components/ui/PageHeader';

import { AdminNavigation } from '../AdminNavigation';
import { ADMIN_PAGE } from '../adminPage';
import { FINE_PRINT, Notice, PAGE_STACK } from '../console';
import { AdminRequired, BUTTON } from '../shared';
import { MeasurementControlPanel } from './MeasurementControlPanel';
import { keepNewestRun, keptNewestRun } from './newestRun';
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
import { useAdminRead } from './useAdminRead';

// The catalogue is a bounded page, not the whole history.
const RUN_LIMIT = 50;

const readRuns = (signal: AbortSignal) => listProfilingRuns({ limit: RUN_LIMIT }, signal);

/**
 * The list of runs, and the run to read: the one the link names, else the newest. A link that names
 * records is read across every run, wherever they are. `known` is false until the list has answered
 * what is newest; `runId` is then the run it named on the last visit, to be read ahead.
 */
function useRunToRead(
  selection: MeasurementSelection,
  refreshKey: number,
  onDenied: () => void,
  enabled: boolean,
) {
  const userId = useAuth().state.user?.id;
  const [expected] = useState(() => keptNewestRun(userId));
  const runs = useAdminRead(readRuns, refreshKey, onDenied, enabled);
  const named = runs.data !== null;
  const newest = runs.data?.runs[0]?.run_id ?? null;
  useEffect(() => {
    if (userId && named) keepNewestRun(userId, newest);
  }, [userId, named, newest]);
  if (selection.run !== null) return { runs, runId: selection.run, known: true };
  if (namesRecords(selection)) return { runs, runId: null, known: true };
  return { runs, runId: runs.answered ? newest : expected, known: runs.answered };
}

/**
 * The selection is this view's state, written to the address bar with native history, so expanding
 * a sample re-reads only what depends on it. A URL this view did not write is read back into the
 * state.
 */
export default function AdminMeasurementsPage() {
  const query = useSearchParams().toString();
  const [initial] = useState(() => selectionFromQuery(query));
  const [selection, setSelection] = useState<MeasurementSelection>(initial.selection);
  // A link this page cannot serve is shown as it is until the admin chooses to read something else.
  const [linkError, setLinkError] = useState<string | null>(initial.error);
  const [denied, setDenied] = useState(false);
  const [refreshKey, setRefreshKey] = useState(0);
  const onDenied = useCallback(() => setDenied(true), []);
  /** The query last read or written, so this view's own writes are not read back as links. */
  const seen = useRef(query);

  useEffect(() => {
    if (query === seen.current) return;
    seen.current = query;
    const next = selectionFromQuery(query);
    setSelection(next.selection);
    setLinkError(next.error);
  }, [query]);

  useEffect(() => {
    if (linkError) return;
    const next = selectionQuery(selection);
    if (next === seen.current) return;
    seen.current = next;
    const path = window.location.pathname;
    window.history.replaceState(null, '', next ? `${path}?${next}` : path);
  }, [selection, linkError]);

  const update = useCallback((patch: Partial<MeasurementSelection>) => {
    setLinkError(null);
    setSelection((current) => ({ ...current, ...patch }));
  }, []);

  const { runs, runId, known } = useRunToRead(selection, refreshKey, onDenied, !linkError);

  if (denied) return <AdminRequired />;

  return (
    <div lang="en" className="min-w-0 flex-1 overflow-y-auto">
      <section className={ADMIN_PAGE}>
        <div className="flex flex-wrap items-start gap-x-6 gap-y-3">
          <div className="min-w-0 flex-1 basis-80">
            <PageHeader
              size="admin"
              title="Measurements"
              description="Explore operation timings and investigate slow sandbox interactions."
            />
          </div>
          {!linkError && <MeasurementControlPanel onDenied={onDenied} refreshKey={refreshKey} />}
          <button
            className={BUTTON}
            type="button"
            onClick={() => setRefreshKey((value) => value + 1)}
          >
            Refresh
          </button>
        </div>
        <AdminNavigation current="measurements" />

        <div className={`mt-6 ${PAGE_STACK}`}>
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
              {runs.error && (
                <Notice error>
                  {runs.error}{' '}
                  {runs.stale
                    ? 'Couldn’t refresh the list of runs; showing the previous one.'
                    : 'The list of runs could not be read, so samples are shown from every run.'}
                </Notice>
              )}
              {!known && <TimingsOutline />}
              {/* Mounted while hidden, the panels read the expected run beside the list. */}
              <div hidden={!known} className={known ? 'contents' : undefined}>
                {runId && (
                  <TimingsPanel
                    key={runId}
                    runId={runId}
                    runs={runs.data?.runs ?? []}
                    onPick={(run) => update({ run, measurement: null })}
                    onDenied={onDenied}
                    refreshKey={refreshKey}
                  />
                )}
                {(known || runId) && (
                  <SamplesPanel
                    selection={selection}
                    runId={runId}
                    update={update}
                    onDenied={onDenied}
                    refreshKey={refreshKey}
                  />
                )}
              </div>
            </>
          )}
        </div>
      </section>
    </div>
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
