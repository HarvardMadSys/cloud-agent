'use client';

import Link from 'next/link';
import { useParams, useSearchParams } from 'next/navigation';
import { Suspense, useCallback, useState, type ReactNode } from 'react';

import { useAuth } from '@/components/providers';
import { hasAgentPermission } from '@/components/providers/AuthProvider';
import type { MeasurementSummary } from '@/lib/api/adminMeasurements';
import type { AdminAttempt, AdminRunDetail } from '@/lib/api/adminRuns';
import { conversationHref } from '@/lib/api/adminConversations';
import { conversationLink } from '../../conversations/filters';
import { LoadingLine } from '@/components/ui/LoadingLine';
import { BackLink } from '@/components/ui/BackLink';
import { PageHeader } from '@/components/ui/PageHeader';

import { useAdminView } from '../../adminKept';
import { AdminNavigation } from '../../AdminNavigation';
import { ADMIN_PAGE } from '../../adminPage';
import { turn } from '../../reads/activity';
import { samples } from '../../reads/measurements';
import { Resources } from '../Resources';
import { serverName } from '../../serverName';
import { SessionStatistics } from '../SessionStatistics';
import { TurnFacts } from '../TurnFacts';
import { TurnFailure } from '../TurnFailure';
import { duration, sampleResult } from '../../measurements/present';
import { EMPTY_SELECTION, MEASUREMENTS_PATH, selectionHref } from '../../measurements/selection';
import { useAdminRead } from '../../measurements/useAdminRead';
import { AdminRequired, BUTTON, dateTime } from '../../shared';
import {
  DETAIL_COLUMN,
  DETAIL_LINK,
  Notice,
  PAGE_STACK,
  WARNING_TEXT,
  DetailLines,
} from '../../console';
import { RunStatus } from '../RunStatus';
import { UsageSnapshot } from '../UsageSnapshot';

/** How an earlier run of the turn ended, in the words an admin reads it in. */
function earlierRun(attempt: AdminAttempt): string {
  const host = attempt.host ? serverName(attempt.host, attempt.physical_host) : 'an unknown server';
  const at = dateTime(attempt.finished_at ?? attempt.started_at);
  if (attempt.status === 'superseded') return `the run on ${host} stopped responding (${at})`;
  if (attempt.status === 'aborted') return `the run on ${host} could not start (${at})`;
  return `the run on ${host} ended (${at})`;
}

/** Which sections describe the latest run and which the whole turn. */
const RESTART_SCOPE =
  'Resources and startup show the latest run; turn statistics and token usage cover every run.';

/**
 * Said only when the turn ran more than once.
 *
 * A turn normally runs once. A second run exists because the platform restarted
 * the turn after the first one stopped reporting or could not start, which is
 * the one thing about runs an admin needs to know.
 */
function restartNote(attempts: AdminAttempt[]): string | null {
  // Newest first, so every run after the first entry is an earlier one.
  const earlier = attempts.slice(1).reverse();
  if (!earlier.length) return null;
  const times = earlier.length === 1 ? 'once' : `${earlier.length} times`;
  return `Restarted ${times}: ${earlier.map(earlierRun).join('; ')}.`;
}

/**
 * The latest run's startup sample, when measurement recorded one.
 *
 * Only on while measurement is collecting, so its absence says nothing and the
 * page shows nothing for it; the breakdown lives on the Measurements page.
 */
function useStartupSample(
  jobId: string,
  attemptId: number | null,
  revision: number,
  onDenied: () => void,
) {
  const view = useAdminView(samples, {
    job_id: jobId,
    attempt_id: attemptId ?? undefined,
    operation: ['attempt.startup'],
    limit: 1,
  });
  // A line the header can do without: when the read fails no sample is shown, and no error.
  const { data } = useAdminRead(view, revision, onDenied, attemptId !== null);
  return data?.measurements[0] ?? null;
}

/** "3.73 s", linked to the sample's breakdown, and its result when it did not succeed. */
function startupValue(sample: MeasurementSummary): ReactNode {
  const result = sampleResult(sample);
  return (
    <>
      <Link
        className={DETAIL_LINK}
        href={selectionHref(MEASUREMENTS_PATH, {
          ...EMPTY_SELECTION,
          measurement: sample.measurement_id,
        })}
        title="From the runner claiming the turn to the prompt reaching the agent. Opens where the time went."
      >
        {duration(sample.duration_us).display}
      </Link>
      {result.tone !== 'ok' && (
        <span
          className={`ml-2 ${result.tone === 'bad' ? 'text-status-error' : 'text-status-warning'}`}
          title={result.title}
        >
          {result.label}
        </span>
      )}
    </>
  );
}

