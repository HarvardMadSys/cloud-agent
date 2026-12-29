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
async function writeGoal(written: number, objective: string) {
  vi.mocked(getAgentJob).mockResolvedValueOnce(row(written, objective));
  await act(async () => {
    receiveThreadChange({
      id: 'live-thread',
      revision: written,
      title: 'Fix it',
      title_source: 'manual',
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

it('keeps a goal written while the conversation is read again', async () => {
  const result = await show();
  const events = deferred<AgentThreadEventApi[]>();
  vi.mocked(listAllAgentThreadEvents).mockReturnValueOnce(events.promise);
  await act(async () => result.current.reload());
  await writeGoal(5, 'the second goal');
  await act(async () => events.resolve([]));
  expect(result.current.loading).toBe(false);
  expect(result.current.job?.goal?.objective).toBe('the second goal');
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
