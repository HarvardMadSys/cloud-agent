// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import * as api from '@/lib/api/compute';
import type { ComputeServerSnapshot } from '@/lib/api/compute';
import { APIError } from '@/lib/utils/errors';
import { renewalPolicy } from '@/test/compute';
import { deferred } from '@/test/deferred';
import ComputeResources from './ComputeResources';

vi.mock('@/components/providers/AuthProvider', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/components/providers/AuthProvider')>()),
  useSignedInAccount: () => 'admin-1',
}));
vi.mock('@/lib/api/compute', async (original) => ({
  ...(await original<typeof import('@/lib/api/compute')>()),
  getComputeProviders: vi.fn(async () => ({
    providers: [],
    deployment_profiles: [],
    secret_store_configured: true,
  })),
  getComputeConnections: vi.fn(async () => ({ connections: [] })),
  getComputeServers: vi.fn(),
  getComputeOperations: vi.fn(),
}));
afterEach(cleanup);

const servers: ComputeServerSnapshot = {
  allocations: [
    {
      id: 'allocation-1',
      name: 'node-one',
      provider_id: 'existing_ssh',
      connection_id: null,
      state: 'ready',
      external_id: null,
      expires_at: null,
      observed_at: null,
      revision: 1,
      allowed_actions: [],
      blocked_reasons: [],
      nodes: [],
      policy: renewalPolicy(),
    },
  ],
  hosts: [],
  active_host: null,
  observed_at: '2026-12-22T00:00:00Z',
};

it('lists the servers before the operations have answered', async () => {
  const operations = deferred<Awaited<ReturnType<typeof api.getComputeOperations>>>();
  vi.mocked(api.getComputeOperations).mockReturnValueOnce(operations.promise);
  vi.mocked(api.getComputeServers).mockResolvedValueOnce(servers);
  render(<ComputeResources onHostsChanged={vi.fn()} />);
  expect(await screen.findByText('node-one')).toBeVisible();
  await act(async () => operations.resolve({ operations: [] }));
  expect(screen.getByText('node-one')).toBeVisible();
});

it('drops an answer still on its way when another read is refused', async () => {
  const late = deferred<ComputeServerSnapshot>();
  vi.mocked(api.getComputeServers).mockReturnValueOnce(late.promise);
  vi.mocked(api.getComputeOperations).mockRejectedValueOnce(
    new APIError('forbidden', 'Forbidden', 403),
  );
  const onInventory = vi.fn();
  render(<ComputeResources onHostsChanged={vi.fn()} onInventory={onInventory} />);
  await waitFor(() => expect(screen.getByRole('alert')).toBeInTheDocument());
  await act(async () => late.resolve(servers));
  expect(onInventory).not.toHaveBeenCalled();
  expect(screen.queryByText('node-one')).not.toBeInTheDocument();
});

it('says when the servers kept from the last visit were read, when they cannot be read again', async () => {
  vi.mocked(api.getComputeOperations).mockResolvedValue({ operations: [] });
  vi.mocked(api.getComputeServers).mockResolvedValueOnce(servers);
  const visit = render(<ComputeResources onHostsChanged={vi.fn()} />);
  await screen.findByText('node-one');
  await act(async () => {});
  visit.unmount();
  vi.mocked(api.getComputeServers).mockRejectedValueOnce(new Error('Out of reach'));
  render(<ComputeResources onHostsChanged={vi.fn()} />);
  expect(await screen.findByText('Out of reach')).toBeInTheDocument();
  expect(screen.getByText('node-one')).toBeInTheDocument();
  expect(screen.getByText(/^Last updated/)).not.toHaveTextContent('Not observed');
});
