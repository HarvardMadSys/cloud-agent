import type {
  PendingMessageApi,
  QueuePausedReason,
  ThreadMessageResultApi,
  ThreadQueueApi,
} from '@/lib/api/pendingMessages';

/**
 * How a message came to be a turn, for the page deciding whether to follow it. ``requested`` is a
 * turn this page's own action started. Otherwise the page learned it from a read, and ``after`` is
 * the turn that was newest before it, so the page follows only a reader who was at the
 * conversation's tip.
 */
export interface SentTurn {
  jobId: string;
  requested: boolean;
  after: string | null;
}

/** What a page knows of a conversation's waiting messages. */
export interface Queue {
  /** In the order they will be sent. */
  messages: PendingMessageApi[];
  paused: QueuePausedReason | null;
  /** The conversation's newest turn, as last read. */
  latest: { jobId: string | null; turnNo: number | null; state: string | null };
  midTurnInput: boolean;
  /** True once the first read has answered. */
  loaded: boolean;
  /** Why the last read failed; what was read before stays. */
  error: string | null;
  /** What has a write out. */
  busy: ReadonlySet<string>;
  /** The number of the newest answer shown (`QueueEvent`). */
  shown: number;
  /** Messages seen waiting: one that goes became a turn, unless this page withdrew it. */
  waiting: ReadonlySet<string>;
  withdrawn: ReadonlySet<string>;
  /** Turns already told, so a send and the read after it tell once. */
  told: ReadonlySet<string>;
}

/**
 * `at` numbers reads as they are sent and writes as they are answered, in one count. A read with a
 * lower number than what is shown was asked before it, and is dropped.
 */
export type QueueEvent =
  | { type: 'read'; at: number; queue: ThreadQueueApi }
  | { type: 'unread'; at: number; why: string }
  /** `as` is what the message is shown as until the answer. */
  | { type: 'writing'; id: string; as?: Partial<PendingMessageApi> }
  /** A send from the message box has no `id`: its message was not in line. */
  | {
      type: 'wrote';
      at: number;
      id?: string;
      result: ThreadMessageResultApi;
      withdrawn?: boolean;
    }
  /** `current` is the message as another change left it, when that is why. */
  | { type: 'refused'; at: number; id: string; current: PendingMessageApi | null };

export const EMPTY_QUEUE: Queue = {
  messages: [],
  paused: null,
  latest: { jobId: null, turnNo: null, state: null },
  midTurnInput: false,
  loaded: false,
  error: null,
  busy: new Set(),
  shown: 0,
  waiting: new Set(),
  withdrawn: new Set(),
  told: new Set(),
};

function inOrder(messages: readonly PendingMessageApi[]): PendingMessageApi[] {
  return [...messages].sort((a, b) => a.position - b.position);
}

function put(
  messages: readonly PendingMessageApi[],
  message: PendingMessageApi,
): PendingMessageApi[] {
  return inOrder([...messages.filter(({ id }) => id !== message.id), message]);
}

function add(ids: ReadonlySet<string>, id?: string): ReadonlySet<string> {
  return id === undefined ? ids : new Set([...ids, id]);
}

function without(ids: ReadonlySet<string>, gone?: string): ReadonlySet<string> {
  return new Set([...ids].filter((id) => id !== gone));
}

function telling(queue: Queue, turn: SentTurn): [Queue, SentTurn?] {
  if (queue.told.has(turn.jobId)) return [queue];
  return [{ ...queue, told: add(queue.told, turn.jobId) }, turn];
}

function afterRead(queue: Queue, at: number, answer: ThreadQueueApi): [Queue, SentTurn?] {
  if (at < queue.shown) return [queue];
  const ids = new Set(answer.pending_messages.map(({ id }) => id));
  const { jobId: before } = queue.latest;
  const jobId = answer.latest_job_id;
  const next: Queue = {
    ...queue,
    messages: inOrder(answer.pending_messages),
    paused: answer.queue_paused_reason ?? null,
    latest: { jobId, turnNo: answer.latest_turn_no, state: answer.latest_job_state },
    midTurnInput: answer.mid_turn_input_supported === true,
    loaded: true,
    error: null,
    shown: at,
    waiting: ids,
  };
  const oneWent = [...queue.waiting].some((id) => !ids.has(id) && !queue.withdrawn.has(id));
  if (!jobId || jobId === before || !oneWent) return [next];
  return telling(next, { jobId, requested: false, after: before });
}

function afterWrite(
  queue: Queue,
  { at, id, result, withdrawn }: Extract<QueueEvent, { type: 'wrote' }>,
): [Queue, SentTurn?] {
  const pending = withdrawn ? null : result.pending;
  const next: Queue = {
    ...queue,
    // Not in line any more: withdrawn, or sent at once and a turn now.
    messages: pending
      ? put(queue.messages, pending)
      : queue.messages.filter((message) => message.id !== id),
    paused: result.queue_paused_reason ?? null,
    busy: without(queue.busy, id),
    shown: at,
    // The turn in front of it can end before any read sees it in line.
    waiting: add(queue.waiting, pending?.id),
    withdrawn: withdrawn ? add(queue.withdrawn, id) : queue.withdrawn,
  };
  if (!result.job) return [next];
  return telling(next, { jobId: result.job.id, requested: true, after: queue.latest.jobId });
}

/** The queue after `event`, and the turn that a waiting message became, which is told once. */
export function stepQueue(queue: Queue, event: QueueEvent): [Queue, SentTurn?] {
  if (event.type === 'read') return afterRead(queue, event.at, event.queue);
  if (event.type === 'wrote') return afterWrite(queue, event);
  if (event.type === 'unread') {
    return [event.at < queue.shown ? queue : { ...queue, error: event.why }];
  }
  const { messages } = queue;
  if (event.type === 'writing') {
    const { id, as } = event;
    const shown = as ? messages.map((row) => (row.id === id ? { ...row, ...as } : row)) : messages;
    return [{ ...queue, messages: shown, busy: add(queue.busy, id) }];
  }
  const next = { ...queue, busy: without(queue.busy, event.id) };
  const { at, current } = event;
  return [current ? { ...next, messages: put(messages, current), shown: at } : next];
}
