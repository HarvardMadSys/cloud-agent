'use client';

import Link from 'next/link';
import { useParams, useSearchParams } from 'next/navigation';
import { Suspense, useCallback, useState, type ReactNode } from 'react';

import { useAuth } from '@/components/providers';
import type { MeasurementSummary } from '@/lib/api/adminMeasurements';
import type { AdminAttempt, AdminRunDetail } from '@/lib/api/adminRuns';
import { conversationHref } from '@/lib/api/adminConversations';
import { ReadNotice } from '../../ReadNotice';
import { conversationLink } from '../../activity/filters';
import { LoadingLine } from '@/components/ui/LoadingLine';
import { usePoll } from '@/lib/usePoll';
import { BackLink } from '@/components/ui/BackLink';
import { PageHeader } from '@/components/ui/PageHeader';
import { RefreshButton } from '@/components/ui/RefreshButton';

import { useAdminView } from '../../adminKept';
import { AdminPage } from '../../AdminPage';
import { turn } from '../../reads/activity';
import { samples } from '../../reads/measurements';
import { Resources } from '../Resources';
import { serverName } from '../../serverName';
import { TurnFacts } from '../TurnFacts';
import { TurnFailure } from '../TurnFailure';
import { TurnFigures } from '../TurnFigures';
import { TurnSteps } from '../TurnSteps';
import { TurnWaiting } from '../TurnWaiting';
import { duration, sampleResult } from '../../measurements/present';
import { EMPTY_SELECTION, MEASUREMENTS_PATH, selectionHref } from '../../measurements/selection';
import { AdminRequired, dateTime } from '../../shared';
import { DETAIL_COLUMN, DETAIL_LINK, WARNING_TEXT, DetailLines } from '../../console';
import { RunStatus } from '../RunStatus';
import { UsageSnapshot } from '../UsageSnapshot';
import { useAdminRead } from '../../useAdminRead';

const TERMINAL = new Set(['succeeded', 'failed', 'cancelled']);
/** How often a turn that is not over is read again. */
const LIVE_MS = 5_000;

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
  'Tool calls, their resources and startup show the latest run; the other figures and tokens cover every run.';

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
  return (
    <Suspense>
      <RunDetails key={`${state.user?.id}:${params?.jobId}`} jobId={params?.jobId ?? ''} />
    </Suspense>
  );
}

function RunDetails({ jobId }: { jobId: string }) {
  const linked = conversationLink(useSearchParams().toString(), false);
  const [revision, setRevision] = useState(0);
  const [denied, setDenied] = useState(false);
  const onAccessDenied = useCallback(() => setDenied(true), []);

  const view = useAdminView(turn, jobId);
  const {
    data: detail,
    error,
    loading,
    stale,
    retry,
    replace,
  } = useAdminRead(view, revision, onAccessDenied);
  usePoll(
    async (signal) => {
      try {
        const now = await view.read();
        if (signal.aborted) return;
        replace(now);
        // What it used and the turns beside it are read again once, with its end.
        if (TERMINAL.has(now.run.state)) setRevision((value) => value + 1);
      } catch {
        // Read as by Refresh, which says why it fails.
        if (!signal.aborted && error === null) retry();
      }
    },
    detail && !TERMINAL.has(detail.run.state) ? LIVE_MS : null,
  );

  const attempts = [...(detail?.attempts ?? [])].sort(
    (a, b) => b.attempt_no - a.attempt_no || b.attempt_id - a.attempt_id,
  );
  const threadId = detail?.run.thread_id;
  const filters = linked.filters ?? {};
  const taskHref = threadId ? conversationHref(threadId, filters) : null;
  if (denied) return <AdminRequired />;
  return (
    <AdminPage section="runs">
      <TurnHead
        back={
          <BackLink href={taskHref ?? '/admin/activity'}>
            {taskHref ? (
              <span className="line-clamp-1 [overflow-wrap:anywhere]">
                {detail?.run.title ?? 'Task'}
              </span>
            ) : (
              'Activity'
            )}
          </BackLink>
        }
        run={detail?.run}
        causeTold={detail?.wait !== undefined}
        actions={
          <>
            {threadId ? (
              <TurnSteps
                threadId={threadId}
                jobId={jobId}
                filters={filters}
                refreshKey={revision}
                onDenied={onAccessDenied}
              />
            ) : null}
            <RefreshButton
              label="Refresh turn"
              busy={loading}
              onClick={() => setRevision((value) => value + 1)}
            />
          </>
        }
      />
      <ReadNotice error={error} stale={stale} onRetry={retry} />
      {loading && !detail && <LoadingLine>Loading turn…</LoadingLine>}
      {detail && (
        <TurnBody
          detail={detail}
          attempts={attempts}
          revision={revision}
          taskHref={taskHref}
          onDenied={onAccessDenied}
        />
      )}
    </AdminPage>
  );
}

