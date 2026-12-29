import { deleteAttachment } from '@/lib/api/attachments';
import {
  conflictCurrent,
  deletePendingMessage,
  editPendingMessage,
  getThreadQueue,
  resumeThreadQueue,
  sendPendingMessageNow,
  type PendingMessageApi,
  type ThreadMessageResultApi,
} from '@/lib/api/pendingMessages';
import { readAnswered, readFailed } from '@/lib/api/serverReach';
import { APIError, getErrorMessage } from '@/lib/utils/errors';

import { UNANSWERED_READ_MS } from '../unansweredRead';
import { EMPTY_QUEUE, stepQueue, type Queue, type QueueEvent, type SentTurn } from './stepQueue';

export type QueueActionResult =
  | { ok: true; result: ThreadMessageResultApi }
  | { ok: false; code: string; error: string; current: PendingMessageApi | null };

/** What `Queue.busy` names while the owner's continue is out. */
export const RESUMING = 'resuming';

function failure(cause: unknown): Extract<QueueActionResult, { ok: false }> {
  return {
    ok: false,
    code: cause instanceof APIError ? cause.code : 'unknown_error',
    error: getErrorMessage(cause),
    current: conflictCurrent(cause),
  };
}

/**
 * One conversation's queue for one page: its reads and writes, and what they leave (`stepQueue`). A
 * conflict is never retried: the refusal carries the message as it is now, which the card shows.
 */
export function createThreadQueue(
  threadId: string | null | undefined,
  onSent: (turn: SentTurn) => void,
) {
  const thread = String(threadId);
  const listeners = new Set<() => void>();
  let queue = EMPTY_QUEUE;
  let count = 0;
  /** The page has gone: what is answered now changes nothing and asks for nothing. */
  let left = false;
  /** The newest read, until it is answered; aborting it drops its answer. */
  let reading: { controller: AbortController; at: number } | null = null;
  // The newest read went unanswered, and is sent again when `serverReach.ts` asks. An older read
  // that ends later does not decide it.
  let unanswered = false;

  function step(event: QueueEvent) {
    const [next, sent] = stepQueue(queue, event);
    if (next !== queue) {
      queue = next;
      for (const listener of [...listeners]) listener();
    }
    if (sent) onSent(sent);
  }

  // Only the clock's reads take the signal, since only they can be lost again and again.
  async function read(byClock: boolean): Promise<void> {
    if (!threadId || document.visibilityState === 'hidden') return;
    const at = ++count;
    const started = { controller: new AbortController(), at: Date.now() };
    const { signal } = started.controller;
    reading = started;
    try {
      const answer = await (byClock ? getThreadQueue(thread, signal) : getThreadQueue(thread));
      if (signal.aborted) return;
      readAnswered();
      if (at === count) unanswered = false;
      if (!left && answer.thread_id === thread) step({ type: 'read', at, queue: answer });
    } catch (cause) {
      if (signal.aborted) return;
      // A failed read keeps what is on screen. One the server did not answer shows no notice here:
      // the shell says it is reconnecting.
      const quiet = readFailed(cause);
      if (at === count) unanswered = quiet;
      if (!quiet && !left) step({ type: 'unread', at, why: getErrorMessage(cause) });
    } finally {
      if (reading === started) reading = null;
    }
  }
  const refresh = () => read(false);

  async function write(
    id: string,
    send: () => Promise<ThreadMessageResultApi>,
    { withdrawn, as }: { withdrawn?: boolean; as?: Partial<PendingMessageApi> } = {},
  ): Promise<QueueActionResult> {
    step({ type: 'writing', id, as });
    try {
      const result = await send();
      if (!left) {
        step({ type: 'wrote', at: ++count, id, result, withdrawn });
        void refresh();
      }
      return { ok: true, result };
    } catch (cause) {
      const refused = failure(cause);
      if (!left) {
        step({ type: 'refused', at: ++count, id, current: refused.current });
        void refresh();
      }
      return refused;
    }
  }

  const edit = (
    { id, revision }: PendingMessageApi,
    change: { state: 'held' | 'queued'; prompt?: string },
  ) => write(id, () => editPendingMessage(thread, id, revision, change));

  async function withdraw({ id, revision, attachments }: PendingMessageApi) {
    const result = await deletePendingMessage(thread, id, revision);
    // No page offers its files again. Kept, they would use up the room for new ones until the
    // control plane collects them.
    for (const file of attachments ?? [])
      void deleteAttachment(file.id, { keepalive: true }).catch(() => {});
    return result;
  }

  return {
    current: (): Queue => queue,
    subscribe: (listener: () => void) => {
      listeners.add(listener);
      return () => {
        listeners.delete(listener);
      };
    },
    /** The page shows it, until the function returned is called. */
    enter: () => {
      left = false;
      return () => {
        left = true;
      };
    },
    refresh,
    /**
     * Only the clock waits for a slow answer: every other reason to read is news it may predate.
     * One that may never come it gives up.
     */
    tick: () => {
      if (document.visibilityState === 'hidden') return;
      if (reading && Date.now() - reading.at < UNANSWERED_READ_MS) return;
      reading?.controller.abort();
      void read(true);
    },
    retryUnanswered: () => {
      if (unanswered) void refresh();
    },
    apply: (result: ThreadMessageResultApi) => step({ type: 'wrote', at: ++count, result }),
    hold: (message: PendingMessageApi) => edit(message, { state: 'held' }),
    release: (message: PendingMessageApi) => edit(message, { state: 'queued' }),
    save: (message: PendingMessageApi, prompt: string) =>
      edit(message, { prompt, state: 'queued' }),
    remove: (message: PendingMessageApi) =>
      write(message.id, () => withdraw(message), { withdrawn: true }),
    sendNow: ({ id, revision }: PendingMessageApi) =>
      write(id, () => sendPendingMessageNow(thread, id, revision), { as: { state: 'sending' } }),
    resume: () => write(RESUMING, () => resumeThreadQueue(thread)),
  };
}
