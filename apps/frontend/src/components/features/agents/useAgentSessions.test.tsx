// @vitest-environment jsdom
import { act, cleanup, renderHook, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { announceAgentSessionsChanged } from '@/lib/api/agentSessionEvents';
import { readAnswered } from '@/lib/api/serverReach';
import { APIError } from '@/lib/utils/errors';
import {
  getAgentJob,
  getAgentJobGitMetadata,
  getAgentJobThread,
  listAllAgentThreadEvents,
  listAgentProjects,
  type AgentJobApi,
} from '@/lib/api/agents';
import { useAgentJob } from './useAgentJob';
import { useAgentProjects } from './useAgentProjects';
import { jobRow } from '@/test/agentJobs';

vi.mock('@/lib/api/agents', () => ({
  listAgentProjects: vi.fn(),
  getAgentJob: vi.fn(),
  getAgentJobThread: vi.fn(),
  listAllAgentThreadEvents: vi.fn(),
  getAgentJobGitMetadata: vi.fn(),
}));

function job(id: string): AgentJobApi {
  return jobRow({
    id,
    thread_id: `thread-${id}`,
    task_prompt: id,
    repo: 'owner/repo',
    state: 'succeeded',
  });
}

function pending<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((done) => {
    resolve = done;
  });
  return { promise, resolve };
}

beforeEach(() => {
  vi.mocked(getAgentJobThread).mockResolvedValue({
    thread_id: 'thread-first',
    jobs: [],
    messages: [],
  });
  vi.mocked(listAllAgentThreadEvents).mockResolvedValue([]);
  vi.mocked(getAgentJobGitMetadata).mockRejectedValue(new Error('No workspace'));
});

afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

describe('session mutations across active history caches', () => {
  it('refetches workspace metadata after a settled task metadata change', async () => {
    const settled = job('first');
    vi.mocked(getAgentJob).mockResolvedValue(settled);
    vi.mocked(getAgentJobGitMetadata).mockResolvedValue({
      available: true,
      revision: 'a'.repeat(64),
      branch: 'agent/first',
      changes: [{ code: ' M', path: 'example.py' }],
      change_count: 1,
    });
    const { result } = renderHook(() => useAgentJob('first'));
    await waitFor(() => expect(result.current.job?.diffFiles).toEqual(['example.py']));
    act(() => announceAgentSessionsChanged({ threadIds: ['thread-first'], title: 'Renamed task' }));
    await waitFor(() => expect(getAgentJob).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(result.current.job?.diffFileDetails).toEqual([]);
    expect(getAgentJobGitMetadata).toHaveBeenCalledTimes(2);
  });

  it('invalidates a deletion before the first detail response establishes the thread ID', async () => {
    const stale = pending<AgentJobApi>();
    vi.mocked(getAgentJob)
      .mockReturnValueOnce(stale.promise)
      .mockRejectedValue(new Error('Session no longer available'));
    const { result } = renderHook(() => useAgentJob('first'));
    act(() => announceAgentSessionsChanged({ threadIds: ['thread-first'], deleted: true }));
    await waitFor(() => expect(result.current.error).toBe('Session no longer available'));
    expect(getAgentJob).toHaveBeenCalledTimes(2);
    await act(async () => stale.resolve(job('first')));
    expect(result.current.job).toBeNull();
    expect(result.current.error).toBe('Session no longer available');
    expect(result.current.loading).toBe(false);
  });

  it.each([true, false])(
    'refreshes an early archive change to %s and ignores the stale response',
    async (archived) => {
      const stale = pending<AgentJobApi>();
      const archivedAt = '2026-09-10T00:00:00Z';
      vi.mocked(getAgentJob)
        .mockReturnValueOnce(stale.promise)
        .mockResolvedValue({ ...job('first'), archived_at: archived ? archivedAt : null });
      const { result } = renderHook(() => useAgentJob('first'));
      act(() => announceAgentSessionsChanged({ threadIds: ['thread-first'], archived }));
      await waitFor(() => expect(result.current.job?.id).toBe('first'));
      await act(async () =>
        stale.resolve({ ...job('first'), archived_at: archived ? null : archivedAt }),
      );
      expect(result.current.job?.archivedAt).toBe(archived ? archivedAt : null);
      expect(result.current.loading).toBe(false);
      act(() => announceAgentSessionsChanged({ threadIds: ['thread-unrelated'], deleted: true }));
      expect(getAgentJob).toHaveBeenCalledTimes(2);
      expect(result.current.job?.id).toBe('first');
    },
  );

  it('refreshes project totals after restoring an older session', async () => {
    vi.mocked(listAgentProjects)
      .mockResolvedValueOnce([
        { repo: 'owner/repo', task_count: 1, active_count: 0, last_activity_at: null },
      ])
      .mockResolvedValue([
        { repo: 'owner/repo', task_count: 2, active_count: 0, last_activity_at: null },
      ]);
    const { result } = renderHook(() => useAgentProjects());
    await waitFor(() => expect(result.current.projects[0]?.task_count).toBe(1));
    act(() => announceAgentSessionsChanged({ threadIds: ['thread-older'], archived: false }));
    await waitFor(() => expect(result.current.projects[0].task_count).toBe(2));
  });
});

describe('while the server does not answer', () => {
  const unanswered = () => new APIError('NETWORK_ERROR', 'Failed to fetch');

  it('keeps a turn loading, with no error, until a read is answered', async () => {
    vi.mocked(getAgentJob).mockRejectedValueOnce(unanswered()).mockResolvedValue(job('first'));
    const { result } = renderHook(() => useAgentJob('first'));
    await waitFor(() => expect(getAgentJob).toHaveBeenCalledTimes(1));
    await act(async () => {});
    expect(result.current.loading).toBe(true);
    expect(result.current.error).toBeNull();

    act(() => readAnswered());
    await waitFor(() => expect(result.current.job?.id).toBe('first'));
    expect(result.current.loading).toBe(false);
    expect(result.current.error).toBeNull();
  });

  it('keeps the turn on screen, with no error, when its refresh goes unanswered', async () => {
    vi.mocked(getAgentJob).mockResolvedValueOnce(job('first')).mockRejectedValueOnce(unanswered());
    const { result } = renderHook(() => useAgentJob('first'));
    await waitFor(() => expect(result.current.loading).toBe(false));
    act(() => result.current.reload());
    await waitFor(() => expect(getAgentJob).toHaveBeenCalledTimes(2));
    await act(async () => {});
    expect(result.current.job?.id).toBe('first');
    expect(result.current.error).toBeNull();
  });

  it('keeps the projects loading, with no error, and reads them once a read is answered', async () => {
    const projects = [
      { repo: 'owner/repo', task_count: 1, active_count: 0, last_activity_at: null },
    ];
    vi.mocked(listAgentProjects)
      .mockRejectedValueOnce(new APIError('SERVICE_UNAVAILABLE', 'HTTP 502', 502))
      .mockResolvedValue(projects);
    const { result } = renderHook(() => useAgentProjects());
    await act(async () => {});
    expect(result.current.loading).toBe(true);
    expect(result.current.error).toBeNull();

    act(() => readAnswered());
    await waitFor(() => expect(result.current.projects).toHaveLength(1));
    expect(result.current.loading).toBe(false);
  });

  it('says in the reader’s words why the projects failed when the server answered', async () => {
    vi.mocked(listAgentProjects).mockRejectedValue(new APIError('SERVER_ERROR', 'HTTP 500', 500));
    const { result } = renderHook(() => useAgentProjects());
    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(result.current.error).toEqual({ key: 'sidebar.projectsFailed' });
  });
});
