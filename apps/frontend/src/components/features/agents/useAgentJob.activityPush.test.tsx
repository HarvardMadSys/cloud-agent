// @vitest-environment jsdom
import { act, cleanup, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import {
  getAgentJob,
  getAgentJobGitMetadata,
  getAgentJobThread,
  listAllAgentThreadEvents,
  streamAgentJob,
  type AgentJobApi,
  type AgentThreadApi,
} from '@/lib/api/agents';
import { jobRow } from '@/test/agentJobs';

import { PUSH_BATCH_MS, receiveThreadChange, resetAgentPush, setAgentPushLive } from './agentPush';
import { useAgentJob } from './useAgentJobs';

vi.mock('@/lib/api/agents', () => ({
  getAgentJob: vi.fn(),
  getAgentJobGitMetadata: vi.fn(),
  getAgentJobThread: vi.fn(),
  listAllAgentThreadEvents: vi.fn(),
  streamAgentJob: vi.fn(),
}));

const goal: AgentJobApi['goal'] = {
  goal_id: 'goal_1',
  objective: 'make the tests pass',
  state: 'active',
  revision: 2,
  max_rounds: 10,
  rounds_used: 1,
  pause_reason: null,
  pause_detail: null,
  completion_basis: null,
  completed_by_job_id: null,
  created_at: null,
  updated_at: null,
};

beforeEach(() => {
  vi.clearAllMocks();
  resetAgentPush();
  vi.useFakeTimers();
  vi.mocked(getAgentJobGitMetadata).mockResolvedValue({
    available: false,
  } as Awaited<ReturnType<typeof getAgentJobGitMetadata>>);
  vi.mocked(listAllAgentThreadEvents).mockResolvedValue([]);
  // The turn's own stream stays open while it runs.
  vi.mocked(streamAgentJob).mockImplementation(() => new Promise(() => undefined));
});

afterEach(() => {
  cleanup();
  resetAgentPush();
  vi.useRealTimers();
});

/** Show a running turn, with pushes flowing, and return how many reads of it that took. */
async function show(fields: Partial<AgentJobApi> = {}): Promise<number> {
  const job = jobRow({
    id: 'live-job',
    thread_id: 'live-thread',
    state: 'running',
    conversation_state: 'running',
    current_attempt_id: 10,
    task_prompt: 'Fix it',
    title: 'Fix it',
    title_source: 'manual',
    runtime: 'codex',
    model: 'test',
    revision: 1,
    ...fields,
  });
  vi.mocked(getAgentJob).mockResolvedValue(job);
  vi.mocked(getAgentJobThread).mockResolvedValue({
    thread_id: job.thread_id,
    jobs: [job],
    messages: [],
  } as unknown as AgentThreadApi);
  act(() => setAgentPushLive(true));
  renderHook(() => useAgentJob(job.id));
  await act(async () => {});
  return vi.mocked(getAgentJob).mock.calls.length;
}

/**
 * The conversation's push, with its activity time at `second` and its goal at
 * `goalRevision`, which the server moves on every goal write.
 */
async function push(revision: number, second: number, goalRevision = 0) {
  await act(async () => {
    receiveThreadChange({
      id: 'live-thread',
      revision,
      title: 'Fix it',
      title_source: 'manual',
      pinned_at: null,
      archived_at: null,
      deleted_at: null,
      updated_at: `2026-12-03T10:00:${String(second).padStart(2, '0')}Z`,
      goal_revision: goalRevision,
    });
    await vi.advanceTimersByTimeAsync(PUSH_BATCH_MS);
  });
}

it('reads the turn for a change to its conversation, not for an answer stored in it', async () => {
  const reads = await show();
  // The first push has nothing to compare with.
  await push(2, 0);
  expect(getAgentJob).toHaveBeenCalledTimes(reads + 1);
  // Ten answers, each moving only the conversation's activity time.
  for (let answer = 1; answer <= 10; answer += 1) await push(2 + answer, answer);
  expect(getAgentJob).toHaveBeenCalledTimes(reads + 1);
  // A change the push leaves out, such as its environment, keeps that time.
  await push(13, 10);
  expect(getAgentJob).toHaveBeenCalledTimes(reads + 2);
});

it('reads the turn for a first goal set in another tab while it runs', async () => {
  const reads = await show();
  await push(2, 0);
  await push(3, 1);
  expect(getAgentJob).toHaveBeenCalledTimes(reads + 1);
  // The goal write moves the activity time as an answer does, and the goal's revision.
  await push(4, 2, 1);
  expect(getAgentJob).toHaveBeenCalledTimes(reads + 2);
});

it('reads the turn for a goal written elsewhere, not for an answer, while it has a goal', async () => {
  const reads = await show({ goal });
  await push(2, 0, 2);
  // Ten answers, under a goal that does not move.
  for (let answer = 1; answer <= 10; answer += 1) await push(2 + answer, answer, 2);
  expect(getAgentJob).toHaveBeenCalledTimes(reads + 1);
  // Paused, then cleared, in another tab.
  await push(13, 11, 3);
  await push(14, 12, 4);
  expect(getAgentJob).toHaveBeenCalledTimes(reads + 3);
});
