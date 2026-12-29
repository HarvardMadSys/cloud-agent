'use client';

// What the host measured of one turn: each attempt's calls and the programs they ran. The turn's
// tokens are in Usage, and one call's own timing is in its step.

import { useMemo } from 'react';

import { useT } from '@/components/providers';
import { RetryNotice } from '@/components/ui/RetryNotice';
import type { AgentJobApi } from '@/lib/api/agents';
import { processObservation, type AttemptLog } from '@/lib/trajectory/spans';

import { turnRows } from '../adapt/turnRows';
import { AttemptMeasurements } from '../measurements/AttemptMeasurements';
import { toolTimings } from '../measurements/toolTimings';
import {
  useAttemptTrajectory,
  type AttemptTrajectoryRead,
} from '../measurements/useAttemptTrajectory';
import { DetailSection, EmptyNote } from './StepDetailParts';

/** How far the page has read what the turn did, which says the calls that were made. */
interface Reading {
  loading: boolean;
  failed: boolean;
}

function Loading() {
  const t = useT();
  return (
    <p role="status" className="text-[12px] text-secondary">
      {t('measurements.loadingAttempt')}
    </p>
  );
}

/** Says that something is missing only once all of the turn has been read. */
function NoneRecorded({ loading, failed, note }: Reading & { note: string }) {
  const t = useT();
  if (loading) return <Loading />;
  return <EmptyNote>{failed ? t('runDetails.recordsUnread') : note}</EmptyNote>;
}

/** Why the calls and programs below have no CPU and memory, unless they were measured. */
function MissingFigures({
  read: { data, failed, loading, retry },
  running,
}: {
  read: AttemptTrajectoryRead;
  running: boolean;
}) {
  const t = useT();
  if (failed) {
    return (
      <RetryNotice
        message={t('measurements.attemptUnavailable')}
        onRetry={retry}
        className="text-[12px]"
      />
    );
  }
  if (data && processObservation(data)) return null;
  if (loading) return <Loading />;
  return (
    <EmptyNote>{t(running ? 'runDetails.measuredAtEnd' : 'runDetails.notMeasured')}</EmptyNote>
  );
}

/**
 * One attempt's calls and programs. The page has the calls, so they are listed while the figures are
 * read, and stay when those are read again at the attempt's end.
 */
function AttemptFigures({
  jobId,
  job,
  running,
  attemptId,
  attempt,
  ...reading
}: Reading & {
  jobId: string;
  job?: AgentJobApi | null;
  running: boolean;
  attemptId: number;
  attempt?: AttemptLog;
}) {
  const t = useT();
  // The host reports the figures as the attempt ends; those of one that has ended do not change.
  const read = useAttemptTrajectory(jobId, attemptId, running ? 'running' : 'ended');
  const timings = useMemo(
    () => toolTimings(attempt ? turnRows([attempt], job ?? undefined) : []),
    [attempt, job],
  );
  const noCalls = timings.length === 0 && !read.data?.spans.some(({ kind }) => kind === 'tool');
  return (
    <div className="space-y-2">
      <MissingFigures {...{ read, running }} />
      {noCalls && !read.loading ? (
        <NoneRecorded note={t('runDetails.noToolCalls')} {...reading} />
      ) : null}
      <AttemptMeasurements timings={timings} attempt={read.data} />
    </div>
  );
}

export function RunMeasurementsTab({
  turnNo,
  jobId,
  job,
  runningAttemptId,
  attempts,
  ...reading
}: Reading & {
  turnNo: number;
  jobId: string;
  /** The turn's row, when the page has it. */
  job?: AgentJobApi | null;
  /** The attempt a host is running now: its figures are read again when it ends. */
  runningAttemptId: number | null;
  attempts: readonly AttemptLog[];
}) {
  const t = useT();
  const read = new Map(attempts.map((attempt) => [attempt.attempt_id, attempt]));
  // The row names its latest attempt even when what it did could not be read.
  const latest = job?.current_attempt_id;
  const ids = [...new Set([...read.keys(), ...(latest ? [latest] : [])])];
  const title = (id: number) => {
    const attempt = read.get(id)?.attempt_no;
    return attempt === undefined
      ? `${t('stepDetails.attemptId')} ${id}`
      : t('turnNavigation.attempt', { attempt });
  };
  return (
    <>
      <h4 className="text-[12px] font-medium text-secondary">
        {t('runDetails.measurementsTitle', { number: turnNo })}
      </h4>
      {ids.length === 0 ? <NoneRecorded note={t('runDetails.noAttempts')} {...reading} /> : null}
      {ids.map((id) => (
        // The same element for one attempt or many, so a retry keeps what is open in the first.
        <DetailSection key={id} title={ids.length === 1 ? undefined : title(id)}>
          <AttemptFigures
            attemptId={id}
            running={id === runningAttemptId}
            attempt={read.get(id)}
            {...{ jobId, job, ...reading }}
          />
        </DetailSection>
      ))}
    </>
  );
}
