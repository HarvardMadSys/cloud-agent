'use client';

import { PUSH_FALLBACK_POLL_MS, QUESTION_BACKGROUND_POLL_MS } from '../pushedRecords';
import type { AgentJob } from '../types';
import { useNativeQuestions } from '../conversation/useNativeQuestions';

type ReviewJob = Pick<
  AgentJob,
  'id' | 'state' | 'threadId' | 'currentAttemptId' | 'cancelRequested'
>;

/**
 * Whether the run waits for an answer to a question, the only thing to review: agents run without
 * tool approvals.
 */
export function useSessionReview(job: ReviewJob): boolean {
  const active = job.state === 'running' && !job.cancelRequested;
  const questions = useNativeQuestions({
    threadId: job.threadId ?? '',
    jobId: job.id,
    attemptId: job.currentAttemptId,
    active,
    intervalMs: QUESTION_BACKGROUND_POLL_MS,
    pushedIntervalMs: PUSH_FALLBACK_POLL_MS,
  });
  return active && Boolean(questions.request);
}
