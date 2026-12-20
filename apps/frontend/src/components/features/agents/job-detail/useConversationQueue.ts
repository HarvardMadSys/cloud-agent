'use client';

import { useCallback, useEffect, useRef, useState } from 'react';

import type { ThreadMessageResultApi } from '@/lib/api/pendingMessages';
import type { ComposerDraftSnapshot, ComposerDraftStore } from '../composer/useComposerDraft';
import { usePendingMessages, type PendingQueue } from '../composer/usePendingMessages';
import { showTurn } from '../conversation/turnAddress';
import { isActiveConversationState } from '../conversationJob';
import { hasLiveWork } from '../goal/liveWork';
import type { AgentJob } from '../types';
import type { OutgoingMessageView } from './OutgoingMessage';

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
 * A follow-up that starts the conversation's next turn, shown at the end of the
 * transcript from Enter until the page shows that turn.
 *
 * The page draws a turn once it has read the turn and its conversation, a
 * moment after the server has answered. Until then this is the message on
 * screen: marked as sending while the request is out, then as sent. The box
 * is emptied at once and storage keeps its text until the server answers
 * (`ComposerDraftStore.hold`); a failed send puts the text back in the box,
 * so the message is never on screen twice.
 *
 * A message sent while the conversation is busy goes to the queue above the
 * box, whose card shows it once the server has it; the box keeps it until
 * then. If the server started a turn with it after all, it shows here as sent.
 */
export function useOutgoingMessage({
  job,
  queue,
  draft,
  followLatest,
}: {
  job: AgentJob;
  queue: Pick<PendingQueue, 'messages' | 'latestJobState'>;
  draft: Pick<ComposerDraftStore, 'hold' | 'acknowledge' | 'restore'>;
  followLatest: () => void;
}) {
  const [outgoing, setOutgoing] = useState<Outgoing | null>(null);
  const shownTurn = arrived(job, outgoing);
  useEffect(() => {
    if (shownTurn) setOutgoing(null);
  }, [shownTurn]);

  /** `request` sends `sent`; its answer or failure is returned as it came. */
  async function send(sent: ComposerDraftSnapshot, request: Promise<ThreadMessageResultApi>) {
    const prompt = sent.value.trim();
    const startsTurn =
      !hasLiveWork(job) &&
      queue.messages.length === 0 &&
      !isActiveConversationState(queue.latestJobState);
    if (startsTurn) {
      draft.hold(sent);
      setOutgoing({ prompt, sending: true });
      followLatest();
    }
    try {
      const result = await request;
      draft.acknowledge(sent);
      // A message the server queued is the queue's card now.
      const turn = result.pending ? null : result.job;
      setOutgoing(turn ? { prompt, sending: false, jobId: turn.id, turnNo: turn.turn_no } : null);
      return result;
    } catch (cause) {
      draft.restore(sent);
      setOutgoing(null);
      throw cause;
    }
  }
  return { shown: shownTurn ? null : outgoing, send };
}
