// @vitest-environment jsdom
import { act, cleanup, renderHook, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import {
  getThreadQueue,
  type PendingMessageApi,
  type ThreadQueueApi,
} from '@/lib/api/pendingMessages';

import type { AgentJob } from '../types';
import { useConversationQueue } from './useConversationQueue';

vi.mock('@/lib/api/pendingMessages', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/pendingMessages')>()),
  getThreadQueue: vi.fn(),
}));

/** The turn on screen: only what the hook reads. */
function turn(no: number): AgentJob {
  return {
    id: `job-${no}`,
    turnNo: no,
    threadId: 'thread',
    state: 'running',
    conversationState: 'running',
  } as AgentJob;
}

const WAITING = {
  id: 'message-1',
  thread_id: 'thread',
  position: 1,
  state: 'queued',
  revision: 1,
  prompt: 'Now handle empty input',
} satisfies PendingMessageApi;

/** What a queue read answers: the waiting messages and the newest turn. */
function queue(latest: number, waiting: PendingMessageApi[] = []): ThreadQueueApi {
  return {
    thread_id: 'thread',
    pending_messages: waiting,
    queue_paused_reason: null,
    latest_job_id: `job-${latest}`,
    latest_turn_no: latest,
    latest_job_state: 'running',
    mid_turn_input_supported: false,
  };
}

beforeEach(() => {
  vi.mocked(getThreadQueue).mockReset();
  window.history.replaceState(null, '', '/job-1');
});

afterEach(() => {
  cleanup();
});

it.each([
  ['the queue read', false],
  ['the conversation read', true],
])(
  "follows a queued message's turn once when %s moves the page there first",
  async (_, handOff) => {
    vi.mocked(getThreadQueue).mockResolvedValue(queue(1, [WAITING]));
    const followLatest = vi.fn();
    const { result, rerender } = renderHook(({ job }) => useConversationQueue(job, followLatest), {
      initialProps: { job: turn(1) },
    });
    await waitFor(() => expect(result.current.messages).toHaveLength(1));

    // Turn 1 ends and its message becomes turn 2. In a hidden tab the queue is
    // not read, and the conversation read hands the page off to turn 2 first.
    if (handOff) {
      window.history.replaceState(null, '', '/job-2');
      rerender({ job: turn(2) });
    }
    vi.mocked(getThreadQueue).mockResolvedValue(queue(2));
    await act(() => result.current.refresh());
    expect(window.location.pathname).toBe('/job-2');
    rerender({ job: turn(2) });

    // The reader asked for this turn, so the page follows its output.
    expect(followLatest).toHaveBeenCalledOnce();
  },
);

it.each([
  ['a turn it did not ask for, such as a goal round', []],
  ["a queued message's turn", [WAITING]],
])('keeps the query and hash when a queue read moves the page to %s', async (_, waiting) => {
  window.history.replaceState(null, '', '/job-1?view=context#latest');
  vi.mocked(getThreadQueue).mockResolvedValue(queue(1, waiting));
  const { result } = renderHook(() => useConversationQueue(turn(1), vi.fn()));
  await waitFor(() => expect(result.current.loaded).toBe(true));

  vi.mocked(getThreadQueue).mockResolvedValue(queue(2));
  await act(() => result.current.refresh());

  // As the hand-off does: a reload then opens the same view of the newer turn.
  expect(window.location.pathname).toBe('/job-2');
  expect(window.location.search).toBe('?view=context');
  expect(window.location.hash).toBe('#latest');
});
