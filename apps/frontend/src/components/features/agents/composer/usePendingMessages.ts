import { useEffect, useMemo, useRef, useSyncExternalStore } from 'react';

import { onAgentSessionsChanged } from '@/lib/api/agentSessionEvents';
import type {
  PendingMessageApi,
  QueuePausedReason,
  ThreadMessageResultApi,
} from '@/lib/api/pendingMessages';
import { onRetryReads } from '@/lib/api/serverReach';

import { onAgentRecordsChanged, PUSH_FALLBACK_POLL_MS, useAgentPushLive } from '../pushedRecords';
import { isActiveJobState } from '../conversationJob';
import { onceRested } from '../taskOpening';
import type { SentTurn } from './stepQueue';
import { createThreadQueue, RESUMING, type QueueActionResult } from './threadQueue';

/**
 * How often a page with messages waiting reads the queue again, to learn that one became a turn.
 */
const PENDING_QUEUE_POLL_MS = 2000;

/**
 * How often a page with a live turn and nothing waiting reads it: only another tab can add a
 * message then.
 */
export const IDLE_QUEUE_POLL_MS = 5000;

export interface PendingQueue {
  /** Waiting messages, in the order they will be sent. */
  messages: PendingMessageApi[];
  /** Why the queue is not moving by itself; only the owner's continue clears it. */
  pausedReason: QueuePausedReason | null;
  /** True once the first read has answered. */
  loaded: boolean;
  /** A read failed; the last successfully read queue remains visible. */
  refreshError: string | null;
  /** The conversation's newest turn from the last successful queue read. */
  latestJobId: string | null;
  latestTurnNo: number | null;
  latestJobState: string | null;
  /** Messages with a write in flight, so their card can wait. */
  busyIds: ReadonlySet<string>;
  resuming: boolean;
  /** The live turn can take a waiting message before its next tool call. */
  canSendNow: boolean;
  /** Fold a send's answer in, so its card appears without waiting for a read. */
  apply: (result: ThreadMessageResultApi) => void;
  /** Stop the line at this message while it is rewritten. */
  hold: (message: PendingMessageApi) => Promise<QueueActionResult>;
  /** Put a held message back in line, unchanged. */
  release: (message: PendingMessageApi) => Promise<QueueActionResult>;
  /** Rewrite a message and put it back in line. */
  save: (message: PendingMessageApi, prompt: string) => Promise<QueueActionResult>;
  remove: (message: PendingMessageApi) => Promise<QueueActionResult>;
  /**
   * Hand a waiting message to the running turn. Not taken, it stays in line and the result says
   * why.
   */
  sendNow: (message: PendingMessageApi) => Promise<QueueActionResult>;
  resume: () => Promise<QueueActionResult>;
  refresh: () => Promise<void>;
}

/**
 * A conversation's waiting messages (`threadQueue.ts`), read again whenever they may have moved. A
 * message leaving the queue while the conversation's newest turn changes is reported through
 * ``onSent``: a turn ending sends it, on the server.
 */
export function usePendingMessages({
  threadId,
  active,
  onSent,
}: {
  threadId: string | null | undefined;
  /** A turn of this conversation is queued or running, so the queue can move. */
  active: boolean;
  onSent?: (jobId: string, how: Omit<SentTurn, 'jobId'>) => void;
}): PendingQueue {
  const onSentRef = useRef(onSent);
  onSentRef.current = onSent;
  // Another conversation's queue is not this one's.
  const store = useMemo(
    () => createThreadQueue(threadId, ({ jobId, ...how }) => onSentRef.current?.(jobId, how)),
    [threadId],
  );
  const queue = useSyncExternalStore(store.subscribe, store.current, store.current);
  const { refresh } = store;

  useEffect(() => {
    const leave = store.enter();
    const stopRetrying = onRetryReads(store.retryUnanswered);
    const stopOpening = threadId ? onceRested(() => void store.refresh()) : undefined;
    return () => {
      leave();
      stopRetrying();
      stopOpening?.();
    };
  }, [store, threadId]);

  const latestTurnActive = isActiveJobState(queue.latest.state);
  const waiting = queue.messages.length > 0 || queue.busy.size > 0;
  // While the owner's change stream flows, the clock is only a backstop.
  const pushLive = useAgentPushLive();
  const interval = !threadId
    ? null
    : waiting || active || latestTurnActive || !queue.loaded
      ? pushLive
        ? PUSH_FALLBACK_POLL_MS
        : waiting
          ? PENDING_QUEUE_POLL_MS
          : IDLE_QUEUE_POLL_MS
      : null;
  useEffect(() => {
    if (!threadId) return undefined;
    return onAgentRecordsChanged((change) => {
      if (
        change.resync ||
        change.queues.includes(threadId) ||
        change.threads.some(
          (thread) => thread.id === threadId && !change.activityOnly.includes(thread.id),
        ) ||
        change.jobs.some((job) => job.thread_id === threadId)
      )
        void refresh();
    });
  }, [refresh, threadId]);
  // A send answered after its page was left tells the page opened since. A new title moves nothing.
  useEffect(
    () =>
      onAgentSessionsChanged(({ threadIds, title, deleted }) => {
        if (threadId && threadIds.includes(threadId) && title === undefined && !deleted)
          void refresh();
      }),
    [refresh, threadId],
  );
  useEffect(() => {
    if (interval === null) return undefined;
    const timer = setInterval(store.tick, interval);
    return () => clearInterval(timer);
  }, [interval, store]);

  // A hidden tab's timer may have been frozen; coming back is a reason to read.
  useEffect(() => {
    const onVisible = () => {
      if (document.visibilityState === 'visible') void refresh();
    };
    document.addEventListener('visibilitychange', onVisible);
    return () => document.removeEventListener('visibilitychange', onVisible);
  }, [refresh]);

  // A turn starting or ending is when the queue moves. Not when the page opens: that has just read
  // it.
  const readActive = useRef(active);
  useEffect(() => {
    if (readActive.current === active) return;
    readActive.current = active;
    if (threadId) void refresh();
  }, [active, refresh, threadId]);

  return {
    messages: queue.messages,
    pausedReason: queue.paused,
    loaded: queue.loaded,
    refreshError: queue.error,
    latestJobId: queue.latest.jobId,
    latestTurnNo: queue.latest.turnNo,
    latestJobState: queue.latest.state,
    busyIds: queue.busy,
    resuming: queue.busy.has(RESUMING),
    // A turn still waiting for a host is given the message when it starts.
    canSendNow: queue.midTurnInput && latestTurnActive,
    apply: store.apply,
    hold: store.hold,
    release: store.release,
    save: store.save,
    remove: store.remove,
    sendNow: store.sendNow,
    resume: store.resume,
    refresh,
  };
}
