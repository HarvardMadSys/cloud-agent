// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import * as api from '@/lib/api/compute';
import type { ComputeServerSnapshot } from '@/lib/api/compute';
import { STALLED_READ_MS } from '../pollRead';
import { deferred } from '@/test/deferred';
import ComputeResources from './ComputeResources';
import { PROVIDERS_UNREAD } from './InventoryActions';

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
vi.mock('./AddComputeServer', () => ({
  default: ({ onOperation }: { onOperation: (operation: unknown) => void }) => (
    <button
      type="button"
      onClick={() =>
        onOperation({
          id: 'operation-1',
          kind: 'provision',
          state: 'running',
          allocation_id: null,
          allowed_actions: [],
          blocked_reasons: [],
        })
      }
    >
      Submit server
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

it('stops offering Add server when a later read of the providers fails, and says where to retry', async () => {
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] });
  const hidden = vi.spyOn(document, 'hidden', 'get').mockReturnValue(false);
  vi.mocked(api.getComputeProviders).mockResolvedValueOnce({
    providers: [{ id: 'existing_ssh', label: 'Existing server' } as never],
    deployment_profiles: [],
    secret_store_configured: true,
  });
  render(<ComputeResources onHostsChanged={vi.fn()} />);
  const add = () => screen.getByRole('button', { name: 'Add server' });
  await waitFor(() => expect(add()).toHaveClass('ui-button-primary'));

  vi.mocked(api.getComputeProviders).mockRejectedValueOnce(new Error('Providers unavailable'));
  await act(async () => vi.advanceTimersByTimeAsync(10_000));
  expect(add()).toHaveAttribute('aria-disabled', 'true');
  expect(add()).toHaveAccessibleDescription(PROVIDERS_UNREAD);
  // The control the reason names is there, under the button.
  const retry = screen.getByRole('button', { name: 'Refresh resource state' });
  expect(add().compareDocumentPosition(retry) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  hidden.mockRestore();
});

function snapshot(observedAt: string): ComputeServerSnapshot {
  return { allocations: [], hosts: [], active_host: null, observed_at: observedAt };
}

it('waits for a read slower than its tick, and shows its answer', async () => {
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval', 'performance'] });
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
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval', 'performance'] });
  vi.mocked(api.getComputeServers)
    .mockReturnValueOnce(deferred<ComputeServerSnapshot>().promise)
    .mockResolvedValueOnce(snapshot('next'));
  const onInventory = vi.fn();
  render(<ComputeResources onHostsChanged={vi.fn()} onInventory={onInventory} />);
  await act(async () => vi.advanceTimersByTimeAsync(STALLED_READ_MS));
  for (const read of reads) expect(read).toHaveBeenCalledTimes(2);
  expect(vi.mocked(api.getComputeServers).mock.calls[0][0]?.aborted).toBe(true);
  expect(onInventory).toHaveBeenCalledExactlyOnceWith(snapshot('next'));
});

it('reads again after a change rather than wait for a read sent before it', async () => {
  const before = deferred<ComputeServerSnapshot>();
  vi.mocked(api.getComputeProviders).mockResolvedValueOnce({
    providers: [{ id: 'existing_ssh', label: 'Existing server' } as never],
    deployment_profiles: [],
    secret_store_configured: true,
  });
  vi.mocked(api.getComputeServers)
    .mockReturnValueOnce(before.promise)
    .mockResolvedValueOnce(snapshot('after'));
  const onInventory = vi.fn();
  render(<ComputeResources onHostsChanged={vi.fn()} onInventory={onInventory} />);
  const add = screen.getByRole('button', { name: 'Add server' });
  await waitFor(() => expect(add).toHaveClass('ui-button-primary'));
  fireEvent.click(add);
  fireEvent.click(await screen.findByRole('button', { name: 'Submit server' }));

  await waitFor(() => expect(onInventory).toHaveBeenCalledExactlyOnceWith(snapshot('after')));
  expect(vi.mocked(api.getComputeServers).mock.calls[0][0]?.aborted).toBe(true);
  await act(async () => before.resolve(snapshot('before')));
  expect(onInventory).toHaveBeenCalledOnce();
});

it('cancels its reads when it is closed', async () => {
  vi.mocked(api.getComputeServers).mockReturnValueOnce(deferred<ComputeServerSnapshot>().promise);
  const { unmount } = render(<ComputeResources onHostsChanged={vi.fn()} />);
  const signals = () =>
    reads.map((read) => {
      const sent: unknown[] = vi.mocked(read).mock.calls[0];
      return sent.find((arg) => arg instanceof AbortSignal);
    });
  expect(signals().map((signal) => signal?.aborted)).toEqual([false, false, false, false]);
  unmount();
  expect(signals().map((signal) => signal?.aborted)).toEqual([true, true, true, true]);
});
