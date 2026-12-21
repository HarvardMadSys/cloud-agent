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
  type AgentThreadApi,
} from '@/lib/api/agents';
import { APIError } from '@/lib/utils/errors';
import { useAgentJob } from './useAgentJob';
import { jobRow } from '@/test/agentJobs';

vi.mock('@/lib/api/agents', () => ({
  getAgentJob: vi.fn(),
  getAgentJobGitMetadata: vi.fn(),
  getAgentJobThread: vi.fn(),
  listAllAgentThreadEvents: vi.fn(),
  streamAgentJob: vi.fn(),
}));

// What the API answers for a turn that never existed, was deleted, or is
// another account's: the same refusal for all three.
const notThere = (id: string) => new APIError('not_found', `No such agent job: ${id}`, 404);

const finished = jobRow({
  id: 'ajob_seen',
  thread_id: 'athr_seen',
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

beforeEach(() => {
  vi.mocked(getAgentJobGitMetadata).mockResolvedValue({
    available: false,
  } as Awaited<ReturnType<typeof getAgentJobGitMetadata>>);
  vi.mocked(listAllAgentThreadEvents).mockResolvedValue([]);
  vi.mocked(streamAgentJob).mockImplementation(() => new Promise(() => undefined));
});
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

it('reads a turn that is not there as not found, not as a failure to retry', async () => {
  vi.mocked(getAgentJob).mockRejectedValue(notThere('ajob_other_account'));
  vi.mocked(getAgentJobThread).mockResolvedValue(null);

  const { result } = renderHook(() => useAgentJob('ajob_other_account'));

  await waitFor(() => expect(result.current.loading).toBe(false));
  expect(result.current.job).toBeNull();
  expect(result.current.error).toBeNull();
});

it('drops the turn on screen once a refresh finds it gone', async () => {
  vi.mocked(getAgentJob).mockResolvedValue(finished);
  vi.mocked(getAgentJobThread).mockResolvedValue({
    thread_id: finished.thread_id,
    jobs: [finished],
    messages: [],
  } as AgentThreadApi);
  const { result } = renderHook(() => useAgentJob(finished.id));
  await waitFor(() => expect(result.current.job?.id).toBe(finished.id));

  vi.mocked(getAgentJob).mockRejectedValue(notThere(finished.id));
  vi.mocked(getAgentJobThread).mockResolvedValue(null);
  act(() => result.current.reload());

  await waitFor(() => expect(result.current.job).toBeNull());
  expect(result.current.loading).toBe(false);
  expect(result.current.error).toBeNull();
});

it('still reports any other failure, which a retry can get past', async () => {
  vi.mocked(getAgentJob).mockRejectedValue(
    new APIError('SERVER_ERROR', 'HTTP 500: Internal Server Error', 500),
  );
  vi.mocked(getAgentJobThread).mockResolvedValue(null);

  const { result } = renderHook(() => useAgentJob('ajob_seen'));

  await waitFor(() => expect(result.current.loading).toBe(false));
  expect(result.current.job).toBeNull();
  expect(result.current.error).toBe('could not load the task');
});

it('keeps loading, with no error, while the edge answers in the server’s place', async () => {
  // The edge's own 503 page: the control plane did not answer, so the page
  // waits for it (`serverReach.ts`) instead of saying the task failed to load.
  vi.mocked(getAgentJob).mockRejectedValue(
    new APIError('SERVICE_UNAVAILABLE', 'HTTP 503: Service Unavailable', 503),
  );
  vi.mocked(getAgentJobThread).mockResolvedValue(null);

  const { result } = renderHook(() => useAgentJob('ajob_seen'));

  await waitFor(() => expect(getAgentJob).toHaveBeenCalled());
  await act(async () => {});
  expect(result.current.loading).toBe(true);
  expect(result.current.job).toBeNull();
  expect(result.current.error).toBeNull();
});
