// @vitest-environment jsdom
import {
  answerOnce,
  asked,
  endedTurn,
  hold,
  refusal,
  resetServer,
  serve,
  settle,
} from '@/test/turnReads';
import { act, cleanup, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { announceAgentSessionsChanged } from '@/lib/api/agentSessionEvents';
import { readAnswered } from '@/lib/api/serverReach';
import { APIError } from '@/lib/utils/errors';
import { getAgentJobGitMetadata } from '@/lib/api/agents';
import { useAgentJob } from '@/components/features/agents/reading/useAgentJob';
import { gitStatus } from '@/test/workspace';

const task = endedTurn(1);
const { id: JOB, thread_id: THREAD } = task;

async function open() {
  const { result } = renderHook(() => useAgentJob(JOB));
  await settle();
  return result;
}

beforeEach(() => {
  resetServer();
  serve([task]);
  vi.useFakeTimers();
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.mocked(getAgentJobGitMetadata).mockReset();
});

describe('a change of the conversation on screen', () => {
  it('refetches workspace metadata after a settled task metadata change', async () => {
    const changes = [{ code: ' M', path: 'example.py' }];
    vi.mocked(getAgentJobGitMetadata).mockResolvedValue(gitStatus({ changes }));
    const result = await open();
    expect(result.current.job?.diffFiles).toEqual(['example.py']);
    act(() => announceAgentSessionsChanged({ threadIds: [THREAD], title: 'Renamed task' }));
    await settle();
    expect(asked('row')).toHaveLength(2);
    expect(result.current.loading).toBe(false);
    expect(getAgentJobGitMetadata).toHaveBeenCalledTimes(2);
  });

  it('invalidates a deletion before the first detail response establishes the thread ID', async () => {
    const stale = hold('row');
    const result = await open();
    answerOnce('row', refusal(500));
    act(() => announceAgentSessionsChanged({ threadIds: [THREAD], deleted: true }));
    await settle();
    expect(result.current.error).toBe('Refused with 500');
    expect(asked('row')).toHaveLength(2);
    await stale.release();
    expect(result.current.job).toBeNull();
    expect(result.current.error).toBe('Refused with 500');
    expect(result.current.loading).toBe(false);
  });

  it.each([true, false])(
    'refreshes an early archive change to %s and ignores the stale response',
    async (archived) => {
      const archivedAt = '2026-09-10T00:00:00Z';
      const stale = hold('row');
      const result = await open();
      serve([{ ...task, archived_at: archived ? archivedAt : null }]);
      act(() => announceAgentSessionsChanged({ threadIds: [THREAD], archived }));
      await settle();
      await stale.release(() => ({ ...task, archived_at: archived ? null : archivedAt }));
      expect(result.current.job?.archivedAt).toBe(archived ? archivedAt : null);
      expect(result.current.loading).toBe(false);
      act(() => announceAgentSessionsChanged({ threadIds: ['unrelated'], deleted: true }));
      await settle();
      expect(asked('row')).toHaveLength(2);
      expect(result.current.job?.id).toBe(JOB);
    },
  );
});

describe('while the server does not answer', () => {
  const unreachable = () => Promise.reject(new APIError('NETWORK_ERROR', 'Failed to fetch'));

  it('keeps a turn loading, with no error, until a read is answered', async () => {
    answerOnce('row', unreachable);
    const result = await open();
    expect(result.current.loading).toBe(true);
    expect(result.current.error).toBeNull();

    act(() => readAnswered());
    await settle();
    expect(result.current.job?.id).toBe(JOB);
    expect(result.current.loading).toBe(false);
    expect(result.current.error).toBeNull();
  });

  it('keeps the turn on screen, with no error, when its refresh goes unanswered', async () => {
    const result = await open();
    answerOnce('row', unreachable);
    act(() => result.current.reload());
    await settle();
    expect(asked('row')).toHaveLength(2);
    expect(result.current.job?.id).toBe(JOB);
    expect(result.current.error).toBeNull();
  });
});
