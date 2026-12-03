// @vitest-environment jsdom
import { act, cleanup, render, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import * as api from '@/lib/api/compute';
import ComputeResources from './ComputeResources';

vi.mock('@/lib/api/compute', async (original) => ({
  ...(await original<typeof import('@/lib/api/compute')>()),
  getComputeProviders: vi.fn(async () => ({
    providers: [],
    deployment_profiles: [],
    secret_store_configured: true,
  })),
  getComputeConnections: vi.fn(async () => ({ connections: [] })),
  getComputeServers: vi.fn(async () => ({
    allocations: [],
    hosts: [],
    active_host: null,
    observed_at: null,
  })),
  getComputeOperations: vi.fn(async () => ({ operations: [] })),
  getComputeAutomaticSetup: vi.fn(async () => ({
    available: false,
    deployment_sha: null,
    blocked_reasons: [],
  })),
}));
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

const reads = [
  api.getComputeProviders,
  api.getComputeConnections,
  api.getComputeServers,
  api.getComputeOperations,
];

it('reads nothing on its ten-second tick while the page is hidden', async () => {
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] });
  const hidden = vi.spyOn(document, 'hidden', 'get').mockReturnValue(true);
  render(<ComputeResources onHostsChanged={vi.fn()} />);
  await waitFor(() => expect(api.getComputeOperations).toHaveBeenCalledOnce());

  await act(async () => vi.advanceTimersByTimeAsync(60_000));
  for (const read of reads) expect(read).toHaveBeenCalledOnce();

  hidden.mockReturnValue(false);
  await act(async () => vi.advanceTimersByTimeAsync(10_000));
  for (const read of reads) expect(read).toHaveBeenCalledTimes(2);
  hidden.mockRestore();
});
