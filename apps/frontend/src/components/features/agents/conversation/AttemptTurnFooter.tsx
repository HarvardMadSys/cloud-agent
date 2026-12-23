'use client';

import { useContext } from 'react';

import { useT } from '@/components/providers';
import type { AgentAttemptTelemetryApi } from '@/lib/api/agents';
import { useSkeleton } from '@/lib/useSkeleton';

import { toAttemptTelemetry } from '../adapt/resources';
import { useAttemptTelemetry } from '../measurements/useAttemptTelemetry';
import { TurnFooter, type TurnFooterVariant } from './TurnFooter';
import { EventsRead } from './useArrivals';
import type { FooterDisclosure } from './useFooterDisclosure';
import type { AgentJob } from '../types';

/**
 * The id of the attempt on screen. An attempt's number is known from the turn's events; until they
 * are read the attempt shown is the turn's current one.
 */
export function shownAttemptId(job: AgentJob, attemptNo: number): number | undefined {
  if (attemptNo === 0) return job.currentAttemptId ?? undefined;
  return job.attempts.find((attempt) => attempt.no === attemptNo)?.id;
}

/** `job` with the attempt's own figures, where `TurnFooter` looks for them. */
function withTelemetry(job: AgentJob, attemptNo: number, data: AgentAttemptTelemetryApi): AgentJob {
  const telemetry = toAttemptTelemetry(data);
  if (attemptNo === 0) return { ...job, ...telemetry };
  return {
    ...job,
    attempts: job.attempts.map((attempt) =>
      attempt.id === data.attempt_id ? { ...attempt, telemetry } : attempt,
    ),
  };
}

/**
 * Load only the selected retry's heavy tool/process rows, not every retry on each poll. A settled
 * attempt's line has the height of a measured turn that made calls while its figures and the turn's
 * events are read, so neither answer moves the actions below it. Nothing read earlier tells the
 * other turns apart: one without figures or calls gives the room back.
 */
export function AttemptTurnFooter({
  job,
  attemptNo,
  variant,
  disclosure,
}: {
  job: AgentJob;
  attemptNo: number;
  variant: TurnFooterVariant;
  disclosure: FooterDisclosure;
}) {
  const t = useT();
  const eventsRead = useContext(EventsRead);
  const attemptId = shownAttemptId(job, attemptNo);
  const { data, failed, loading, retry } = useAttemptTelemetry(job.id, attemptId, job.state);
  const reserved = variant === 'settled' && attemptId !== undefined;
  // Only the first read: a reload has the events of the last one on screen.
  const details = attemptNo === 0 && !eventsRead;
  const { phase } = useSkeleton(loading && reserved, `turn-figures:${job.id}:${attemptId}`);

  return (
    <>
      <TurnFooter
        job={data ? withTelemetry(job, attemptNo, data) : job}
        attemptNo={attemptNo}
        variant={variant}
        disclosure={disclosure}
        pending={reserved ? { usage: loading, details, drawn: phase === 'shown' } : undefined}
        failure={
          failed ? (
            <span role="status" className="text-secondary">
              {t('turnFooter.attemptUnavailable')}{' '}
              <button type="button" onClick={retry}>
                {t('common.retry')}
              </button>
            </span>
          ) : undefined
        }
      />
      {loading ? (
        <p role="status" className="sr-only">
          {t('turnFooter.loadingAttempt')}
        </p>
      ) : null}
    </>
  );
}
