'use client';

import Link from 'next/link';
import { useParams, useSearchParams } from 'next/navigation';
import { Suspense, useCallback, useEffect, useState, type ReactNode } from 'react';

import { useAuth } from '@/components/providers';
import { hasAgentPermission } from '@/components/providers/AuthProvider';
import { listMeasurements, type MeasurementSummary } from '@/lib/api/adminMeasurements';
import { getAdminRun, type AdminAttempt, type AdminRunDetail } from '@/lib/api/adminRuns';
import { conversationHref } from '@/lib/api/adminConversations';
import { conversationLink } from '../../conversations/filters';
import { getErrorMessage } from '@/lib/utils/errors';
import { BackLink } from '@/components/ui/BackLink';
import { PageHeader } from '@/components/ui/PageHeader';

import { AdminNavigation } from '../../AdminNavigation';
import { ADMIN_PAGE } from '../../adminPage';
import { Resources } from '../Resources';
import { serverName } from '../../serverName';
import { SessionStatistics } from '../SessionStatistics';
import { TurnFacts } from '../TurnFacts';
import { TurnFailure } from '../TurnFailure';
import { duration, sampleResult } from '../../measurements/present';
import { EMPTY_SELECTION, MEASUREMENTS_PATH, selectionHref } from '../../measurements/selection';
import { accessDenied, AdminRequired, BUTTON, dateTime } from '../../shared';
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
function useStartupSample(jobId: string, attemptId: number | null, revision: number) {
  const [sample, setSample] = useState<MeasurementSummary | null>(null);
  useEffect(() => {
    setSample(null);
    if (attemptId === null) return;
    const controller = new AbortController();
    listMeasurements(
      { job_id: jobId, attempt_id: attemptId, operation: ['attempt.startup'], limit: 1 },
      controller.signal,
    )
      .then((page) => {
        if (!controller.signal.aborted) setSample(page.measurements[0] ?? null);
      })
      .catch(() => {
        // A line the header can do without: no sample is shown, not an error.
      });
    return () => controller.abort();
  }, [jobId, attemptId, revision]);
  return sample;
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

function RunDetails({ jobId }: { jobId: string }) {
  const linked = conversationLink(useSearchParams().toString(), false);
  const [detail, setDetail] = useState<AdminRunDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [revision, setRevision] = useState(0);
  const [denied, setDenied] = useState(false);
  const onAccessDenied = useCallback(() => setDenied(true), []);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError(null);
    getAdminRun(jobId, controller.signal)
      .then((next) => {
        if (controller.signal.aborted) return;
        setDetail(next);
      })
      .catch((e: unknown) => {
        if (!controller.signal.aborted) {
          if (accessDenied(e)) setDenied(true);
          else setError(getErrorMessage(e));
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [jobId, revision]);

  const attempts = [...(detail?.attempts ?? [])].sort(
    (a, b) => b.attempt_no - a.attempt_no || b.attempt_id - a.attempt_id,
  );
  // The latest run is the one that produced, or is producing, the turn's result.
  const latest = attempts[0];
  const first = attempts[attempts.length - 1];
  const restarted = restartNote(attempts);
  const startup = useStartupSample(jobId, latest?.attempt_id ?? null, revision);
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
        {error && <Notice error>{error}</Notice>}
        {loading && !detail && (
          <p role="status" className="text-sm text-muted">
            Loading turn…
          </p>
        )}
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
                key={`resources:${latest.attempt_id}:${revision}`}
                jobId={jobId}
                attemptId={latest.attempt_id}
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
      size="detail"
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
