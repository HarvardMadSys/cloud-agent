'use client';

// What the host measured of one turn: each attempt's CPU, memory and network, its calls and the
// programs they ran. The turn's tokens are in Usage, and one call's own timing is in its step.

import { Fragment, useMemo } from 'react';

import { useT } from '@/components/providers';
import { RetryNotice } from '@/components/ui/RetryNotice';
import type { AgentJobApi, AgentThreadEventApi } from '@/lib/api/agents';

import { toAttemptTelemetry } from '../adapt/resources';
import { displayEvents } from '../adapt/transcriptFold';
import {
  AttemptMeasurements,
  coveredPercent,
  partialCoverage,
} from '../measurements/AttemptMeasurements';
import { resourceStats } from '../measurements/resourceStats';
import { toolTimings } from '../measurements/toolTimings';
import {
  useAttemptTelemetry,
  type AttemptTelemetryRead,
} from '../measurements/useAttemptTelemetry';
import { DetailSection, EmptyNote } from './StepDetailParts';

const NO_EVENTS: AgentThreadEventApi[] = [];

/** How far the page has read the turn's events, which say the calls that were made. */
interface EventsReading {
  eventsLoading: boolean;
  eventsFailed: boolean;
}

function Loading() {
  const t = useT();
  return (
    <p role="status" className="text-[12px] text-secondary">
      {t('measurements.loadingAttempt')}
    </p>
  );
}

/** Says that something is missing from the turn's events only once they have been read. */
function NoneRecorded({ eventsLoading, eventsFailed, note }: EventsReading & { note: string }) {
  const t = useT();
  if (eventsLoading) return <Loading />;
  return <EmptyNote>{eventsFailed ? t('runDetails.eventsUnread') : note}</EmptyNote>;
}

/** An attempt's CPU, memory and network, or why there are none to show. */
function AttemptUsage({
  read: { data, failed, loading, retry },
  running,
}: {
  read: AttemptTelemetryRead;
  running: boolean;
}) {
  const t = useT();
  const { resources } = data ? toAttemptTelemetry(data) : {};
  const stats = resources ? resourceStats(resources, t) : [];
  const notice = failed ? (
    <RetryNotice
      message={t('measurements.attemptUnavailable')}
      onRetry={retry}
      className="text-[12px]"
    />
  ) : null;
  if (stats.length === 0) {
    if (loading) return <Loading />;
    if (notice) return notice;
    return (
      <EmptyNote>{t(running ? 'runDetails.measuredAtEnd' : 'runDetails.notMeasured')}</EmptyNote>
    );
  }
  return (
    <>
      {notice}
      <p className="flex flex-wrap gap-x-1.5 gap-y-1 tabular-nums">
        {stats.map(({ label, value }, index) => (
          <Fragment key={label}>
            {index > 0 ? <span aria-hidden="true">·</span> : null}
            <span>
              <span className="text-secondary">{label} </span>
              {value}
            </span>
          </Fragment>
        ))}
      </p>
      {partialCoverage(resources, stats.length) ? (
        <p role="note" className="text-[12px] text-status-warning">
          {t('measurements.partialDetail', { percent: coveredPercent(resources) })}
        </p>
      ) : null}
    </>
  );
}

/**
 * One attempt's figures above its calls. The calls come from the events, so they are listed while
 * the figures are read, and stay when those are read again at the attempt's end.
 */
function AttemptFigures({
  jobId,
  job,
  running,
  attemptId,
  events,
  ...reading
}: EventsReading & {
  jobId: string;
  job?: AgentJobApi | null;
  running: boolean;
  attemptId: number;
  events: AgentThreadEventApi[];
}) {
  const t = useT();
  // The host reports the figures as the attempt ends; those of one that has ended do not change.
  const read = useAttemptTelemetry(jobId, attemptId, running ? 'running' : 'ended');
  const timings = useMemo(
    () => toolTimings(displayEvents(events, job ?? undefined)),
    [events, job],
  );
  const { durationMs, resources } = read.data ? toAttemptTelemetry(read.data) : {};
  const noCalls = timings.length === 0 && !resources?.toolCalls.length;
  return (
    <div className="space-y-2">
      <AttemptUsage {...{ read, running }} />
      {noCalls && !read.loading ? (
        <NoneRecorded note={t('runDetails.noToolCalls')} {...reading} />
      ) : null}
      <AttemptMeasurements timings={timings} durationMs={durationMs} resources={resources} />
    </div>
  );
}

export function RunMeasurementsTab({
  turnNo,
  jobId,
  job,
  runningAttemptId,
  attempts,
  attemptNumbers,
  ...reading
}: EventsReading & {
  turnNo: number;
  jobId: string;
  /** The turn's row, when the page has it. */
  job?: AgentJobApi | null;
  /** The attempt a host is running now: its figures are read again when it ends. */
  runningAttemptId: number | null;
  /** The turn's events by attempt id. */
  attempts: Array<[number, AgentThreadEventApi[]]>;
  /** Each attempt's number within the turn, by its id, where the page knows it. */
  attemptNumbers: Map<number, number>;
}) {
  const t = useT();
  const events = new Map(attempts);
  // An attempt that stored no event can still have been measured.
  const known = [...attemptNumbers.keys(), ...events.keys()];
  // The row names its latest attempt even when neither the timings nor the events came.
  if (job?.current_attempt_id) known.push(job.current_attempt_id);
  const ids = [...new Set(known)].sort((a, b) => a - b);
  const title = (id: number) => {
    const attempt = attemptNumbers.get(id);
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
            events={events.get(id) ?? NO_EVENTS}
            {...{ jobId, job, ...reading }}
          />
        </DetailSection>
      ))}
    </>
  );
}
