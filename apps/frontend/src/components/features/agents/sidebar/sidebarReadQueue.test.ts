import { afterEach, expect, it, vi } from 'vitest';

import { STALLED_READ_MS } from '@/lib/usePoll';

const api = vi.hoisted(() => ({ list: vi.fn(), projects: vi.fn() }));
vi.mock('@/lib/api/agents', () => ({
  listAgentConversations: api.list,
  listAgentProjects: api.projects,
}));
import {
  createSidebarReadQueue,
  createSidebarReads,
  type ConversationReader,
} from './sidebarReadQueue';

afterEach(() => {
  vi.useRealTimers();
  vi.resetAllMocks();
});

it('bounds a 20-folder resync to two concurrent reads while completing every folder', async () => {
  const finish: (() => void)[] = [];
  let active = 0;
  let peak = 0;
  const read = vi.fn<ConversationReader>(
    () =>
      new Promise((resolve) => {
        active += 1;
        peak = Math.max(peak, active);
        finish.push(() => {
          active -= 1;
          resolve({ conversations: [], next_cursor: null });
        });
      }),
  );
  const queued = createSidebarReadQueue(read);
  const pending = Array.from({ length: 20 }, (_, i) => queued({ repo: `repo-${i}` }));
  await vi.waitFor(() => expect(read).toHaveBeenCalledTimes(2));
  for (let i = 0; i < 20; i += 1) {
    await vi.waitFor(() => expect(finish[i]).toBeTypeOf('function'));
    finish[i]();
  }
  await Promise.all(pending);
  expect(read).toHaveBeenCalledTimes(20);
  expect(peak).toBe(2);
});

it('never starts cancelled queued reads after navigation or an owner switch', async () => {
  let finish!: () => void;
  const held = new Promise<Awaited<ReturnType<ConversationReader>>>((resolve) => {
    finish = () => resolve({ conversations: [], next_cursor: null });
  });
  const read = vi.fn<ConversationReader>(() => held);
  const queued = createSidebarReadQueue(read);
  const first = queued({ repo: 'a' });
  const second = queued({ repo: 'b' });
  const controller = new AbortController();
  const cancelled = expect(
    queued({ repo: 'previous-owner' }, controller.signal),
  ).rejects.toMatchObject({ name: 'AbortError' });
  controller.abort();
  finish();
  await Promise.all([first, second, cancelled]);
  expect(read).toHaveBeenCalledTimes(2);
});

const PAGE = { conversations: [], next_cursor: null };
const never = () => new Promise(() => {});
const after = (ms: number) => () => new Promise((resolve) => setTimeout(() => resolve(PAGE), ms));

it('awaits a request until it is answered or fails', async () => {
  vi.useFakeTimers();
  const reads = createSidebarReads();
  expect(reads.awaited()).toBe(false);
  api.projects.mockResolvedValueOnce([]);
  const projects = reads.projects();
  expect(reads.awaited()).toBe(true);
  await projects;
  expect(reads.awaited()).toBe(false);

  api.list.mockRejectedValueOnce(new Error('Offline'));
  const list = reads.conversations({});
  expect(reads.awaited()).toBe(true);
  await expect(list).rejects.toThrow('Offline');
  expect(reads.awaited()).toBe(false);
});

it('gives up a request after a minute, but not one sent since', async () => {
  vi.useFakeTimers();
  const reads = createSidebarReads();
  api.list.mockImplementation(never);
  void reads.conversations({});
  await vi.advanceTimersByTimeAsync(STALLED_READ_MS - 1);
  expect(reads.awaited()).toBe(true);
  await vi.advanceTimersByTimeAsync(1);
  expect(reads.awaited()).toBe(false);
  void reads.conversations({});
  expect(reads.awaited()).toBe(true);
});

it('counts the minute of a queued list from when the queue sends it', async () => {
  vi.useFakeTimers();
  const reads = createSidebarReads();
  const queued = createSidebarReadQueue(reads.conversations);
  api.list.mockImplementation(after(25_000));
  const lists = Promise.all(Array.from({ length: 6 }, (_, index) => queued({ repo: `${index}` })));
  // Two at a time, so the last two are sent after 50 seconds.
  await vi.advanceTimersByTimeAsync(STALLED_READ_MS + 10_000);
  expect(api.list).toHaveBeenCalledTimes(6);
  expect(reads.awaited()).toBe(true);
  await vi.advanceTimersByTimeAsync(5_000);
  await lists;
  expect(reads.awaited()).toBe(false);
});

it('does not wait for lists behind two that never answer', async () => {
  vi.useFakeTimers();
  const reads = createSidebarReads();
  const queued = createSidebarReadQueue(reads.conversations);
  api.list.mockImplementation(never);
  for (let index = 0; index < 6; index += 1) void queued({ repo: `${index}` });
  await vi.advanceTimersByTimeAsync(STALLED_READ_MS);
  expect(api.list).toHaveBeenCalledTimes(2);
  expect(reads.awaited()).toBe(false);
});
