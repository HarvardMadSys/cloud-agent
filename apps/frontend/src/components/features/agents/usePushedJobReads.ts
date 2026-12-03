'use client';

import { useEffect, type Dispatch, type MutableRefObject, type SetStateAction } from 'react';

import { getAgentJob, type AgentJobApi } from '@/lib/api/agents';

import { onAgentRecordsChanged, overlayPushed } from './agentPush';

/**
 * Follow a job's conversation on the owner's change stream.
 *
 * The stream reports this conversation's title, and any turn of it changing.
 * What it sends is patched in at once; the turn's own row is then read for the
 * fields a push does not carry (detail, goal, attempt). A stored answer only
 * moves the conversation's activity time, and is not read for.
 *
 * Nothing else this view shows changes that way. A goal write moves the
 * activity time too, but also the goal's revision, which the push carries.
 * The rounds a goal has used change only when one of its turns is claimed or
 * handed back, and each is pushed as a change to that turn.
 */
export function usePushedJobReads({
  active,
  jobId,
  api,
  setApi,
  applyRow,
  generation,
}: {
  active: boolean;
  jobId: string;
  api: AgentJobApi | null;
  setApi: Dispatch<SetStateAction<AgentJobApi | null>>;
  applyRow: (latest: AgentJobApi) => void;
  /** Moves on each reload of the job. */
  generation: MutableRefObject<number>;
}): void {
  const threadId = api?.id === jobId ? api.thread_id : undefined;
  useEffect(() => {
    if (!active || !jobId) return undefined;
    let cancelled = false;
    let latestRead = 0;
    const unsubscribe = onAgentRecordsChanged((change) => {
      const touched =
        change.resync ||
        change.jobs.some(
          (job) => job.id === jobId || (threadId !== undefined && job.thread_id === threadId),
        ) ||
        change.threads.some(
          (thread) => thread.id === threadId && !change.activityOnly.includes(thread.id),
        );
      if (!touched) return;
      setApi((current) => (current?.id === jobId ? overlayPushed(current) : current));
      const read = ++latestRead;
      // A reload that starts while this read is out reads the row again, and
      // may already have ended the turn: this older answer must not reopen it.
      const version = generation.current;
      void getAgentJob(jobId)
        .then((latest) => {
          if (cancelled || read !== latestRead || generation.current !== version) return;
          applyRow(latest);
        })
        .catch(() => {
          // The next change, or the job view's fallback clock, reads it again.
        });
    });
    return () => {
      cancelled = true;
      unsubscribe();
    };
  }, [active, applyRow, generation, jobId, setApi, threadId]);
}
