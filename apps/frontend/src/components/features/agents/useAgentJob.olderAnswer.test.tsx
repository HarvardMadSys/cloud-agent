// @vitest-environment jsdom
import { goalView } from '@/test/agentJobs';
import { deferred } from '@/test/deferred';
import { liveTurn, serveTurn } from '@/test/turnReads';
import { act, cleanup, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import {
  getAgentJob,
  listAllAgentThreadEvents,
  type AgentJobApi,
  type AgentThreadEventApi,
} from '@/lib/api/agents';

import {
  PUSH_BATCH_MS,
  PUSH_FALLBACK_POLL_MS,
  receiveThreadChange,
  resetAgentPush,
  setAgentPushLive,
} from './agentPush';
import { useAgentJob } from './useAgentJob';

// Rows of one turn that arrive in another order than they were read in.

beforeEach(() => {
  vi.resetAllMocks();
  resetAgentPush();
  vi.useFakeTimers();
});

afterEach(() => {
  cleanup();
  resetAgentPush();
  vi.useRealTimers();
});

/** The turn as read once its conversation has been written `written` times. */
function row(written: number, objective: string, fields: Partial<AgentJobApi> = {}): AgentJobApi {
  return liveTurn({ thread_revision: written, goal: goalView({ objective }), ...fields });
}

/** Show the running turn with its goal, with pushes flowing. */
async function show() {
  serveTurn(row(1, 'the first goal'));
  act(() => setAgentPushLive(true));
  const { result } = renderHook(() => useAgentJob('live-job'));
  await act(async () => {});
  expect(result.current.job?.goal?.objective).toBe('the first goal');
  return result;
}

/** The goal is written elsewhere: the push names the conversation, and its own read the goal. */
async function writeGoal(written: number, objective: string, fields: Partial<AgentJobApi> = {}) {
  const read = row(written, objective, fields);
  vi.mocked(getAgentJob).mockResolvedValueOnce(read);
  await act(async () => {
    receiveThreadChange({
      id: 'live-thread',
      revision: written,
      title: read.title ?? undefined,
      title_source: read.title_source,
      goal_revision: written,
    });
    await vi.advanceTimersByTimeAsync(PUSH_BATCH_MS);
  });
}

/** The backstop reads the turn, and its answer is held. */
async function holdPoll() {
  const answer = deferred<AgentJobApi>();
  vi.mocked(getAgentJob).mockReturnValueOnce(answer.promise);
  const reads = vi.mocked(getAgentJob).mock.calls.length;
  await act(async () => {
    await vi.advanceTimersByTimeAsync(PUSH_FALLBACK_POLL_MS);
  });
  expect(getAgentJob).toHaveBeenCalledTimes(reads + 1);
  return (answered: AgentJobApi) => act(async () => answer.resolve(answered));
}

it('keeps a goal written since a slow read of the turn was sent', async () => {
  const result = await show();
  const answerPoll = await holdPoll();
  await writeGoal(5, 'the second goal');
  expect(result.current.job?.goal?.objective).toBe('the second goal');
  await answerPoll(row(1, 'the first goal'));
  expect(result.current.job?.goal?.objective).toBe('the second goal');
});

it('keeps a goal and a name written while the conversation is read again', async () => {
  const result = await show();
  const events = deferred<AgentThreadEventApi[]>();
  vi.mocked(listAllAgentThreadEvents).mockReturnValueOnce(events.promise);
  await act(async () => result.current.reload());
  await writeGoal(5, 'the second goal', { title: 'Fix it well' });
  await act(async () => events.resolve([]));
  expect(result.current.loading).toBe(false);
  expect(result.current.job).toMatchObject({
    title: 'Fix it well',
    goal: { objective: 'the second goal' },
  });
  expect(result.current.threadJobs[0].title).toBe('Fix it well');
});

it('leaves out a turn that is not as far although its conversation is the same', async () => {
  const result = await show();
  const answerPoll = await holdPoll();
  await writeGoal(1, 'the first goal', { revision: 3, detail: 'Waiting for a server' });
  expect(result.current.threadJobs[0].detail).toBe('Waiting for a server');
  await answerPoll(row(1, 'the first goal', { revision: 2, detail: 'Queued' }));
  expect(result.current.threadJobs[0].detail).toBe('Waiting for a server');
});

it('shows a goal read before the end of the turn while its stream still has events to bring', async () => {
  const result = await show();
  const answerPoll = await holdPoll();
  // The end is left to the stream, so this row is not shown.
  await writeGoal(5, 'the second goal', { revision: 9, state: 'succeeded' });
  expect(result.current.job?.goal?.objective).toBe('the first goal');
  await answerPoll(row(5, 'the second goal', { revision: 8 }));
  expect(result.current.job?.goal?.objective).toBe('the second goal');
  expect(result.current.threadJobs[0].state).toBe('running');
});

it('keeps a name read since a slow read for the missing title was sent', async () => {
  const unnamed = { title_source: 'fallback' } as const;
  serveTurn(row(1, 'the first goal', { title: 'Fix', ...unnamed }));
  const { result } = renderHook(() => useAgentJob('live-job'));
  await act(async () => {});
  const titleRead = deferred<AgentJobApi>();
  vi.mocked(getAgentJob).mockReturnValueOnce(titleRead.promise);
  await act(async () => vi.advanceTimersByTimeAsync(2_000));
  vi.mocked(getAgentJob).mockResolvedValue(
    row(5, 'the second goal', { title: 'Fix it well', ...unnamed }),
  );
  await act(async () => vi.advanceTimersByTimeAsync(3_000));
  expect(result.current.job?.title).toBe('Fix it well');
  await act(async () => titleRead.resolve(row(1, 'the first goal', { title: 'Fix', ...unnamed })));
  expect(result.current.job?.title).toBe('Fix it well');
});

it('shows what a later read brings at the same revisions, such as the sandbox’s state', async () => {
  const result = await show();
  expect(result.current.threadJobs[0].mid_turn_input_supported).toBeFalsy();
  const answerPoll = await holdPoll();
  await answerPoll(row(1, 'the first goal', { mid_turn_input_supported: true }));
  expect(result.current.threadJobs[0].mid_turn_input_supported).toBe(true);
});

it('shows a turn that is further on although its conversation is not', async () => {
  const result = await show();
  const answerPoll = await holdPoll();
  await answerPoll(row(1, 'the first goal', { revision: 2, detail: 'Waiting for a server' }));
  expect(result.current.threadJobs[0].detail).toBe('Waiting for a server');
});
