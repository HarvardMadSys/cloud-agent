'use client';

import { useEffect, useState } from 'react';

import { getAgentAttemptTrajectory, type AgentAttemptTrajectoryApi } from '@/lib/api/agents';
import { onRetryReads, readAnswered, readFailed } from '@/lib/api/serverReach';
import type { Span } from '@/lib/trajectory/spans';

export interface AttemptTrajectoryRead {
  /** The newest figures read of this attempt, kept while they are read again. */
  data?: AgentAttemptTrajectoryApi;
  /** The server answered that they could not be read. */
  failed: boolean;
  loading: boolean;
  retry: () => void;
}

const KINDS: Span['kind'][] = ['attempt', 'tool', 'process'];

/** One attempt with its calls and processes, read again when the run changes `state`. */
export function useAttemptTrajectory(
  jobId: string,
  attemptId: number,
  state: string,
): AttemptTrajectoryRead {
  const [retry, setRetry] = useState(0);
  const attempt = `${jobId}:${attemptId}`;
  const key = `${attempt}:${state}:${retry}`;
  const [loaded, setLoaded] = useState<{
    attempt: string;
    key: string;
    data?: AgentAttemptTrajectoryApi;
    failed?: boolean;
  } | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    let stopRetrying = () => {};
    getAgentAttemptTrajectory(jobId, attemptId, KINDS, controller.signal)
      .then((data) => {
        readAnswered();
        if (data.attempt_id !== attemptId) throw new Error('Attempt identity mismatch');
        if (!controller.signal.aborted) setLoaded({ attempt, key, data });
      })
      .catch((cause: unknown) => {
        if (controller.signal.aborted) return;
        // Unanswered by the server: still loading, and read again when asked.
        if (readFailed(cause)) stopRetrying = onRetryReads(() => setRetry((value) => value + 1));
        else {
          setLoaded((held) => ({
            attempt,
            key,
            failed: true,
            data: held?.attempt === attempt ? held.data : undefined,
          }));
        }
      });
    return () => {
      controller.abort();
      stopRetrying();
    };
  }, [attempt, key, jobId, attemptId]);

  // Matched during render, which prevents one frame of stale data when switching attempts.
  const held = loaded?.attempt === attempt ? loaded : null;
  const result = held?.key === key ? held : null;
  return {
    data: held?.data,
    failed: result?.failed === true,
    loading: !result,
    retry: () => setRetry((value) => value + 1),
  };
}
