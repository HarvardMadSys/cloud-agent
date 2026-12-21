'use client';

import { createContext, useContext, useEffect, useMemo, type ReactNode } from 'react';
import { getAgentJob, getAgentJobThread } from '@/lib/api/agents';
import { createAgentReadScope, type AgentReadScope } from '@/lib/api/agentReadScope';
import {
  createQuestionClocks,
  createQuestionReadScope,
  type QuestionPushes,
  type QuestionReadScope,
} from '@/lib/api/questionReadScope';
import { listThreadQuestions } from '@/lib/api/questions';
import { onAgentSessionsChanged } from '@/lib/api/agentSessionEvents';
import {
  isAgentPushLive,
  onAgentPushLiveChanged,
  onAgentRecordsChanged,
  PUSH_FALLBACK_POLL_MS,
  type AgentRecordsChange,
} from './agentPush';
import { clearWorkspaceGitCache } from './workspace/workspaceGitCache';

/**
 * The change stream as the question clocks follow it. While it is live, the
 * host's question hints read each conversation at once, so a clock keeps only
 * the backstop every list keeps, unless a consumer needs more: the
 * conversation on screen (`QUESTION_PUSHED_POLL_MS`).
 */
const QUESTION_PUSHES: QuestionPushes = {
  live: isAgentPushLive,
  subscribe: onAgentPushLiveChanged,
  backstopMs: PUSH_FALLBACK_POLL_MS,
};

const AgentReadContext = createContext<AgentReadScope>({
  getAgentJob: (jobId) => getAgentJob(jobId),
  getAgentJobThread: (jobId, options) =>
    options ? getAgentJobThread(jobId, options) : getAgentJobThread(jobId),
  // Outside the provider there is no signed-in owner to hold snapshots for, so
  // the fallback keeps none: every read goes to the API.
  getUsage: () => undefined,
  setUsage: () => {},
  // Nor any read ahead of an opening.
  prefetch: () => {},
  invalidate: () => {},
});
const QuestionReadContext = createContext<QuestionReadScope>({
  listThreadQuestions: (threadId, signal) => listThreadQuestions(threadId, signal),
  invalidate: () => {},
  // Outside the provider there is no shell-wide clock to join either: each
  // consumer keeps its own.
  watch: (threadId, pace, read) => createQuestionClocks().watch(threadId, pace, read),
});

/**
 * The conversations whose question reads `change` can have made stale, or
 * `null` for all of them.
 *
 * Questions belong to a conversation's running turn, so only a change to one
 * of its turns, its deletion, or a gap in what the tab was told counts. A new
 * message moves the conversation, and that is no reason to cancel a read the
 * host has already answered.
 */
function staleQuestionThreads(change: AgentRecordsChange): string[] | null {
  if (change.resync) return null;
  const threads = change.threads.filter((thread) => thread.deleted).map((thread) => thread.id);
  for (const job of change.jobs) {
    if (job.thread_id) threads.push(job.thread_id);
    // A deleted job is sent without its conversation, so it cannot be placed.
    else if (job.deleted) return null;
  }
  return threads;
}

/** The sidebar and page join reads within this owner's mounted shell. */
export function AgentReadProvider({ userId, children }: { userId?: string; children: ReactNode }) {
  const reads = useMemo(
    () => ({ userId, scope: createAgentReadScope({ live: isAgentPushLive }) }),
    [userId],
  ).scope;
  const questions = useMemo(
    () => ({ userId, scope: createQuestionReadScope(QUESTION_PUSHES) }),
    [userId],
  ).scope;

  useEffect(() => {
    const sessions = onAgentSessionsChanged((change) => {
      reads.invalidate();
      for (const threadId of change.threadIds) questions.invalidate(threadId);
    });
    const records = onAgentRecordsChanged((change) => {
      if (change.resync || change.jobs.length > 0 || change.threads.length > 0) {
        reads.invalidate();
      }
      const threads = staleQuestionThreads(change);
      // A gap may have lost a question hint, and the clocks are only a slow
      // backstop while pushes flow: read every watched conversation again, as
      // every list does after one.
      if (threads === null) questions.invalidate(undefined, change.resync);
      else for (const threadId of new Set(threads)) questions.invalidate(threadId);
      for (const threadId of change.questionThreads) questions.invalidate(threadId, true);
    });
    return () => {
      sessions();
      records();
      reads.invalidate();
      questions.invalidate();
      clearWorkspaceGitCache();
    };
  }, [reads, questions]);

  return (
    <AgentReadContext.Provider value={reads}>
      <QuestionReadContext.Provider value={questions}>{children}</QuestionReadContext.Provider>
    </AgentReadContext.Provider>
  );
}

export function useAgentReads(): AgentReadScope {
  return useContext(AgentReadContext);
}

export function useQuestionReads(): QuestionReadScope {
  return useContext(QuestionReadContext);
}
