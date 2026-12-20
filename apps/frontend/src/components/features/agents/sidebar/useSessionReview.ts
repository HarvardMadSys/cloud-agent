'use client';

import { PUSH_FALLBACK_POLL_MS } from '../agentPush';
import type { AgentJob } from '../types';
import {
  QUESTION_BACKGROUND_POLL_MS,
  useNativeQuestions,
} from '../conversation/useNativeQuestions';

/** Agents run without tool approvals, so a question is the only thing to review. */
export type SessionReview = 'question';

type ReviewJob = Pick<
  AgentJob,
  'id' | 'state' | 'threadId' | 'currentAttemptId' | 'cancelRequested'
>;

/** A live question is independent of both the run outcome and unread results. */
export function useSessionReview(job: ReviewJob): SessionReview | null {
  const active = job.state === 'running' && !job.cancelRequested;
  // A row marks a question on the slower clock, and on the backstop while
  // pushes flow; the conversation on screen reads faster, and the row shares
  // those reads.
  const questions = useNativeQuestions({
    threadId: job.threadId ?? '',
    jobId: job.id,
    attemptId: job.currentAttemptId,
    active,
    intervalMs: QUESTION_BACKGROUND_POLL_MS,
    pushedIntervalMs: PUSH_FALLBACK_POLL_MS,
  });
  if (!active) return null;
  return questions.request ? 'question' : null;
}