/** What the turn did and used, under its head. */
function TurnBody({
  detail,
  attempts,
  revision,
  taskHref,
  onDenied,
}: {
  detail: AdminRunDetail;
  /** Its runs, the latest first. */
  attempts: AdminRunDetail['attempts'];
  revision: number;
  taskHref: string | null;
  onDenied: () => void;
}) {
  const { id, state } = detail.run;
  // The latest run is the one that produced, or is producing, the turn's result.
  const latest = attempts[0];
  const first = attempts[attempts.length - 1];
  const restarted = restartNote(attempts);
  const startup = useStartupSample(id, latest?.attempt_id ?? null, revision, onDenied);
  const tokens = <UsageSnapshot usage={detail.usage} />;
  return (
    <div className={DETAIL_COLUMN}>
      <div className="flex min-w-0 flex-col gap-5 empty:hidden">
        {detail.failure && <TurnFailure failure={detail.failure} />}
        {detail.wait && <TurnWaiting wait={detail.wait} run={detail.run} />}
        {restarted && (
          <p className={WARNING_TEXT} title={RESTART_SCOPE}>
            {restarted}
          </p>
        )}
        <TurnFigures
          started={first?.started_at}
          finished={TERMINAL.has(state) ? (latest?.finished_at ?? undefined) : null}
          statistics={detail.session_statistics}
        />
      </div>
      <TurnFacts
        detail={detail}
        latest={latest}
        first={first}
        startup={startup ? startupValue(startup) : null}
        taskHref={taskHref}
      />
      {latest ? (
        <Resources
          key={latest.attempt_id}
          jobId={id}
          attemptId={latest.attempt_id}
          refreshKey={revision}
          onAccessDenied={onDenied}
          tokens={tokens}
        />
      ) : (
        tokens
      )}
    </div>
  );
}

/**
 * The turn's number, state, ID and its task's title; "Turn" until it is read. The steps beside the
 * number come later and fit there on a phone too, so that they move nothing.
 */
function TurnHead({
  back,
  run,
  causeTold,
  actions,
}: {
  back: ReactNode;
  run: AdminRunDetail['run'] | undefined;
  /** Whether the page says why the turn waits, when that is known. */
  causeTold: boolean;
  actions: ReactNode;
}) {
  return (
    <div className="min-w-0">
      <PageHeader
        back={back}
        title={run ? `Turn ${run.turn_no}` : 'Turn'}
        actions={actions}
        beside
      />
      <DetailLines
        states={
          run && (
            <>
              <RunStatus state={run.state} />
              {run.state === 'queued' && !causeTold && (
                <span className="text-xs text-muted">Waiting to start</span>
              )}
            </>
          )
        }
        id={run?.id}
        idName="turn ID"
      >
        {run?.title ? (
          <p className="mt-1 break-words text-sm leading-5 text-secondary">{run.title}</p>
        ) : null}
      </DetailLines>
    </div>
  );
}
