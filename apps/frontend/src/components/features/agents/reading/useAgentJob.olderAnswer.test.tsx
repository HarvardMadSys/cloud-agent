// @vitest-environment jsdom
import { goalView } from '@/test/agentJobs';
import {
  asked,
  hold,
  logOf,
  resetServer,
  runningTurn,
  serve,
  server,
  settle,
} from '@/test/turnReads';
import { act, cleanup, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import type { AgentJobApi } from '@/lib/api/agents';
import {
  PUSH_BATCH_MS,
  PUSH_FALLBACK_POLL_MS,
  receiveJobChange,
  receiveThreadChange,
  resetAgentPush,
  setAgentPushLive,
} from '@/components/features/agents/agentPush';
import { STEPS_WAIT_MS, useAgentJob } from './useAgentJob';

// Rows of one turn that arrive in another order than they were read in.

/** The turn as read once its conversation has been written `written` times. */
function row(written: number, objective: string, fields: Partial<AgentJobApi> = {}): AgentJobApi {
  return runningTurn(1, { thread_revision: written, goal: goalView({ objective }), ...fields });
}

/** Opens the task on a turn as far as `first`. */
async function open(first = row(1, 'the first goal')) {
  serve([first], [logOf(first, ['One'])]);
  const { result } = renderHook(() => useAgentJob('job-1'));
  await settle();
  return {
    page: result,
    goal: () => result.current.job?.goal?.objective,
    turn: () => result.current.threadJobs[0],
  };
}

/** The turn is written elsewhere: the owner's change stream tells of it, and the row is read. */
async function write(written: AgentJobApi) {
  server.jobs = [written];
  act(() =>
    receiveThreadChange({
      id: 'thread',
      revision: written.thread_revision,
      title: written.title ?? undefined,
      title_source: written.title_source,
      goal_revision: written.thread_revision,
    }),
  );
  await settle(PUSH_BATCH_MS);
}

/** The slow clock reads the row. The test says later what this read was answered. */
async function holdPoll() {
  const poll = hold('row');
  const reads = asked('row').length;
  await settle(PUSH_FALLBACK_POLL_MS);
  expect(asked('row')).toHaveLength(reads + 1);
  return (answer: AgentJobApi) => poll.release(() => answer);
}

beforeEach(() => {
  resetServer();
  resetAgentPush();
  vi.useFakeTimers();
  setAgentPushLive(true);
});
afterEach(() => {
  cleanup();
  resetAgentPush();
  vi.useRealTimers();
});

it('keeps a goal written since a slow read of the turn was sent', async () => {
  const { goal } = await open();
  const answerPoll = await holdPoll();
  await write(row(5, 'the second goal'));
  expect(goal()).toBe('the second goal');
  await answerPoll(row(1, 'the first goal'));
  expect(goal()).toBe('the second goal');
});

it('opens the task on the newest of two answers that arrive together', async () => {
  const [read, pushed] = [hold('row'), hold('row')];
  hold('steps');
  const { goal } = await open();
  act(() => receiveJobChange({ id: 'job-1', revision: 2 }));
  await settle(PUSH_BATCH_MS);
  expect(asked('row')).toHaveLength(2);
  // Nothing is drawn before the end of `act`.
  await act(async () => {
    await read.release(() => row(5, 'the second goal'));
    await settle(STEPS_WAIT_MS);
    await pushed.release(() => row(1, 'the first goal'));
  });
  expect(goal()).toBe('the second goal');
});

it('keeps a goal written while a task that is drawn without its steps is read again', async () => {
  const steps = hold('steps');
  const { page, goal } = await open();
  await settle(STEPS_WAIT_MS);
  expect(goal()).toBe('the first goal');
  const read = hold('row');
  act(() => page.current.reload());
  await settle();
  await write(row(5, 'the second goal'));
  await read.release(() => row(1, 'the first goal'));
  await settle(STEPS_WAIT_MS);
  expect(page.current.loading).toBe(false);
  expect(goal()).toBe('the second goal');
  await steps.release();
});

it('keeps a goal and a name written while the conversation is read again', async () => {
  const { page, goal, turn } = await open();
  const steps = hold('steps');
  act(() => page.current.reload());
  await settle();
  const answerPoll = await holdPoll();
  await write(row(5, 'the second goal', { title: 'Fix it well' }));
  await steps.release();
  await answerPoll(row(1, 'the first goal'));
  expect(page.current.loading).toBe(false);
  expect(page.current.job?.title).toBe('Fix it well');
  expect(goal()).toBe('the second goal');
  expect(turn().title).toBe('Fix it well');
});

it('keeps the goal that a new read of the conversation brought', async () => {
  const { page, goal } = await open();
  server.jobs = [row(5, 'the second goal')];
  const steps = hold('steps');
  act(() => page.current.reload());
  await settle();
  const answerPoll = await holdPoll();
  await steps.release();
  expect(goal()).toBe('the second goal');
  await answerPoll(row(1, 'the first goal'));
  expect(goal()).toBe('the second goal');
});

it('leaves out a turn that is not as far although its conversation is the same', async () => {
  const { turn } = await open();
  const answerPoll = await holdPoll();
  await write(row(1, 'the first goal', { revision: 3, detail: 'Waiting for a server' }));
  expect(turn().detail).toBe('Waiting for a server');
  await answerPoll(row(1, 'the first goal', { revision: 2, detail: 'Queued' }));
  expect(turn().detail).toBe('Waiting for a server');
});

it('shows a goal read before the end of the turn while its stream still has steps to bring', async () => {
  const { goal, turn } = await open();
  const answerPoll = await holdPoll();
  // The end is left to the stream, so this row is not shown.
  await write(row(5, 'the second goal', { revision: 9, state: 'succeeded' }));
  expect(goal()).toBe('the first goal');
  await answerPoll(row(5, 'the second goal', { revision: 8 }));
  expect(goal()).toBe('the second goal');
  expect(turn().state).toBe('running');
});

it('keeps a name read since a slow read for the missing title was sent', async () => {
  setAgentPushLive(false);
  const unnamed = { title_source: 'fallback' } as const;
  const { page } = await open(row(1, 'the first goal', { title: 'Fix', ...unnamed }));
  const titleRead = hold('row');
  await settle(2_000);
  server.jobs = [row(5, 'the second goal', { title: 'Fix it well', ...unnamed })];
  await settle(3_000);
  expect(page.current.job?.title).toBe('Fix it well');
  await titleRead.release(() => row(1, 'the first goal', { title: 'Fix', ...unnamed }));
  expect(page.current.job?.title).toBe('Fix it well');
});

it.each([
  ['at the same revisions, such as the sandbox’s state', { mid_turn_input_supported: true }],
  ['of a turn that is further on in the same conversation', { revision: 2, detail: 'Waiting' }],
])('shows what a later read brings %s', async (_, brought) => {
  const { turn } = await open();
  expect(turn()).not.toMatchObject(brought);
  const answerPoll = await holdPoll();
  await answerPoll(row(1, 'the first goal', brought));
  expect(turn()).toMatchObject(brought);
});
