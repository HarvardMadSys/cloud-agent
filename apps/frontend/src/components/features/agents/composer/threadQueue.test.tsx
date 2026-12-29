// @vitest-environment jsdom
import { act, renderHook, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import {
  getThreadQueue,
  sendPendingMessageNow,
  type PendingMessageApi,
  type ThreadMessageResultApi,
  type ThreadQueueApi,
} from '@/lib/api/pendingMessages';
import { APIError } from '@/lib/utils/errors';
import { deferred } from '@/test/deferred';
import { createThreadQueue } from './threadQueue';
import { usePendingMessages } from './usePendingMessages';

vi.mock('@/lib/api/pendingMessages', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/pendingMessages')>()),
  getThreadQueue: vi.fn(),
  sendPendingMessageNow: vi.fn(),
}));

const waiting = { id: 'a', position: 1, state: 'queued', revision: 1 } as PendingMessageApi;
/** A conversation with these messages behind its newest turn. */
const queueOf = (thread_id: string, pending_messages: PendingMessageApi[], latest_job_id: string) =>
  ({ thread_id, pending_messages, latest_job_id }) as ThreadQueueApi;
const refusal = new APIError('conflict', 'It has changed', 409);

const onSent = vi.fn();
const readsOf = (thread: string) =>
  vi.mocked(getThreadQueue).mock.calls.filter(([id]) => id === thread).length;

beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(getThreadQueue).mockImplementation(async (thread) =>
    thread === 'one' ? queueOf('one', [waiting], 'turn-1') : queueOf(thread, [], 'turn-9'),
  );
});

type Page = ReturnType<typeof renderHook<void, { threadId: string }>>;
describe.each<[string, (page: Page) => void]>([
  ['after the conversation changed', (page) => page.rerender({ threadId: 'two' })],
  ['after the page is gone', (page) => page.unmount()],
])('an answer that comes %s', (_when, leave) => {
  /** The first conversation, with its message in line and nothing under way. */
  async function opened() {
    const queue = { current: null as unknown as ReturnType<typeof usePendingMessages> };
    const page: Page = renderHook(
      ({ threadId }) => {
        queue.current = usePendingMessages({ threadId, active: false, onSent });
      },
      { initialProps: { threadId: 'one' } },
    );
    await waitFor(() => expect(queue.current.messages).toHaveLength(1));
    return { page, queue };
  }

  it.each<[string, (sent: ReturnType<typeof deferred<ThreadMessageResultApi>>) => void]>([
    ['sent', (sent) => sent.resolve({ pending: null, job: { id: 'turn-2' } } as never)],
    ['refused', (sent) => sent.reject(refusal)],
  ])('reports no turn and reads nothing again: a write that was %s', async (_how, answer) => {
    const { page, queue } = await opened();
    const sent = deferred<ThreadMessageResultApi>();
    vi.mocked(sendPendingMessageNow).mockReturnValue(sent.promise);
    let done!: Promise<unknown>;
    act(() => void (done = queue.current.sendNow(waiting)));
    leave(page);
    const before = readsOf('one');
    await act(async () => {
      answer(sent);
      await done;
    });
    expect(onSent).not.toHaveBeenCalled();
    expect(readsOf('one')).toBe(before);
  });

  it('reports no turn: a read in which the message has gone', async () => {
    const { page, queue } = await opened();
    const read = deferred<ThreadQueueApi>();
    vi.mocked(getThreadQueue).mockReturnValueOnce(read.promise);
    let done!: Promise<unknown>;
    act(() => void (done = queue.current.refresh()));
    leave(page);
    await act(async () => {
      read.resolve(queueOf('one', [], 'turn-2'));
      await done;
    });
    expect(onSent).not.toHaveBeenCalled();
  });
});

it('keeps what was shown when a read fails after the page is gone', async () => {
  const queue = createThreadQueue('one', onSent);
  const leave = queue.enter();
  await queue.refresh();
  const shown = queue.current();
  vi.mocked(getThreadQueue).mockRejectedValueOnce(refusal);
  const done = queue.refresh();
  leave();
  await done;
  expect(queue.current()).toBe(shown);
});
