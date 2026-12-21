'use client';

import { useEffect, useState } from 'react';

import { useT } from '@/components/providers';
import { getAgentAttemptTelemetry, type AgentAttemptTelemetryApi } from '@/lib/api/agents';
import { onRetryReads, readAnswered, readFailed } from '@/lib/api/serverReach';

import { toAttemptTelemetry } from '../adapt/resources';
import { TurnFooter, type TurnFooterVariant } from './TurnFooter';
import type { FooterDisclosure } from './useFooterDisclosure';
import type { AgentJob } from '../types';

/** Load only the selected retry's heavy tool/process rows, not every retry on each poll. */
export function AttemptTurnFooter({
  job,
  attemptNo,
  variant = 'settled',
  disclosure,
}: {
  job: AgentJob;
  attemptNo: number;
  /** Whether the shown attempt is still running, and who says so (see `TurnFooter`). */
  variant?: TurnFooterVariant;
  /** What the reader opened in it, kept by a parent it moves under. */
  disclosure?: FooterDisclosure;
}) {
  const t = useT();
  const attemptId = job.attempts.find((attempt) => attempt.no === attemptNo)?.id;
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

  // Matching the key during render also prevents one frame of stale data when
  // switching attempts, before the old effect's cleanup has run.
  const result = loaded?.key === key ? loaded : null;
  const data = result?.data;
  let selectedJob = job;
  if (data) {
    selectedJob = {
      ...job,
      attempts: job.attempts.map((attempt) =>
        attempt.id === attemptId ? { ...attempt, telemetry: toAttemptTelemetry(data) } : attempt,
      ),
    };
  }

  return (
    <>
      <TurnFooter
        job={selectedJob}
        attemptNo={attemptNo}
        variant={variant}
        disclosure={disclosure}
      />
      {enabled && !result ? (
        <p role="status" className="text-xs text-zinc-500 dark:text-zinc-400">
          {t('turnFooter.loadingAttempt')}
        </p>
      ) : null}
      {result?.failed ? (
        <p role="status" className="text-xs text-zinc-500 dark:text-zinc-400">
          {t('turnFooter.attemptUnavailable')}{' '}
          <button type="button" onClick={() => setRetry((value) => value + 1)}>
            {t('common.retry')}
          </button>
        </p>
      ) : null}
    </>
  );
}
