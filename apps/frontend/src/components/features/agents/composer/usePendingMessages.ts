import { useCallback, useEffect, useRef, useState } from 'react';

import { deleteAttachment } from '@/lib/api/attachments';
import {
  conflictCurrent,
  deletePendingMessage,
  editPendingMessage,
  getThreadQueue,
  resumeThreadQueue,
  sendPendingMessageNow,
  type PendingMessageApi,
  type QueuePausedReason,
  type ThreadMessageResultApi,
  type ThreadQueueApi,
} from '@/lib/api/pendingMessages';
import { onRetryReads, readAnswered, readFailed } from '@/lib/api/serverReach';
import { APIError, getErrorMessage } from '@/lib/utils/errors';
import { useMountedRef } from '@/lib/useMountedRef';

import { onAgentRecordsChanged, PUSH_FALLBACK_POLL_MS, useAgentPushLive } from '../agentPush';
import { isActiveJobState } from '../conversationJob';
import { onceRested } from '../taskOpening';
import { UNANSWERED_READ_MS } from '../unansweredRead';

/**
 * How often a page with messages waiting reads the queue again, to learn that one became a turn.
 */
const PENDING_QUEUE_POLL_MS = 2000;

/**
 * How often a page with a live turn and nothing waiting reads it: only another tab can add a
 * message then.
 */
export const IDLE_QUEUE_POLL_MS = 5000;

type QueueActionResult =
  | { ok: true; result: ThreadMessageResultApi }
  | { ok: false; code: string; error: string; current: PendingMessageApi | null };

/**
 * How a message came to be a turn, for the page deciding whether to follow it. ``requested`` is a
 * turn this page's own action started. Otherwise the page learned it from a read, and ``after`` is
 * the turn that was newest before it, so the page follows only a reader who was at the
 * conversation's tip.
 */
interface SentTurn {
  requested: boolean;
  after: string | null;
}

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

function failure(cause: unknown): Extract<QueueActionResult, { ok: false }> {
  return {
    ok: false,
    code: cause instanceof APIError ? cause.code : 'unknown_error',
    error: getErrorMessage(cause),
    current: conflictCurrent(cause),
  };
}

function upsert(messages: PendingMessageApi[], message: PendingMessageApi): PendingMessageApi[] {
  const index = messages.findIndex((row) => row.id === message.id);
  const next =
    index < 0 ? [...messages, message] : messages.map((row, at) => (at === index ? message : row));
  return next.sort((a, b) => a.position - b.position);
}