export default function AdminRunPage() {
  const params = useParams<{ jobId: string }>();
  const { state } = useAuth();
  if (!hasAgentPermission(state.user?.agent_access, 'agent.admin')) return <AdminRequired />;
  return (
    <Suspense>
      <RunDetails key={`${state.user?.id}:${params?.jobId}`} jobId={params?.jobId ?? ''} />
    </Suspense>
  );
}

function ReadFailure({ error, stale }: { error: string | null; stale: boolean }) {
  if (!error) return null;
  return (
    <Notice error>
      {error}
      {stale && ' Couldn’t refresh; showing the previous read.'}
    </Notice>
  );
}

function RunDetails({ jobId }: { jobId: string }) {
  const linked = conversationLink(useSearchParams().toString(), false);
  const [revision, setRevision] = useState(0);
  const [denied, setDenied] = useState(false);
  const onAccessDenied = useCallback(() => setDenied(true), []);

  const {
    data: detail,
    error,
    loading,
    stale,
  } = useAdminRead(useAdminView(turn, jobId), revision, onAccessDenied);

  const attempts = [...(detail?.attempts ?? [])].sort(
    (a, b) => b.attempt_no - a.attempt_no || b.attempt_id - a.attempt_id,
  );
  // The latest run is the one that produced, or is producing, the turn's result.
  const latest = attempts[0];
  const first = attempts[attempts.length - 1];
  const restarted = restartNote(attempts);
  const startup = useStartupSample(jobId, latest?.attempt_id ?? null, revision, onAccessDenied);
  const sessionHref = detail?.run.thread_id
    ? conversationHref(detail.run.thread_id, linked.filters ?? {})
    : null;
  if (denied) return <AdminRequired />;
  return (
    <div lang="en" className="min-w-0 flex-1 overflow-y-auto">
      <section className={`${ADMIN_PAGE} ${PAGE_STACK}`}>
        <TurnHead
          back={
            <BackLink href={sessionHref ?? '/admin/activity'}>
              {sessionHref ? 'Back to session' : 'All sessions'}
            </BackLink>
          }
          run={detail?.run}
          sessionHref={sessionHref}
          actions={
            <button
              className={BUTTON}
              disabled={loading}
              type="button"
              onClick={() => setRevision((value) => value + 1)}
            >
              Refresh turn
            </button>
          }
        />
        <AdminNavigation current="runs" />
        <ReadFailure error={error} stale={stale} />
        {loading && !detail && <LoadingLine>Loading turn…</LoadingLine>}
        {detail && (
          <div className={DETAIL_COLUMN}>
            <div className="flex min-w-0 flex-col gap-5">
              {detail.failure && <TurnFailure failure={detail.failure} />}
              <TurnFacts
                detail={detail}
                latest={latest}
                first={first}
                startup={startup ? startupValue(startup) : null}
                sessionHref={sessionHref}
              />
              {restarted && (
                <p className={WARNING_TEXT} title={RESTART_SCOPE}>
                  {restarted}
                </p>
              )}
            </div>
            {latest && (
              <Resources
                key={latest.attempt_id}
                jobId={jobId}
                attemptId={latest.attempt_id}
                refreshKey={revision}
                onAccessDenied={onAccessDenied}
              />
            )}
            <SessionStatistics statistics={detail.session_statistics} />
            <UsageSnapshot usage={detail.usage} />
          </div>
        )}
      </section>
    </div>
  );
}

/** The turn's number, session title, state and ID; "Turn details" until it is read. */
function TurnHead({
  back,
  run,
  sessionHref,
  actions,
}: {
  back: ReactNode;
  run: AdminRunDetail['run'] | undefined;
  sessionHref: string | null;
  actions: ReactNode;
}) {
  return (
    <PageHeader
      back={back}
      title={run ? `Turn ${run.turn_no}` : 'Turn details'}
      description="Inspect execution results, inference requests, and resource usage for this turn."
      actions={actions}
    >
      <DetailLines
        states={
          run && (
            <>
              <RunStatus state={run.state} />
              {run.state === 'queued' && (
                <span className="text-xs text-muted">Waiting to start</span>
              )}
            </>
          )
        }
        id={run?.id}
        idName="turn ID"
      >
        {run?.title && (
          <p className="mt-1 break-words text-sm leading-5 text-secondary">
            {sessionHref ? (
              <Link href={sessionHref} className={DETAIL_LINK}>
                {run.title}
              </Link>
            ) : (
              run.title
            )}
          </p>
        )}
      </DetailLines>
    </PageHeader>
  );
}
