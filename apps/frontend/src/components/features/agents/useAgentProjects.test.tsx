// @vitest-environment jsdom
import { act, cleanup, renderHook, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { listAgentProjects } from '@/lib/api/agents';
import { announceAgentSessionsChanged } from '@/lib/api/agentSessionEvents';
import { readAnswered } from '@/lib/api/serverReach';
import { APIError } from '@/lib/utils/errors';
import { useAgentProjects } from './useAgentProjects';

vi.mock('@/lib/api/agents', () => ({ listAgentProjects: vi.fn() }));

afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

describe('the projects', () => {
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
