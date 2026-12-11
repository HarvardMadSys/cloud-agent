// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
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
  saveComputeConnection: vi.fn(),
  validateComputeConnection: vi.fn(),
  createAutomaticComputeSetup: vi.fn(),
}));
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

describe('deployment management entry into server setup', () => {
  it('opens Server setup from the deployment management link', async () => {
    window.history.replaceState(null, '', '/admin/hosts#compute-setup');
    try {
      render(<ComputeResources onHostsChanged={vi.fn()} />);
      const panel = await screen.findByRole('dialog', { name: 'Server setup' });
      expect(panel).toBeVisible();
      expect(within(panel).getByRole('heading', { name: 'Server setup' })).toBeVisible();
      fireEvent.click(within(panel).getByRole('button', { name: /close/i }));
      expect(screen.queryByRole('dialog', { name: 'Server setup' })).not.toBeInTheDocument();
      expect(window.location.hash).toBe('');
    } finally {
      window.history.replaceState(null, '', '/');
    }
  });

  // No other page adds an SSH key before a server setup exists.
  it("adds a fresh deployment's control-plane SSH key in Server setup", async () => {
    vi.mocked(api.getComputeProviders).mockResolvedValue({
      providers: [
        {
          id: 'existing_ssh',
          label: 'Existing SSH server',
          modes: ['attach'],
          capabilities: {},
          fields: [],
          connection_fields: [
            { key: 'known_hosts', label: 'Verified host keys', type: 'textarea' },
          ],
          secret_label: 'SSH private key',
        },
      ],
      deployment_profiles: [],
      secret_store_configured: true,
    });
    vi.mocked(api.getComputeAutomaticSetup).mockResolvedValue({
      available: true,
      deployment_sha: 'c'.repeat(40),
      blocked_reasons: [],
      machine_defaults: { control: { address: 'control.example.org' } },
    });
    const key = {
      id: 'new-key',
      name: 'Control-plane key',
      provider_id: 'existing_ssh',
      configuration: { known_hosts: 'control.example.org ssh-ed25519 AAAAC3Nza' },
      status: 'verified',
      masked_summary: 'SSH private key configured',
      revision: 2,
      blocked_reasons: [],
    };
    vi.mocked(api.saveComputeConnection).mockImplementation(async () => {
      vi.mocked(api.getComputeConnections).mockResolvedValue({ connections: [key] });
      return { connection: { ...key, status: 'unverified', revision: 1 } };
    });
    vi.mocked(api.validateComputeConnection).mockResolvedValue({ connection: key });
    vi.mocked(api.createAutomaticComputeSetup).mockRejectedValue(new Error('Try again.'));
    window.history.replaceState(null, '', '/admin/hosts#compute-setup');
    try {
      render(<ComputeResources onHostsChanged={vi.fn()} />);
      const panel = await screen.findByRole('dialog', { name: 'Server setup' });
      const configure = within(panel).getByRole('button', { name: 'Configure automatically' });
      await waitFor(() => expect(configure).toBeEnabled());
      expect(
        within(panel).getByText('Add an SSH key for the control-plane machine below.'),
      ).toBeInTheDocument();
      for (const [label, value] of [
        ['Control-plane SSH username', 'ops'],
        ['SSH private key', 'private-key-input'],
        ['Verified host keys', key.configuration.known_hosts],
        ['Sandbox network pool', '172.29.0.0/16'],
        ['Sandbox DNS server', '1.1.1.1'],
        ['Protected infrastructure networks', '203.0.113.0/24'],
      ]) {
        fireEvent.change(within(panel).getByLabelText(label), { target: { value } });
      }
      fireEvent.click(configure);
      expect(await within(panel).findByRole('alert')).toHaveTextContent('Try again.');
      // The page lists the key it saved, so the setup can be sent again with it.
      expect(within(panel).getByLabelText('Control-plane SSH connection')).toHaveTextContent(
        'Control-plane key',
      );
      expect(vi.mocked(api.createAutomaticComputeSetup).mock.calls[0][0].control).toEqual({
        connection_id: 'new-key',
        address: 'control.example.org',
        port: 22,
        username: 'ops',
      });
    } finally {
      window.history.replaceState(null, '', '/');
    }
  });
});
