// @vitest-environment jsdom
import { liveTurn, serveTurn } from '@/test/turnReads';
import '@testing-library/jest-dom/vitest';
import { act, cleanup, renderHook, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { getAgentJob, getAgentJobThread } from '@/lib/api/agents';
import { APIError } from '@/lib/utils/errors';
import { useAgentJob } from './useAgentJob';

// The same refusal for a turn that never existed, was deleted, or is another account's.
const notThere = (id: string) => new APIError('not_found', `No such agent job: ${id}`, 404);

const finished = liveTurn({ state: 'succeeded', current_attempt_id: null });

afterEach(() => {
  cleanup();
  vi.resetAllMocks();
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
  serveTurn(finished);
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

  const { result } = renderHook(() => useAgentJob('live-job'));

  await waitFor(() => expect(result.current.loading).toBe(false));
  expect(result.current.job).toBeNull();
  expect(result.current.error).toBe('could not load the task');
});

it('keeps loading, with no error, while the edge answers in the server’s place', async () => {
  // The edge's 503 page: the control plane did not answer, so the page waits for it.
  vi.mocked(getAgentJob).mockRejectedValue(
    new APIError('SERVICE_UNAVAILABLE', 'HTTP 503: Service Unavailable', 503),
  );
  vi.mocked(getAgentJobThread).mockResolvedValue(null);

  const { result } = renderHook(() => useAgentJob('live-job'));

  await waitFor(() => expect(getAgentJob).toHaveBeenCalled());
  await act(async () => {});
  expect(result.current.loading).toBe(true);
  expect(result.current.job).toBeNull();
  expect(result.current.error).toBeNull();
});
