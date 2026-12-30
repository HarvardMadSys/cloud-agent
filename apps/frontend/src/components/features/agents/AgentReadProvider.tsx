'use client';

import { createContext, useContext, useEffect, useMemo, type ReactNode } from 'react';
import { getAgentJob, getAgentJobThread, readTrajectoryPage } from '@/lib/api/agents';
import { createAgentReadScope, type AgentReadScope } from '@/lib/api/agentReadScope';
import { createShownTasks, type ShownTasks } from '@/lib/api/shownTasks';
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
} from './pushedRecords';
import { createJobUsageReads, UNKEPT_JOB_USAGE, type JobUsageReads } from './jobUsageReads';
import { clearWorkspaceGitCache } from './workspace/workspaceGitCache';

/** The change stream as the question clocks follow it. */
const QUESTION_PUSHES: QuestionPushes = {
  live: isAgentPushLive,
  subscribe: onAgentPushLiveChanged,
  backstopMs: PUSH_FALLBACK_POLL_MS,
};

/** Outside the provider there is no signed-in owner to hold anything for, so nothing is kept. */
const NO_SHOWN_TASKS: ShownTasks = {
  ...createShownTasks(),
  keep: () => {},
  keepAhead: () => {},
};

const AgentReadContext = createContext<AgentReadScope>({
  getAgentJob: (jobId) => getAgentJob(jobId),
  getAgentJobThread: (jobId, options) =>
    options ? getAgentJobThread(jobId, options) : getAgentJobThread(jobId),
  shownTasks: NO_SHOWN_TASKS,
  prefetch: () => {},
  readTrajectoryPage: (jobId, options) => readTrajectoryPage(jobId, options),
  invalidate: () => {},
});
const QuestionReadContext = createContext<QuestionReadScope>({
  listThreadQuestions: (threadId, signal) => listThreadQuestions(threadId, signal),
  invalidate: () => {},
  watch: (threadId, pace, read) => createQuestionClocks().watch(threadId, pace, read),
});
const JobUsageContext = createContext<JobUsageReads>(UNKEPT_JOB_USAGE);

/**
 * The conversations whose question reads `change` can have made stale, or `null` for all of them.
 * Questions belong to a conversation's running turn, so only a change to one of its turns, its
 * deletion, or a gap in the pushes counts.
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

/**
 * Tells the kept tasks what was pushed. A turn's own progress leaves them as they are: a page shows
 * it over the kept row (`overlayPushed`) and reads the task again. A resync may have missed a
 * deletion; that read then answers that the task is gone.
 */
function updateShownTasks(shownTasks: ShownTasks, change: AgentRecordsChange): void {
  for (const thread of change.threads) {
    shownTasks.changed(thread.id, {
      deleted: thread.deleted || Boolean(thread.deleted_at),
      archived: thread.archived_at === undefined ? undefined : thread.archived_at !== null,
      title: thread.title,
    });
  }
  for (const job of change.jobs) if (job.deleted) shownTasks.deletedJob(job.id);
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
  const usage = useMemo(() => ({ userId, scope: createJobUsageReads() }), [userId]).scope;
  useEffect(() => usage.end, [usage]);

  useEffect(() => {
    const sessions = onAgentSessionsChanged((change) => {
      reads.invalidate();
      for (const threadId of change.threadIds) {
        reads.shownTasks.changed(threadId, change);
        questions.invalidate(threadId);
      }
    });
    const records = onAgentRecordsChanged((change) => {
      if (change.resync || change.jobs.length > 0 || change.threads.length > 0) {
        reads.invalidate();
        updateShownTasks(reads.shownTasks, change);
      }
      const threads = staleQuestionThreads(change);
      // A gap may have lost a question hint: read every watched conversation again.
      if (threads === null) questions.invalidate(undefined, change.resync);
      else for (const threadId of new Set(threads)) questions.invalidate(threadId);
      for (const threadId of change.questionThreads) questions.invalidate(threadId, true);
    });
    return () => {
      sessions();
      records();
      reads.invalidate();
      reads.shownTasks.clear();
      questions.invalidate();
      clearWorkspaceGitCache();
    };
  }, [reads, questions]);

  return (
    <AgentReadContext.Provider value={reads}>
      <QuestionReadContext.Provider value={questions}>
        <JobUsageContext.Provider value={usage}>{children}</JobUsageContext.Provider>
      </QuestionReadContext.Provider>
    </AgentReadContext.Provider>
  );
}

export function useAgentReads(): AgentReadScope {
  return useContext(AgentReadContext);
}

export function useQuestionReads(): QuestionReadScope {
  return useContext(QuestionReadContext);
}

/** A turn's usage, kept for this owner's shell (`jobUsageReads.ts`). */
export function useJobUsageReads(): JobUsageReads {
  return useContext(JobUsageContext);
}
