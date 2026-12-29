import { describe, expect, it } from 'vitest';
import type {
  PendingMessageApi,
  ThreadMessageResultApi,
  ThreadQueueApi,
} from '@/lib/api/pendingMessages';
import { EMPTY_QUEUE, stepQueue, type Queue, type QueueEvent, type SentTurn } from './stepQueue';

const waiting = (id: string, position: number, more: Partial<PendingMessageApi> = {}) =>
  ({ id, position, state: 'queued', revision: 1, prompt: id, ...more }) as PendingMessageApi;
const A = waiting('a', 1);
const B = waiting('b', 2);

/** Read number `at`, answered with these messages behind turn `jobId`. */
function read(at: number, messages: PendingMessageApi[], jobId = 'turn-1'): QueueEvent {
  const queue = { pending_messages: messages, latest_job_id: jobId } as unknown as ThreadQueueApi;
  return { type: 'read', at, queue };
}
function wrote(at: number, result: object, more: { id?: string; withdrawn?: boolean } = {}) {
  return { type: 'wrote', at, result: result as ThreadMessageResultApi, ...more } as const;
}

function after(...events: QueueEvent[]) {
  const told: SentTurn[] = [];
  let queue: Queue = EMPTY_QUEUE;
  for (const event of events) {
    const [next, sent] = stepQueue(queue, event);
    queue = next;
    if (sent) told.push(sent);
  }
  return { ...queue, ids: queue.messages.map(({ id }) => id), told };
}

describe('what is shown', () => {
  it('is the line in the order it will be sent', () => {
    expect(after(read(1, [B, A])).ids).toEqual(['a', 'b']);
    expect(after(read(1, [B]), wrote(2, { pending: A })).ids).toEqual(['a', 'b']);
  });

  it('is never what an older read says', () => {
    expect(after(read(2, [A, B]), read(1, [])).ids).toEqual(['a', 'b']);
    // Read 1 was sent before the write was answered, so it does not know the message.
    const sent = after(wrote(2, { pending: A }), read(1, []));
    expect(sent.ids).toEqual(['a']);
    expect(sent.loaded).toBe(false);
  });

  it('stays when a read fails, with the reason until one is answered', () => {
    const failed: QueueEvent = { type: 'unread', at: 2, why: 'down' };
    expect(after(read(1, [A]), failed)).toMatchObject({ ids: ['a'], error: 'down' });
    expect(after(failed)).toMatchObject({ loaded: false, error: 'down' });
    expect(after(read(3, [A]), failed).error).toBeNull();
    expect(after(failed, read(3, [A])).error).toBeNull();
  });

  it('is a message as its write will leave it, then as another change left it', () => {
    const writing: QueueEvent = { type: 'writing', id: 'a', as: { state: 'sending' } };
    const out = after(read(1, [A, B]), writing);
    expect(out.messages.map(({ state }) => state)).toEqual(['sending', 'queued']);
    expect([...out.busy]).toEqual(['a']);

    const current = waiting('a', 1, { revision: 4, prompt: 'theirs' });
    const refused: QueueEvent = { type: 'refused', at: 3, id: 'a', current };
    const end = after(read(1, [A, B]), writing, refused, read(2, [A, B]));
    expect(end.messages[0]).toBe(current);
    expect(end.busy.size).toBe(0);
  });
});

describe('a message that became a turn', () => {
  it('is told once, with the turn it follows', () => {
    const { told } = after(read(1, [A, B]), read(2, [B], 'turn-2'), read(3, [], 'turn-2'));
    expect(told).toEqual([{ jobId: 'turn-2', requested: false, after: 'turn-1' }]);
  });

  it('is told also when no read saw it in line', () => {
    const { told } = after(read(1, []), wrote(2, { pending: A }), read(3, [], 'turn-2'));
    expect(told).toEqual([{ jobId: 'turn-2', requested: false, after: 'turn-1' }]);
  });

  it('is told as this page’s own when a write started it', () => {
    const now = wrote(2, { pending: null, job: { id: 'turn-2' } }, { id: 'a' });
    const { ids, told } = after(read(1, [A, B]), now, read(3, [B], 'turn-2'));
    expect(ids).toEqual(['b']);
    expect(told).toEqual([{ jobId: 'turn-2', requested: true, after: 'turn-1' }]);
  });

  it('is not one that was withdrawn, nor a turn from elsewhere', () => {
    const gone = wrote(2, { pending: null }, { id: 'a', withdrawn: true });
    expect(after(read(1, [A, B]), gone, read(3, [B], 'turn-2')).told).toEqual([]);
    expect(after(read(1, [A]), gone, read(3, [A]), read(4, [], 'turn-2')).told).toEqual([]);
    expect(after(read(1, [A]), read(2, [A], 'turn-2')).told).toEqual([]);
  });
});
