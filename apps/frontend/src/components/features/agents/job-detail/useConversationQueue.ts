'use client';

import { useCallback, useEffect, useRef, useState } from 'react';

import type { ThreadMessageResultApi } from '@/lib/api/pendingMessages';
import type { ComposerDraftSnapshot, ComposerDraftStore } from '../composer/useComposerDraft';
import { usePendingMessages, type PendingQueue } from '../composer/usePendingMessages';
import { showTurn } from '@/components/features/agents/turnAddress';
import { isActiveJobState } from '../conversationJob';
import { hasLiveWork } from '@/components/features/agents/liveWork';
import type { AgentJob, AttachedFile } from '../types';
import type { OutgoingMessageView } from './OutgoingMessage';

/**
 * The conversation's waiting messages, with the page kept on its newest turn. The page follows the
 * output of a turn it asked for, or of one that follows the turn it was showing. Any other newer
 * turn a queue read reports moves the page there without moving the reader, so that the address
 * names the newest turn.
 */
export function useConversationQueue(job: AgentJob, followLatest: () => void): PendingQueue {
  const viewedJobId = job.id;
  const followTurn = useCallback(
    (jobId: string) => {
      showTurn(jobId, viewedJobId);
      followLatest();
    },
    [followLatest, viewedJobId],
  );
  // The turn shown before the page last moved: the conversation read can move the page before the
  // queue read that announces the turn.
  const shown = useRef({ jobId: viewedJobId, before: null as string | null });
  useEffect(() => {
    if (shown.current.jobId !== viewedJobId)
      shown.current = { jobId: viewedJobId, before: shown.current.jobId };
  }, [viewedJobId]);
  const queue = usePendingMessages({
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
  // A read can trail the page, so only a later turn number than the one shown is newer.
  const newerTurn =
    queue.latestJobId && (queue.latestTurnNo ?? 0) > job.turnNo ? queue.latestJobId : null;
  useEffect(() => {
    if (newerTurn) showTurn(newerTurn, viewedJobId);
  }, [newerTurn, viewedJobId]);
  return queue;
}

interface Outgoing extends OutgoingMessageView {
  /** The turn it started, once the server said so. */
  jobId?: string;
  turnNo?: number;
}

/** Whether the page shows the turn the message started, which draws the message itself. */
function arrived(job: AgentJob, outgoing: Outgoing | null): boolean {
  if (!outgoing?.jobId) return false;
  return (
    job.id === outgoing.jobId || (outgoing.turnNo !== undefined && job.turnNo >= outgoing.turnNo)
  );
}

/**
 * A follow-up that starts the conversation's next turn, shown at the end of the transcript from
 * Enter until the page shows that turn. The box is emptied at once and storage keeps its text
 * until the server answers (`ComposerDraftStore.hold`); a failed send puts it back. A message sent
 * while the conversation is busy, or while another waits here for its turn, goes to the queue above
 * the box instead.
 */
export function useOutgoingMessage({
  job,
  queue,
  draft,
  followLatest,
}: {
  job: AgentJob;
  queue: Pick<PendingQueue, 'messages' | 'latestJobState'>;
  draft: Pick<ComposerDraftStore, 'hold'>;
  followLatest: () => void;
}) {
  const [outgoing, setOutgoing] = useState<Outgoing | null>(null);
  const shownTurn = arrived(job, outgoing);
  useEffect(() => {
    if (shownTurn) setOutgoing(null);
  }, [shownTurn]);
  const waiting = shownTurn ? null : outgoing;

  /** The draft being sent, until it has gone or failed. */
  const begun = useRef<Outgoing | null>(null);
  // An earlier message still waiting for its turn to be read keeps its place.
  const settle = (next: Outgoing | null) => {
    const message = begun.current;
    setOutgoing((current) => (current === null || current === message ? next : current));
  };

  /** The draft is on its way, with `attachments`. */
  function begin(sent: ComposerDraftSnapshot, attachments: AttachedFile[]) {
    const message: Outgoing = { prompt: sent.value.trim(), attachments, sending: true };
    begun.current = message;
    // The queue read can be older than the turn a waiting message started.
    const startsTurn =
      !waiting &&
      !hasLiveWork(job) &&
      queue.messages.length === 0 &&
      !isActiveJobState(queue.latestJobState);
    if (!startsTurn) return;
    draft.hold(sent);
    setOutgoing(message);
    followLatest();
  }

  function went(result: ThreadMessageResultApi) {
    // A message the server queued is the queue's card now.
    const turn = result.pending ? null : result.job;
    settle(
      turn && begun.current
        ? { ...begun.current, sending: false, jobId: turn.id, turnNo: turn.turn_no }
        : null,
    );
  }

  return { shown: waiting, begin, went, failed: () => settle(null) };
}
