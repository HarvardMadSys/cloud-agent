// @vitest-environment jsdom
import { liveTurn, serveTurn } from '@/test/turnReads';
import { act, cleanup, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import { getAgentJob, type AgentJobApi } from '@/lib/api/agents';

import { PUSH_BATCH_MS, receiveThreadChange, resetAgentPush, setAgentPushLive } from './agentPush';
import { useAgentJob } from './useAgentJob';

const goal: AgentJobApi['goal'] = {
  objective: 'make the tests pass',
  state: 'active',
  revision: 2,
  max_rounds: 10,
  rounds_used: 1,
  pause_reason: null,
  pause_detail: null,
  completion_basis: null,
};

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

/** Show a running turn, with pushes flowing, and return how many reads of it that took. */
async function show(fields: Partial<AgentJobApi> = {}): Promise<number> {
  const job = liveTurn(fields);
  serveTurn(job);
  act(() => setAgentPushLive(true));
  renderHook(() => useAgentJob(job.id));
  await act(async () => {});
  return vi.mocked(getAgentJob).mock.calls.length;
}

/** The server moves `goalRevision` on every goal write. */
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
  for (let answer = 1; answer <= 10; answer += 1) await push(2 + answer, answer);
  expect(getAgentJob).toHaveBeenCalledTimes(reads + 1);
  // A change the push leaves out, such as its environment, keeps that time.
  await push(13, 10);
  expect(getAgentJob).toHaveBeenCalledTimes(reads + 2);
  await push(14, 11, 1);
  expect(getAgentJob).toHaveBeenCalledTimes(reads + 3);
});

it('reads the turn for a goal written elsewhere, not for an answer, while it has a goal', async () => {
  const reads = await show({ goal });
  await push(2, 0, 2);
  for (let answer = 1; answer <= 10; answer += 1) await push(2 + answer, answer, 2);
  expect(getAgentJob).toHaveBeenCalledTimes(reads + 1);
  await push(13, 11, 3);
  await push(14, 12, 4);
  expect(getAgentJob).toHaveBeenCalledTimes(reads + 3);
});
