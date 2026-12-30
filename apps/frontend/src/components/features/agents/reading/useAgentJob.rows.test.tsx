// @vitest-environment jsdom
import {
  answerOnce,
  asked,
  endedTurn,
  hold,
  logOf,
  refusal,
  resetServer,
  runningTurn,
  serve,
  server,
  settle,
  textsOf,
  waitingTurn,
} from '@/test/turnReads';
import { act, cleanup, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { AgentJobApi } from '@/lib/api/agents';
import type { AgentJobChangeApi, AgentThreadChangeApi } from '@/lib/api/agentChanges';
import { goalView } from '@/test/agentJobs';
import { setPageHidden } from '@/test/pageVisibility';
import {
  PUSH_BATCH_MS,
  PUSH_FALLBACK_POLL_MS,
  receiveJobChange,
  receiveThreadChange,
  resetAgentPush,
  setAgentPushLive,
} from '@/components/features/agents/agentPush';
import { useAgentJob } from './useAgentJob';

// What a page learns of its turn between two reads of the conversation: its row read again, on a
// clock or for what the owner's change stream tells.

const ended = endedTurn(1);

async function open(...jobs: AgentJobApi[]) {
  serve(jobs, [logOf(ended, ['One'])]);
  const page = renderHook(({ id }) => useAgentJob(id), {
    initialProps: { id: jobs[jobs.length - 1].id },
  });
  await settle();
  return page;
}

async function pushThread(change: Partial<AgentThreadChangeApi>): Promise<void> {
  act(() => receiveThreadChange({ id: 'thread', ...change }));
  await settle(PUSH_BATCH_MS);
}

async function pushJob(change: Partial<AgentJobChangeApi>): Promise<void> {
  act(() => receiveJobChange({ id: 'job-1', thread_id: 'thread', ...change }));
  await settle(PUSH_BATCH_MS);
}

const rowReads = () => asked('row').length;

beforeEach(() => {
  resetServer();
  resetAgentPush();
  vi.useFakeTimers();
});
afterEach(() => {
  cleanup();
  resetAgentPush();
  setPageHidden(false);
  vi.useRealTimers();
});

describe('the row of a turn that no stream tells of', () => {
  it('is read again while the turn waits, until its stream follows it', async () => {
    const waiting = { ...waitingTurn(2), conversation_state: 'running' } as const;
    const { result } = await open(ended, waiting);
    expect(result.current.job?.conversationState).toBe('running');
    server.jobs = [ended, waitingTurn(2)];
    await settle(5_000);
    expect(result.current.job?.state).toBe('queued');
    expect(result.current.job?.conversationState).toBe('queued');
    server.jobs = [ended, runningTurn(2)];
    await settle(5_000);
    expect(result.current.job?.state).toBe('running');
    expect(rowReads()).toBe(3);
    await settle(15_000);
    expect(rowReads()).toBe(3);
    expect(asked('stream')).toHaveLength(1);
  });

  it.each([
    ['cancelled', 'running'],
    ['succeeded', 'queued'],
  ] as const)(
    'is read again after a %s turn while its conversation is %s, until that is idle',
    async (state, conversation) => {
      const { result } = await open({ ...ended, state, conversation_state: conversation });
      expect(result.current.job?.conversationState).toBe(conversation);
      server.jobs = [{ ...ended, state }];
      await settle(5_000);
      expect(result.current.job?.conversationState).toBe('idle');
      expect(result.current.job?.state).toBe(state === 'cancelled' ? 'cancelled' : 'needs_review');
      await settle(15_000);
      expect(rowReads()).toBe(2);
      expect(asked('thread')).toHaveLength(1);
      expect(asked('stream')).toEqual([]);
    },
  );

  it('is read again while a goal owes the conversation its next round', async () => {
    // Between two rounds the conversation reads idle.
    const goal = goalView();
    const { result } = await open({ ...ended, goal });
    expect(result.current.job?.goal?.roundsUsed).toBe(1);
    server.jobs = [{ ...ended, conversation_state: 'queued', goal: { ...goal, rounds_used: 2 } }];
    await settle(5_000);
    expect(rowReads()).toBe(2);
    expect(result.current.job?.conversationState).toBe('queued');
    expect(result.current.job?.goal?.roundsUsed).toBe(2);
  });

  it('is left alone once the goal is reached', async () => {
    const goal = goalView({ state: 'complete', completion_basis: 'model_reported' });
    const { result } = await open({ ...ended, goal });
    expect(result.current.job?.goal?.state).toBe('complete');
    await settle(20_000);
    expect(rowReads()).toBe(1);
  });

  it('is read on a slow clock while pushes flow', async () => {
    act(() => setAgentPushLive(true));
    await open({ ...ended, conversation_state: 'running' });
    await settle(5_000);
    expect(rowReads()).toBe(1);
    await settle(PUSH_FALLBACK_POLL_MS);
    expect(rowReads()).toBe(2);
  });

  it('is read each time the page is shown, and not while it is hidden', async () => {
    act(() => setAgentPushLive(true));
    await open(ended, waitingTurn(2));
    act(() => setPageHidden(true));
    await settle(PUSH_FALLBACK_POLL_MS * 3);
    expect(rowReads()).toBe(1);
    act(() => setPageHidden(false));
    await settle();
    expect(rowReads()).toBe(2);
    act(() => setPageHidden(true));
    act(() => setPageHidden(false));
    await settle();
    expect(rowReads()).toBe(3);
  });
});

describe('what the change stream tells', () => {
  it('of a title shows at once, over a row that was read before it', async () => {
    const { result } = await open({ ...ended, title_source: 'fallback', thread_revision: 3 });
    await pushThread({ revision: 4, title: 'Fix the flaky test', title_source: 'generated' });
    expect(result.current.job?.title).toBe('Fix the flaky test');
    expect(server.requests.filter((request) => !request.startsWith('row '))).toHaveLength(2);
    expect(rowReads()).toBe(2);
  });

  it('of a pull request shows on a turn that has ended', async () => {
    const { result } = await open(ended);
    const link = 'https://example.test/pr/7';
    await pushJob({
      revision: 5,
      state: 'succeeded',
      conversation_state: 'idle',
      published_pr_url: link,
    });
    expect(result.current.job?.prUrl).toBe(link);
    expect(rowReads()).toBe(2);
  });

  it('of other conversations is no reason to read', async () => {
    await open(ended);
    act(() => receiveThreadChange({ id: 'other', revision: 1, title: 'Elsewhere' }));
    await pushJob({ id: 'other-job', thread_id: 'other', revision: 1, state: 'running' });
    expect(server.requests).toHaveLength(3);
  });

  /** The server moves `goal_revision` on every goal write. */
  const pushAt = (revision: number, second: number, goalRevision = 0) =>
    pushThread({
      revision,
      title: 'Fix it',
      title_source: 'manual',
      pinned_at: null,
      archived_at: null,
      deleted_at: null,
      updated_at: `2026-12-03T10:00:${String(second).padStart(2, '0')}Z`,
      goal_revision: goalRevision,
    });

  it('has the row read for a change of the conversation, not for an answer stored in it', async () => {
    act(() => setAgentPushLive(true));
    await open(runningTurn(1));
    // The first push has nothing to compare with.
    await pushAt(2, 0);
    expect(rowReads()).toBe(2);
    for (let answer = 1; answer <= 10; answer += 1) await pushAt(2 + answer, answer);
    expect(rowReads()).toBe(2);
    // A change that the push leaves out, such as its environment, keeps that time.
    await pushAt(13, 10);
    expect(rowReads()).toBe(3);
    await pushAt(14, 11, 1);
    expect(rowReads()).toBe(4);
  });

  it('has the row of a turn with a goal read for each write of the goal', async () => {
    act(() => setAgentPushLive(true));
    await open(runningTurn(1, { goal: goalView() }));
    await pushAt(2, 0, 2);
    for (let answer = 1; answer <= 10; answer += 1) await pushAt(2 + answer, answer, 2);
    expect(rowReads()).toBe(2);
    await pushAt(13, 11, 3);
    await pushAt(14, 12, 4);
    expect(rowReads()).toBe(4);
  });
});

describe('the row of the next turn', () => {
  const next = waitingTurn(2);
  const pushNext = () => pushJob({ id: 'job-2', revision: 2, state: 'queued' });

  it('is not drawn before its conversation is read', async () => {
    const { result, rerender } = await open(ended);
    server.jobs = [ended, next];
    const thread = hold('thread');
    rerender({ id: 'job-2' });
    await settle();
    await pushNext();
    expect(asked('row')).toEqual(['job-1', 'job-2', 'job-2']);
    expect(result.current.job?.id).toBe('job-1');
    expect(textsOf(result.current.trajectory)).toEqual(['One']);
    await thread.release();
    expect(result.current.job?.id).toBe('job-2');
    expect(result.current.job?.historyTurns?.map(({ jobId }) => jobId)).toEqual(['job-1']);
  });

  it('has the conversation read again when that failed', async () => {
    const { result, rerender } = await open(ended);
    server.jobs = [ended, next];
    answerOnce('thread', refusal(500));
    rerender({ id: 'job-2' });
    await settle();
    expect(result.current.job?.id).toBe('job-1');
    expect(result.current.error).toBe('Refused with 500');
    await pushNext();
    expect(result.current.job?.id).toBe('job-2');
    expect(result.current.error).toBeNull();
  });
});
