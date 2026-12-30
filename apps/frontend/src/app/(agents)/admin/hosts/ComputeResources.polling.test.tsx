// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import * as api from '@/lib/api/compute';
import type { ComputeServerSnapshot } from '@/lib/api/compute';
import { STALLED_READ_MS } from '@/lib/usePoll';
import { deferred } from '@/test/deferred';
import { fakePollTimers } from '@/test/pollTimers';
import { setPageHidden } from '@/test/pageVisibility';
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
vi.mock('./OperationsDrawer', () => ({
  OperationsDrawer: ({
    inventory,
  }: {
    inventory: { keepOperation: (operation: unknown) => void };
  }) => (
    <button
      type="button"
      onClick={() =>
        inventory.keepOperation({
          id: 'operation-1',
          kind: 'provision',
          state: 'running',
          allocation_id: null,
          allowed_actions: [],
          blocked_reasons: [],
        })
      }
    >
      Cancel
    </button>
  ),
}));
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.clearAllMocks();
});

const reads = [
  api.getComputeProviders,
  api.getComputeConnections,
  api.getComputeServers,
  api.getComputeOperations,
];

it('reads nothing while the page is hidden, and each list once when it is shown again', async () => {
  fakePollTimers();
  setPageHidden(true);
  render(<ComputeResources onHostsChanged={vi.fn()} />);
  await waitFor(() => expect(api.getComputeOperations).toHaveBeenCalledOnce());

  await act(async () => vi.advanceTimersByTimeAsync(60_000));
  for (const read of reads) expect(read).toHaveBeenCalledOnce();

  await act(async () => setPageHidden(false));
  for (const read of reads) expect(read).toHaveBeenCalledTimes(2);
  await act(async () => vi.advanceTimersByTimeAsync(10_000));
  for (const read of reads) expect(read).toHaveBeenCalledTimes(3);
});

function snapshot(observedAt: string): ComputeServerSnapshot {
  return { allocations: [], hosts: [], active_host: null, observed_at: observedAt };
}

it('waits for a read slower than its tick, and shows its answer', async () => {
  fakePollTimers();
  const slow = deferred<ComputeServerSnapshot>();
  vi.mocked(api.getComputeServers).mockReturnValueOnce(slow.promise);
  const onInventory = vi.fn();
  render(<ComputeResources onHostsChanged={vi.fn()} onInventory={onInventory} />);
  await act(async () => vi.advanceTimersByTimeAsync(STALLED_READ_MS - 1));
  for (const read of reads) expect(read).toHaveBeenCalledOnce();

  await act(async () => slow.resolve(snapshot('slow')));
  expect(onInventory).toHaveBeenCalledExactlyOnceWith(snapshot('slow'));
  await act(async () => vi.advanceTimersByTimeAsync(10_000));
  for (const read of reads) expect(read).toHaveBeenCalledTimes(2);
});

it('replaces a read that has not answered within the limit', async () => {
  fakePollTimers();
  vi.mocked(api.getComputeServers)
    .mockReturnValueOnce(deferred<ComputeServerSnapshot>().promise)
    .mockResolvedValueOnce(snapshot('next'));
  const onInventory = vi.fn();
  render(<ComputeResources onHostsChanged={vi.fn()} onInventory={onInventory} />);
  await act(async () => vi.advanceTimersByTimeAsync(STALLED_READ_MS));
  for (const read of reads) expect(read).toHaveBeenCalledTimes(2);
  expect(onInventory).toHaveBeenCalledExactlyOnceWith(snapshot('next'));
});

it('reads again after a change rather than wait for a read sent before it', async () => {
  const before = deferred<ComputeServerSnapshot>();
  vi.mocked(api.getComputeServers)
    .mockReturnValueOnce(before.promise)
    .mockResolvedValueOnce(snapshot('after'));
  const onInventory = vi.fn();
  render(<ComputeResources onHostsChanged={vi.fn()} onInventory={onInventory} />);
  fireEvent.click(screen.getByRole('button', { name: 'Operations' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Cancel' }));

  await waitFor(() => expect(onInventory).toHaveBeenCalledExactlyOnceWith(snapshot('after')));
  await act(async () => before.resolve(snapshot('before')));
  expect(onInventory).toHaveBeenCalledOnce();
});
