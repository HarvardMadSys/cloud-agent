'use client';

import { useEffect, useState } from 'react';

import { getAgentAttemptTelemetry, type AgentAttemptTelemetryApi } from '@/lib/api/agents';
import { onRetryReads, readAnswered, readFailed } from '@/lib/api/serverReach';

export interface AttemptTelemetryRead {
  /** The attempt's figures, once read. */
  data?: AgentAttemptTelemetryApi;
  /** The server answered that they could not be read. */
  failed: boolean;
  loading: boolean;
  retry: () => void;
}

/**
 * One attempt's own figures with its call and process rows, read again when the run changes
 * `state`. Nothing is read without an `attemptId`.
 */
export function useAttemptTelemetry(
  jobId: string,
  attemptId: number | undefined,
  state: string | undefined,
): AttemptTelemetryRead {
  const [retry, setRetry] = useState(0);
  const key = attemptId === undefined ? null : `${jobId}:${attemptId}:${state}:${retry}`;
  const [loaded, setLoaded] = useState<{
    key: string;
    data?: AgentAttemptTelemetryApi;
    failed?: boolean;
  } | null>(null);

  useEffect(() => {
    if (key === null || attemptId === undefined) return;
    const controller = new AbortController();
    let stopRetrying = () => {};
    getAgentAttemptTelemetry(jobId, attemptId, controller.signal)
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
  }, [key, jobId, attemptId]);

  // Matching the key during render prevents one frame of stale data when switching attempts.
  const result = loaded?.key === key ? loaded : null;
  return {
    data: result?.data,
    failed: result?.failed === true,
    loading: key !== null && !result,
    retry: () => setRetry((value) => value + 1),
  };
}
