// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import * as api from '@/lib/api/compute';
import type { ComputeAllocation } from '@/lib/api/compute';
import { allocationFields, connectionFields, operationFields, renewalPolicy } from '@/test/compute';
import ComputeResources from './ComputeResources';
import SshKeyName from './SshKeyName';

vi.mock('@/lib/api/compute', async (original) => ({
  ...(await original<typeof import('@/lib/api/compute')>()),
  getComputeProviders: vi.fn(),
  getComputeConnections: vi.fn(),
  getComputeServers: vi.fn(),
  getComputeOperations: vi.fn(),
}));

const MINUTE = 60_000;
const fromNow = (minutes: number) => new Date(Date.now() + minutes * MINUTE).toISOString();
const pass = (ms: number) => act(async () => vi.advanceTimersByTimeAsync(ms));

function server(name: string, over: Partial<ComputeAllocation>): ComputeAllocation {
  return {
    ...allocationFields,
    id: name,
    name,
    provider_id: 'cloudlab',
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
    ...over,
  };
}

/** The page's first reads answer; every poll after them fails. */
async function showThenFail() {
  const allocations = [
    server('leased', { expires_at: fromNow(61) }),
    server('starting', { state: 'pending', created_at: fromNow(-6) }),
  ];
  vi.mocked(api.getComputeProviders).mockResolvedValueOnce({
    revision: 0,
    ssh_connection_id: null,
    providers: [],
    deployment_profiles: [],
    secret_store_configured: true,
  });
  vi.mocked(api.getComputeConnections).mockResolvedValueOnce({ connections: [] });
  vi.mocked(api.getComputeServers).mockResolvedValueOnce({
    allocations,
    hosts: [],
    active_host: null,
    observed_at: fromNow(0),
  });
  vi.mocked(api.getComputeOperations).mockResolvedValueOnce({
    operations: [
      {
        ...operationFields,
        id: 'operation-1',
        request_id: 'request-1',
        kind: 'provision',
        allocation_id: 'starting',
        state: 'running',
        step: 'acquire',
        message: '',
        created_at: fromNow(-6),
        updated_at: fromNow(-6),
        allowed_actions: [],
        blocked_reasons: [],
      },
    ],
  });
  render(<ComputeResources onHostsChanged={vi.fn()} />);
  await pass(0);
  // The first failure draws the page once more, for its message.
  await pass(10_000);
  expect(screen.getByText('Service unavailable')).toBeVisible();
}

beforeEach(() => {
  vi.useFakeTimers();
  for (const read of [
    api.getComputeProviders,
    api.getComputeConnections,
    api.getComputeServers,
    api.getComputeOperations,
  ])
    vi.mocked(read).mockRejectedValue(new Error('Service unavailable'));
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.resetAllMocks();
});

const row = (name: string) => within(screen.getByRole('row', { name }));

it('counts a lease down while the polls fail, in amber from its last hour', async () => {
  await showThenFail();
  expect(row('leased').getByText('1h 1m left')).not.toHaveClass('text-status-warning');
  await pass(2 * MINUTE);
  expect(row('leased').getByText('59m left')).toHaveClass('text-status-warning');
  await pass(60 * MINUTE);
  expect(row('leased').getByText('Deadline passed')).toHaveClass('text-status-warning');
});

it('counts how long a server has been starting while the polls fail', async () => {
  await showThenFail();
  expect(row('starting').getByText('Creating · started 6 min ago')).toBeVisible();
  await pass(2 * MINUTE);
  expect(row('starting').getByText('Creating · started 8 min ago')).toBeVisible();
});

it('counts in an open server’s panel while the polls fail', async () => {
  await showThenFail();
  fireEvent.click(screen.getByRole('button', { name: 'Manage starting' }));
  const starting = within(screen.getByRole('dialog', { name: 'starting' }));
  expect(starting.getByText('Creating · started 6 min ago')).toBeVisible();
  await pass(2 * MINUTE);
  expect(starting.getByText('Creating · started 8 min ago')).toBeVisible();
  fireEvent.click(starting.getByRole('button', { name: 'Close panel' }));

  fireEvent.click(screen.getByRole('button', { name: 'Manage leased' }));
  const leased = within(screen.getByRole('dialog', { name: 'leased' }));
  expect(leased.getByText('59m remaining')).toBeInTheDocument();
  await pass(60 * MINUTE);
  expect(leased.getByText('Deadline passed')).toBeInTheDocument();
});

it('counts how long an open operation has run while the polls fail', async () => {
  await showThenFail();
  fireEvent.click(screen.getByRole('button', { name: /Activity/ }));
  fireEvent.click(
    within(screen.getByRole('dialog', { name: 'Server activity' })).getByRole('button', {
      name: /provision|starting/i,
    }),
  );
  const details = within(screen.getByRole('dialog', { name: 'Resource operation' }));
  expect(details.getByText(/^Started 6 min ago/)).toBeVisible();
  await pass(2 * MINUTE);
  expect(details.getByText(/^Started 8 min ago/)).toBeVisible();
});

it('counts how long ago an SSH key was added', async () => {
  render(
    <SshKeyName
      sshKey={{
        ...connectionFields,
        id: 'key',
        name: 'Key',
        provider_id: 'existing_ssh',
        configuration: {},
        status: 'verified',
        masked_summary: '',
        revision: 1,
        blocked_reasons: [],
        created_at: fromNow(-6),
      }}
    />,
  );
  expect(screen.getByText('6m ago')).toBeVisible();
  await pass(2 * MINUTE);
  expect(screen.getByText('8m ago')).toBeVisible();
});
