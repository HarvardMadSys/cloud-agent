// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, it, expect, vi } from 'vitest';
import { renewalPolicy } from '@/test/compute';
import ComputeResources from './ComputeResources';

// The Sandboxes host column links to /admin/hosts?server=<allocation id>.
vi.mock('@/lib/api/compute', async (original) => ({
  ...(await original<typeof import('@/lib/api/compute')>()),
  getComputeProviders: vi.fn(async () => ({
    providers: [],
    deployment_profiles: [],
    secret_store_configured: true,
  })),
  getComputeConnections: vi.fn(async () => ({ connections: [] })),
  getComputeServers: vi.fn(async () => ({
    allocations: [
      {
        id: 'resource-a',
        name: 'CloudLab experiment',
        provider_id: 'cloudlab',
        connection_id: 'cloudlab-account',
        ssh_connection_id: 'ssh-account',
        state: 'ready',
        external_id: 'experiment-a',
        expires_at: '2026-10-05T08:00:00Z',
        observed_at: '2026-10-04T08:00:00Z',
        revision: 2,
        allowed_actions: ['policy', 'extend', 'retire'],
        blocked_reasons: [],
        nodes: [{ id: 'node-a', name: 'node 1', hosts: ['host-a'] }],
        policy: renewalPolicy(),
      },
    ],
    hosts: [],
    active_host: null,
    observed_at: '2026-10-04T08:00:00Z',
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
  window.history.replaceState(null, '', '/admin/hosts');
});

it('opens the server a link names once the inventory arrives', async () => {
  window.history.replaceState(null, '', '/admin/hosts?server=resource-a');
  render(<ComputeResources onHostsChanged={vi.fn()} />);
  expect(await screen.findByRole('dialog', { name: 'CloudLab experiment' })).toBeInTheDocument();
});

it('opens nothing for a link to a server the inventory does not hold', async () => {
  window.history.replaceState(null, '', '/admin/hosts?server=gone');
  render(<ComputeResources onHostsChanged={vi.fn()} />);
  await screen.findByRole('table', { name: 'Server inventory' });
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
});
