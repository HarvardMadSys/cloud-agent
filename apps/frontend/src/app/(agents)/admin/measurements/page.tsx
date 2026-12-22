'use client';

import Link from 'next/link';
import { useSearchParams } from 'next/navigation';
import { Suspense, useCallback, useEffect, useRef, useState } from 'react';

import { useAuth } from '@/components/providers';
import { hasAgentPermission } from '@/components/providers/AuthProvider';
import { listProfilingRuns, type ProfilingRunCatalogue } from '@/lib/api/adminMeasurements';

import { AdminNavigation } from '../AdminNavigation';
import { ADMIN_PAGE, AdminPageHeader } from '../AdminPageHeader';
import { FINE_PRINT, PAGE_HEAD, PAGE_STACK } from '../console';
import { AdminRequired, BUTTON, ErrorNotice } from '../shared';
import { MeasurementControlPanel } from './MeasurementControlPanel';
import { SamplesPanel } from './SamplesPanel';
import { TimingsPanel } from './TimingsPanel';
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

//: The catalogue is a bounded page, not the whole history.
const RUN_LIMIT = 50;

export default function AdminMeasurementsPage() {
  const { state } = useAuth();
  if (!hasAgentPermission(state.user?.agent_access, 'agent.admin')) return <AdminRequired />;
  return (
    <Suspense fallback={<MeasurementsSkeleton />}>
      <MeasurementsView key={state.user?.id ?? 'admin'} />
    </Suspense>
  );
}

/**
 * The page, with its selection kept in the address bar.
 *
 * The selection is this view's state, written back with native history so a
 * link can be shared; expanding a sample or changing a filter re-reads only
 * what depends on it instead of remounting every panel. A URL this view did
 * not write -- a link, the Admin tab, Back -- is read back into the state.
 */
function MeasurementsView() {
  const query = useSearchParams().toString();
  const [initial] = useState(() => selectionFromQuery(query));
  const [selection, setSelection] = useState<MeasurementSelection>(initial.selection);
  // A link this page cannot serve is a state, not a constant: it is shown as
  // it is until the admin chooses to read something else.
  const [linkError, setLinkError] = useState<string | null>(initial.error);
  const [denied, setDenied] = useState(false);
  const [refreshKey, setRefreshKey] = useState(0);
  const onDenied = useCallback(() => setDenied(true), []);
  /** The query this view last read or wrote, so its own writes are not read back as links. */
  const seen = useRef(query);

  useEffect(() => {
    if (query === seen.current) return;
    seen.current = query;
    const next = selectionFromQuery(query);
    setSelection(next.selection);
    setLinkError(next.error);
  }, [query]);

  useEffect(() => {
    // A link this page cannot serve is left exactly as it is.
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

  const readRuns = useCallback(
    (signal: AbortSignal, _nonce: number) => listProfilingRuns({ limit: RUN_LIMIT }, signal),
    [],
  );
  const runs = useAdminRead<ProfilingRunCatalogue>(readRuns, refreshKey, onDenied, !linkError);

  if (denied) return <AdminRequired />;

  // The page is about one run: the one the link names, else the newest. A
  // link that names records -- a turn, an attempt, an interaction -- is read
  // across every run instead, because it asked for those records wherever
  // they are.
  const records = namesRecords(selection);
  const runId = selection.run ?? (records ? null : (runs.data?.runs[0]?.run_id ?? null));
  const runKnown = selection.run !== null || records || runs.data !== null || runs.error !== null;

  return (
    <div lang="en" className="min-w-0 flex-1 overflow-y-auto">
      <section className={ADMIN_PAGE}>
        {/* The heading's row: the control puts its state and its button at
            the far end, Refresh follows them, and what the control has to say
            takes the full width under the row. */}
        <div className={PAGE_HEAD}>
          <AdminPageHeader
            section="Measurements"
            description="Explore operation timings and investigate slow sandbox interactions."
          />
          {!linkError && <MeasurementControlPanel onDenied={onDenied} refreshKey={refreshKey} />}
          {/* Alone after the heading, Refresh takes the far end itself. */}
          <button
            className={`${BUTTON} sm:[header+&]:ml-auto`}
            type="button"
            onClick={() => setRefreshKey((value) => value + 1)}
          >
            Refresh
          </button>
        </div>
        <AdminNavigation current="measurements" />

        <div className={`mt-6 ${PAGE_STACK} [&_[role=alert]]:my-0`}>
          <div className="flex flex-col gap-1">
            <ServerSideLine />
            {!linkError && <WriterLoss onDenied={onDenied} refreshKey={refreshKey} />}
          </div>

          {linkError ? (
            <ErrorNotice>
              {linkError} Nothing was read.{' '}
              <Link className="underline" href={MEASUREMENTS_PATH}>
                Show all measurements
              </Link>
            </ErrorNotice>
          ) : (
            <>
              {runs.error && (
                <ErrorNotice>
                  {runs.error}{' '}
                  {runs.stale
                    ? 'Couldn’t refresh the list of runs; showing the previous one.'
                    : 'The list of runs could not be read, so samples are shown from every run.'}
                </ErrorNotice>
              )}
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
              <SamplesPanel
                selection={selection}
                runId={runId}
                ready={runKnown}
                update={update}
                onDenied={onDenied}
                refreshKey={refreshKey}
              />
            </>
          )}
        </div>
      </section>
    </div>
  );
}

/** What the page measures, and that the server does the timing. */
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

// ---------------------------------------------------------------------------
// Shells
// ---------------------------------------------------------------------------

function MeasurementsSkeleton() {
  return (
    <div className="min-w-0 flex-1 overflow-y-auto">
      <section className={ADMIN_PAGE}>
        <div className="mt-6 h-14 animate-pulse rounded-lg bg-surface-muted" />
        <div className="mt-6 h-32 animate-pulse rounded-lg bg-surface-muted" />
        <div className="mt-6 h-64 animate-pulse rounded-lg bg-surface-muted" />
      </section>
    </div>
  );
}
