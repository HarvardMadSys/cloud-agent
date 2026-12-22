// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, renderHook, waitFor } from '@testing-library/react';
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
import { openTask, resetTaskOpenings } from './taskOpening';
import { useAgentJob } from './useAgentJob';
import { jobRow } from '@/test/agentJobs';

vi.mock('@/lib/api/agents', () => ({
  getAgentJob: vi.fn(),
  getAgentJobGitMetadata: vi.fn(),
  getAgentJobThread: vi.fn(),
  listAllAgentThreadEvents: vi.fn(),
  streamAgentJob: vi.fn(),
}));

const finished = jobRow({
  id: 'ajob_left',
  thread_id: 'athr_left',
  turn_no: 1,
  revision: 1,
  task_prompt: 'Fix it',
  title: 'Fix it',
  title_source: 'manual',
  runtime: 'codex',
  model: 'model',
  state: 'succeeded',
  current_attempt_id: null,
});
const thread = {
  thread_id: finished.thread_id,
  jobs: [finished],
  messages: [],
} as AgentThreadApi;

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((yes) => {
    resolve = yes;
  });
  return { promise, resolve };
}

beforeEach(() => {
  resetTaskOpenings();
  vi.mocked(getAgentJobGitMetadata).mockResolvedValue({
    available: false,
  } as Awaited<ReturnType<typeof getAgentJobGitMetadata>>);
  vi.mocked(getAgentJobThread).mockResolvedValue(thread);
  vi.mocked(listAllAgentThreadEvents).mockResolvedValue([]);
  vi.mocked(streamAgentJob).mockImplementation(() => new Promise(() => undefined));
});
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

it('reads nothing more for a task once the owner has clicked another', async () => {
  const row = deferred<AgentJobApi>();
  vi.mocked(getAgentJob).mockReturnValue(row.promise);
  const { result } = renderHook(() => useAgentJob(finished.id));

  // The click on another row, before this task's row has answered and before
  // the route has moved.
  act(() => openTask({ jobId: 'ajob_next', title: 'Next task' }));
  await act(async () => row.resolve(finished));

  expect(listAllAgentThreadEvents).not.toHaveBeenCalled();
  expect(getAgentJobGitMetadata).not.toHaveBeenCalled();
  expect(result.current.job).toBeNull();
  // The page draws the next task's opening; "not found" must not show under it.
  expect(result.current.loading).toBe(true);
});

it('reads a task whose own opening is the one under way', async () => {
  act(() => openTask({ jobId: finished.id, title: 'Fix it' }));
  vi.mocked(getAgentJob).mockResolvedValue(finished);

  const { result } = renderHook(() => useAgentJob(finished.id));

  await waitFor(() => expect(result.current.loading).toBe(false));
  expect(result.current.job?.id).toBe(finished.id);
  expect(listAllAgentThreadEvents).toHaveBeenCalledOnce();
});

it('reads a task reached while an earlier opening of another never settled', async () => {
  // Clicked, then left with the browser's Back before its page mounted.
  act(() => openTask({ jobId: 'ajob_abandoned', title: 'Abandoned' }));
  vi.mocked(getAgentJob).mockResolvedValue(finished);

  const { result } = renderHook(() => useAgentJob(finished.id));

  await waitFor(() => expect(result.current.job?.id).toBe(finished.id));
  expect(listAllAgentThreadEvents).toHaveBeenCalledOnce();
});
