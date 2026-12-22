'use client';

import { useContext, useEffect, useState } from 'react';

import { useT } from '@/components/providers';
import { getAgentAttemptTelemetry, type AgentAttemptTelemetryApi } from '@/lib/api/agents';
import { onRetryReads, readAnswered, readFailed } from '@/lib/api/serverReach';
import { useSkeleton } from '@/lib/useSkeleton';

import { toAttemptTelemetry } from '../adapt/resources';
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
  const enabled = attemptId !== undefined;
  const [retry, setRetry] = useState(0);
  const key = enabled ? `${job.id}:${attemptId}:${job.state}:${retry}` : null;
  const [loaded, setLoaded] = useState<{
    key: string;
    data?: AgentAttemptTelemetryApi;
    failed?: boolean;
  } | null>(null);

  useEffect(() => {
    if (key === null || attemptId === undefined) return;
    const controller = new AbortController();
    let stopRetrying = () => {};
    getAgentAttemptTelemetry(job.id, attemptId, controller.signal)
      .then((data) => {
        readAnswered();
        if (data.attempt_id !== attemptId) throw new Error('Attempt identity mismatch');
        if (!controller.signal.aborted) setLoaded({ key, data });
      })
      .catch((cause: unknown) => {
        if (controller.signal.aborted) return;
        // Unanswered by the server: still loading, and read again when asked.
        if (readFailed(cause)) stopRetrying = onRetryReads(() => setRetry((value) => value + 1));
        else setLoaded({ key, failed: true });
      });
    return () => {
      controller.abort();
      stopRetrying();
    };
  }, [key, job.id, attemptId]);

  // Matching the key during render prevents one frame of stale data when switching attempts.
  const result = loaded?.key === key ? loaded : null;
  const loading = enabled && !result;
  const reserved = variant === 'settled' && enabled;
  // Only the first read: a reload has the events of the last one on screen.
  const details = attemptNo === 0 && !eventsRead;
  const { phase } = useSkeleton(loading && reserved, `turn-figures:${job.id}:${attemptId}`);

  return (
    <>
      <TurnFooter
        job={result?.data ? withTelemetry(job, attemptNo, result.data) : job}
        attemptNo={attemptNo}
        variant={variant}
        disclosure={disclosure}
        pending={reserved ? { usage: loading, details, drawn: phase === 'shown' } : undefined}
        failure={
          result?.failed ? (
            <span role="status" className="text-secondary">
              {t('turnFooter.attemptUnavailable')}{' '}
              <button type="button" onClick={() => setRetry((value) => value + 1)}>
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