/**
 * A conversation's waiting messages. A slow read never overwrites a newer one: reads are numbered.
 * A conflict is never retried: the refusal carries the message as it is now, which the card shows.
 * A message leaving the queue while the conversation's newest turn changes is reported through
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
  onSent?: (jobId: string, how: SentTurn) => void;
}): PendingQueue {
  const [messages, setMessages] = useState<PendingMessageApi[]>([]);
  const [pausedReason, setPausedReason] = useState<QueuePausedReason | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [refreshError, setRefreshError] = useState<string | null>(null);
  const [latestJobId, setLatestJobId] = useState<string | null>(null);
  const [latestTurnNo, setLatestTurnNo] = useState<number | null>(null);
  const [latestJobState, setLatestJobState] = useState<string | null>(null);
  const [busyIds, setBusyIds] = useState<ReadonlySet<string>>(() => new Set<string>());
  const [resuming, setResuming] = useState(false);
  const [canSendNow, setCanSendNow] = useState(false);

  const threadRef = useRef(threadId);
  const readSeq = useRef(0);
  const appliedSeq = useRef(0);
  /** The newest read, until it is answered; aborting it drops its answer. */
  const reading = useRef<{ controller: AbortController; at: number } | null>(null);
  /** The last snapshot applied from a read, for noticing a message that became a turn. */
  const snapshot = useRef<{ ids: Set<string>; latestJobId: string | null } | null>(null);
  /** Messages this page removed itself, which did not become turns. */
  const removedHere = useRef(new Set<string>());
  /** Turns already reported, so a send and the read after it report once. */
  const announced = useRef(new Set<string>());
  const onSentRef = useRef(onSent);
  onSentRef.current = onSent;
  const announce = useCallback((jobId: string, how: SentTurn) => {
    if (announced.current.has(jobId)) return;
    announced.current.add(jobId);
    onSentRef.current?.(jobId, how);
  }, []);

  const mounted = useMountedRef();

  const applyRead = useCallback(
    (queue: ThreadQueueApi, seq: number) => {
      if (queue.thread_id !== threadRef.current) return;
      if (seq < appliedSeq.current) return;
      appliedSeq.current = seq;
      const ids = new Set(queue.pending_messages.map((row) => row.id));
      const previous = snapshot.current;
      snapshot.current = { ids, latestJobId: queue.latest_job_id };
      setMessages([...queue.pending_messages].sort((a, b) => a.position - b.position));
      setPausedReason(queue.queue_paused_reason ?? null);
      setLatestJobId(queue.latest_job_id);
      setLatestTurnNo(queue.latest_turn_no);
      setLatestJobState(queue.latest_job_state);
      // A turn still waiting for a host is given the message when it starts.
      setCanSendNow(
        queue.mid_turn_input_supported === true && isActiveJobState(queue.latest_job_state),
      );
      setLoaded(true);
      setRefreshError(null);
      if (
        previous &&
        queue.latest_job_id &&
        queue.latest_job_id !== previous.latestJobId &&
        [...previous.ids].some((id) => !ids.has(id) && !removedHere.current.has(id))
      ) {
        announce(queue.latest_job_id, { requested: false, after: previous.latestJobId });
      }
    },
    [announce],
  );

  // The newest read of this conversation went unanswered, and reads again when `serverReach.ts`
  // asks. An older read that ends later does not decide it.
  const unanswered = useRef(false);
  // Only the clock's reads take the signal, since only they can be lost again and again.
  const read = useCallback(
    async (byClock: boolean) => {
      const target = threadRef.current;
      if (!target || document.visibilityState === 'hidden') return;
      const seq = ++readSeq.current;
      const started = { controller: new AbortController(), at: Date.now() };
      const { signal } = started.controller;
      reading.current = started;
      const newest = () => seq === readSeq.current && target === threadRef.current;
      try {
        const queue = await (byClock ? getThreadQueue(target, signal) : getThreadQueue(target));
        if (signal.aborted) return;
        readAnswered();
        if (newest()) unanswered.current = false;
        if (mounted.current) applyRead(queue, seq);
      } catch (cause) {
        if (signal.aborted) return;
        // A failed read keeps what is on screen. One the server did not answer shows no notice
        // here: the shell says it is reconnecting.
        const quiet = readFailed(cause);
        if (newest()) unanswered.current = quiet;
        if (quiet) return;
        if (mounted.current && target === threadRef.current && seq >= appliedSeq.current)
          setRefreshError(getErrorMessage(cause));
      } finally {
        if (reading.current === started) reading.current = null;
      }
    },
    [applyRead, mounted],
  );
  const refresh = useCallback(() => read(false), [read]);
  useEffect(
    () =>
      onRetryReads(() => {
        if (unanswered.current) void refresh();
      }),
    [refresh],
  );

  // Another conversation's queue is not this one's.
  useEffect(() => {
    threadRef.current = threadId;
    reading.current = null;
    snapshot.current = null;
    removedHere.current = new Set();
    announced.current = new Set();
    readSeq.current += 1;
    appliedSeq.current = readSeq.current;
    unanswered.current = false;
    setMessages([]);
    setPausedReason(null);
    setCanSendNow(false);
    setLoaded(false);
    setRefreshError(null);
    setLatestJobId(null);
    setLatestTurnNo(null);
    setLatestJobState(null);
    setBusyIds(new Set<string>());
    return threadId ? onceRested(() => void refresh()) : undefined;
  }, [refresh, threadId]);

  const [inFlight, setInFlight] = useState(0);
  const waiting = messages.length > 0 || inFlight > 0;
  // While the owner's change stream flows, the clock is only a backstop.
  const pushLive = useAgentPushLive();
  const latestTurnActive = isActiveJobState(latestJobState);
  const interval = !threadId
    ? null
    : waiting || active || latestTurnActive || !loaded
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
  useEffect(() => {
    if (interval === null) return undefined;
    // Only the clock waits for a slow answer: every other reason to read is news it may predate.
    // One that may never come it gives up.
    const timer = setInterval(() => {
      if (document.visibilityState === 'hidden') return;
      const slow = reading.current;
      if (slow && Date.now() - slow.at < UNANSWERED_READ_MS) return;
      slow?.controller.abort();
      void read(true);
    }, interval);
    return () => clearInterval(timer);
  }, [interval, read]);

  // A hidden tab's timer may have been frozen; coming back is a reason to read.
  useEffect(() => {
    const onVisible = () => {
      if (document.visibilityState === 'visible') void refresh();
    };
    document.addEventListener('visibilitychange', onVisible);
    return () => document.removeEventListener('visibilitychange', onVisible);
  }, [refresh]);

  // A turn starting or ending is when the queue moves. Not when the page opens: the reset above has
  // just read it.
  const readActive = useRef(active);
  useEffect(() => {
    if (readActive.current === active) return;
    readActive.current = active;
    if (threadId) void refresh();
  }, [active, refresh, threadId]);

  const apply = useCallback(
    (result: ThreadMessageResultApi) => {
      // Newer than any read already in flight: those were asked before this write happened.
      appliedSeq.current = ++readSeq.current;
      if (result.pending) {
        const pending = result.pending;
        setMessages((current) => upsert(current, pending));
        // The turn in front of it can end before any read sees it here, and the read that finds it
        // gone must still know it was one that could be sent.
        snapshot.current = {
          ids: new Set([...(snapshot.current?.ids ?? []), pending.id]),
          latestJobId: snapshot.current?.latestJobId ?? null,
        };
      }
      setPausedReason(result.queue_paused_reason ?? null);
      if (result.job) {
        announce(result.job.id, { requested: true, after: snapshot.current?.latestJobId ?? null });
      }
    },
    [announce],
  );

  const track = useCallback((id: string, busy: boolean) => {
    setBusyIds((current) => {
      if (busy === current.has(id)) return current;
      const next = new Set(current);
      if (busy) next.add(id);
      else next.delete(id);
      return next;
    });
  }, []);

  const mutate = useCallback(
    async (
      message: PendingMessageApi,
      send: () => Promise<ThreadMessageResultApi>,
      {
        removing = false,
        optimistic,
      }: { removing?: boolean; optimistic?: Partial<PendingMessageApi> } = {},
    ): Promise<QueueActionResult> => {
      track(message.id, true);
      setInFlight((count) => count + 1);
      if (optimistic) {
        setMessages((current) =>
          current.map((row) => (row.id === message.id ? { ...row, ...optimistic } : row)),
        );
      }
      try {
        const result = await send();
        if (!mounted.current) return { ok: true, result };
        apply(result);
        if (removing) removedHere.current.add(message.id);
        // Withdrawn, or sent at once: a turn now, not a card.
        if (removing || !result.pending) {
          setMessages((current) => current.filter((row) => row.id !== message.id));
        }
        void refresh();
        return { ok: true, result };
      } catch (cause) {
        const refused = failure(cause);
        if (mounted.current) {
          const current = refused.current;
          if (current) {
            // What won the race is what the card shows now.
            appliedSeq.current = ++readSeq.current;
            setMessages((rows) => upsert(rows, current));
          }
          void refresh();
        }
        return refused;
      } finally {
        if (mounted.current) {
          track(message.id, false);
          setInFlight((count) => Math.max(0, count - 1));
        }
      }
    },
    [apply, mounted, refresh, track],
  );

  const edit = useCallback(
    (message: PendingMessageApi, change: { state: 'held' | 'queued'; prompt?: string }) =>
      mutate(message, () =>
        editPendingMessage(String(threadRef.current), message.id, message.revision, change),
      ),
    [mutate],
  );
  const hold = useCallback(
    (message: PendingMessageApi) => edit(message, { state: 'held' }),
    [edit],
  );
  const release = useCallback(
    (message: PendingMessageApi) => edit(message, { state: 'queued' }),
    [edit],
  );
  const save = useCallback(
    (message: PendingMessageApi, prompt: string) => edit(message, { prompt, state: 'queued' }),
    [edit],
  );
  const remove = useCallback(
    (message: PendingMessageApi) =>
      mutate(
        message,
        async () => {
          const result = await deletePendingMessage(
            String(threadRef.current),
            message.id,
            message.revision,
          );
          // No page offers its files again. Kept, they would use up the room for new ones until the
          // control plane collects them.
          for (const { id } of message.attachments ?? [])
            void deleteAttachment(id, { keepalive: true }).catch(() => {});
          return result;
        },
        { removing: true },
      ),
    [mutate],
  );
  const sendNow = useCallback(
    (message: PendingMessageApi) =>
      mutate(
        message,
        () => sendPendingMessageNow(String(threadRef.current), message.id, message.revision),
        { optimistic: { state: 'sending' } },
      ),
    [mutate],
  );
  const resume = useCallback(async (): Promise<QueueActionResult> => {
    setResuming(true);
    setInFlight((count) => count + 1);
    try {
      const result = await resumeThreadQueue(String(threadRef.current));
      if (mounted.current) {
        apply(result);
        void refresh();
      }
      return { ok: true, result };
    } catch (cause) {
      if (mounted.current) void refresh();
      return failure(cause);
    } finally {
      if (mounted.current) {
        setResuming(false);
        setInFlight((count) => Math.max(0, count - 1));
      }
    }
  }, [apply, mounted, refresh]);

  return {
    messages,
    pausedReason,
    loaded,
    refreshError,
    latestJobId,
    latestTurnNo,
    latestJobState,
    busyIds,
    resuming,
    canSendNow,
    apply,
    hold,
    release,
    save,
    remove,
    sendNow,
    resume,
    refresh,
  };
}
