'use client';

import { useCallback, useEffect, useRef } from 'react';

import { usePendingMessages, type PendingQueue } from '../composer/usePendingMessages';
import { showTurn } from '../conversation/turnAddress';
import { hasLiveWork } from '../goal/liveWork';
import type { AgentJob } from '../types';

/**
 * The conversation's waiting messages, with the page kept on its newest turn.
 *
 * A message becomes a turn on the server when the turn in front of it ends.
 * The page follows a turn it asked for, or one that follows the turn it was
 * showing, and then follows that turn's output: the reader asked for it.
 *
 * Any other newer turn a queue read reports moves the page there too, without
 * moving the reader: a goal's next round, a message sent from another tab, or a
 * send whose answer this page never applied. Otherwise the address would keep
 * naming a turn the conversation has moved past, and a reload of it would open
 * that turn instead of the newest.
 */
export function useConversationQueue(job: AgentJob, followLatest: () => void): PendingQueue {
  const followTurn = useCallback(
    (jobId: string) => {
      showTurn(jobId);
      followLatest();
    },
    [followLatest],
  );
  const viewedJobId = job.id;
  // The turn shown before the page last moved. The conversation read can move
  // the page to a new turn before the queue read that announces it.
  const shown = useRef({ jobId: viewedJobId, before: null as string | null });
  useEffect(() => {
    if (shown.current.jobId !== viewedJobId)
      shown.current = { jobId: viewedJobId, before: shown.current.jobId };
  }, [viewedJobId]);
  const queue = usePendingMessages({
    // The queue this page writes to is the one it reads.
    threadId: job.threadId,
    active: hasLiveWork(job),
    onSent: (jobId, how) => {
      const alreadyThere = jobId === viewedJobId;
      const followed = alreadyThere ? shown.current.before : viewedJobId;
      if (!how.requested && (followed === null || how.after !== followed)) return;
      if (alreadyThere) followLatest();
      else followTurn(jobId);
    },
  });
  // A read can trail the page: its own send moved it to a turn the last read
  // had not seen yet. Only a later turn number than the one shown is newer.
  const newerTurn =
    queue.latestJobId && (queue.latestTurnNo ?? 0) > job.turnNo ? queue.latestJobId : null;
  useEffect(() => {
    if (newerTurn) showTurn(newerTurn);
  }, [newerTurn]);
  return queue;
}
