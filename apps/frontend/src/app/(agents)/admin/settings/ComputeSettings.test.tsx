// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import * as api from '@/lib/api/compute';
import type { ComputeCatalog, ComputeConnection } from '@/lib/api/compute';
import { APIError } from '@/lib/utils/errors';
import { reviewAndApply, startEditing } from '@/test/reviewedSettings';

import ComputeSettings from './ComputeSettings';

const search = vi.hoisted(() => ({ value: '' }));
vi.mock('next/navigation', () => ({
  useSearchParams: () => new URLSearchParams(search.value),
}));
vi.mock('@/components/providers', () => ({
  useAuth: () => ({
    state: {
      user: {
        id: 'admin',
        role: 'free',
        agent_access: { allowed: true, permissions: ['agent.use', 'agent.admin'] },
      },
    },
  }),
}));
const pending = () => new Promise<never>(() => {});
vi.mock('@/lib/api/compute', async (original) => ({
  ...(await original<typeof import('@/lib/api/compute')>()),
  getComputeProviders: vi.fn(),
  getComputeConnections: vi.fn(),
  getComputeServers: vi.fn(),
  getComputeAutomaticSetup: vi.fn(),
  getCloudLabAutoscaling: vi.fn(),
  getCloudLabDefaults: vi.fn(),
  getChameleonDefaults: vi.fn(),
  saveChameleonDefaults: vi.fn(),
  getCloudLabPreferredNodes: vi.fn(),
  saveComputeConnection: vi.fn(),
  validateComputeConnection: vi.fn(),
  createAutomaticComputeSetup: vi.fn(),
  setComputeSshKey: vi.fn(),
}));

const sshProvider: ComputeCatalog['providers'][number] = {
  id: 'existing_ssh',
  label: 'Existing SSH server',
  modes: ['attach'],
  capabilities: {},
  fields: [],
  connection_fields: [{ key: 'known_hosts', label: 'Verified host keys', type: 'textarea' }],
  secret_label: 'SSH private key',
};

function cloud(id: string, label: string): ComputeCatalog['providers'][number] {
  return { id, label, modes: ['provision'], capabilities: {}, fields: [], connection_fields: [] };
}

const catalog: ComputeCatalog = {
  providers: [sshProvider, cloud('cloudlab', 'CloudLab'), cloud('chameleon', 'Chameleon')],
  deployment_profiles: [],
  secret_store_configured: true,
};

function renderTab(selected = true, onAccessDenied = vi.fn()) {
  const tab = (shown: boolean) => (
    <ComputeSettings
      selected={shown}
      onAccessDenied={onAccessDenied}
      hosted={<p>Hosted compute services</p>}
    />
  );
  const view = render(tab(selected));
  return { ...view, show: (shown: boolean) => view.rerender(tab(shown)), onAccessDenied };
}

beforeEach(() => {
  search.value = 'tab=compute';
  vi.mocked(api.getComputeProviders).mockResolvedValue(catalog);
  vi.mocked(api.getComputeConnections).mockResolvedValue({ connections: [] });
  vi.mocked(api.getComputeServers).mockResolvedValue({
    allocations: [],
    hosts: [],
    active_host: null,
    observed_at: '2026-12-13T00:00:00Z',
  });
  vi.mocked(api.getComputeAutomaticSetup).mockResolvedValue({
    available: false,
    deployment_sha: null,
    blocked_reasons: [],
  });
  // Auto-scaling and each provider's defaults have their own tests. The account
  // list names no auto-scaling use when its read fails.
  vi.mocked(api.getCloudLabAutoscaling).mockRejectedValue(new Error('Not read here.'));
  vi.mocked(api.getCloudLabDefaults).mockImplementation(pending);
  vi.mocked(api.getChameleonDefaults).mockImplementation(pending);
  vi.mocked(api.getCloudLabPreferredNodes).mockImplementation(pending);
});

afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

describe('Settings → Compute', () => {
  it('reads nothing until it is shown, then sets up every part of servers in one place', async () => {
    const { show } = renderTab(false);
    expect(screen.getByText('Hosted compute services')).toBeInTheDocument();
    expect(api.getComputeProviders).not.toHaveBeenCalled();
    expect(api.getCloudLabDefaults).not.toHaveBeenCalled();

    show(true);
    const accounts = await screen.findByRole('heading', { name: 'Accounts & SSH keys' });
    const setup = screen.getByRole('region', { name: 'Server setup' });
    const autoscaling = screen.getByRole('region', { name: 'Auto-scaling' });
    const hosted = screen.getByText('Hosted compute services');
    // In the order they are set up: the setup, its accounts, then what uses them.
    for (const [before, after] of [
      [setup, accounts],
      [accounts, hosted],
      [hosted, autoscaling],
    ]) {
      expect(before.compareDocumentPosition(after) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    }
    expect(setup).toHaveAttribute('id', 'compute-setting-setup');
    expect(accounts.closest('section')).toHaveAttribute('id', 'compute-setting-accounts');
    expect(api.getCloudLabDefaults).toHaveBeenCalledOnce();

    // Another tab keeps what was read.
    show(false);
    show(true);
    expect(api.getComputeProviders).toHaveBeenCalledOnce();
  });

  it('reads the catalog again once Chameleon defaults are saved, for the forms that start from it', async () => {
    const defaults = {
      duration: 24,
      node_types: ['compute_zen3'],
      image: 'CC-Ubuntu24.04',
      flavor: 'baremetal',
      network: 'sharednet1',
      public_network: 'public',
      ssh_username: 'cc',
      ssh_connection_id: '',
    };
    vi.mocked(api.getChameleonDefaults).mockResolvedValue({ defaults });
    vi.mocked(api.saveChameleonDefaults).mockImplementation(async (sent) => ({ defaults: sent }));
    renderTab();
    await screen.findByRole('heading', { name: 'Chameleon defaults' });
    const section = within(document.getElementById('compute-setting-chameleon')!);
    const image = await section.findByDisplayValue('CC-Ubuntu24.04');
    startEditing('Chameleon defaults');
    fireEvent.change(image, { target: { value: 'CC-Ubuntu22.04' } });
    expect(api.getComputeProviders).toHaveBeenCalledOnce();

    reviewAndApply('Chameleon defaults');

    // Auto-scaling's form takes a new pool's node types from the catalog.
    await waitFor(() => expect(api.getComputeProviders).toHaveBeenCalledTimes(2));
  });

  it('opens the account form that an Add server link names', async () => {
    search.value = 'tab=compute&add=chameleon';
    renderTab();
    const form = await screen.findByRole('form', { name: 'Add account' });
    expect(within(form).getByRole('combobox')).toHaveTextContent('Chameleon');
  });

  it('hands a refused read to the page', async () => {
    const refusal = new APIError('FORBIDDEN', 'Forbidden', 403);
    vi.mocked(api.getComputeProviders).mockRejectedValue(refusal);
    const { onAccessDenied } = renderTab();
    await waitFor(() => expect(onAccessDenied).toHaveBeenCalledWith(refusal));
    expect(screen.queryByRole('heading', { name: 'Accounts & SSH keys' })).not.toBeInTheDocument();
  });

  // No other page adds an SSH key before a server setup exists.
  it("adds a fresh deployment's control-plane SSH key in Server setup, then reuses it", async () => {
    vi.mocked(api.getComputeAutomaticSetup).mockResolvedValue({
      available: true,
      deployment_sha: 'c'.repeat(40),
      blocked_reasons: [],
      machine_defaults: { control: { address: 'control.example.org' } },
    });
    const key: ComputeConnection = {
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
    // The key Server setup adds becomes the one every server signs in with.
    vi.mocked(api.setComputeSshKey).mockImplementation(async (id) => {
      vi.mocked(api.getComputeProviders).mockResolvedValue({ ...catalog, ssh_connection_id: id });
      return { ssh_connection_id: id };
    });
    vi.mocked(api.createAutomaticComputeSetup)
      .mockRejectedValueOnce(new Error('Try again.'))
      .mockResolvedValueOnce({} as Awaited<ReturnType<typeof api.createAutomaticComputeSetup>>);
    renderTab();

    const setup = await screen.findByRole('region', { name: 'Server setup' });
    const configure = await within(setup).findByRole('button', {
      name: 'Configure automatically',
    });
    await waitFor(() => expect(configure).toBeEnabled());
    expect(
      within(setup).getByText(
        'Add an SSH key for this node below. Every server then signs in with it too.',
      ),
    ).toBeInTheDocument();
    for (const [label, value] of [
      ['SSH username', 'ops'],
      ['SSH private key', 'private-key-input'],
      ['Verified host keys', key.configuration.known_hosts],
      ['Sandbox network pool', '172.29.0.0/16'],
      ['Sandbox DNS server', '1.1.1.1'],
      ['Protected infrastructure networks', '203.0.113.0/24'],
    ] as const) {
      fireEvent.change(within(setup).getByLabelText(label), { target: { value } });
    }
    fireEvent.click(configure);
    expect(await within(setup).findByRole('alert')).toHaveTextContent('Try again.');
    // The tab names the key it saved as the one key, so the setup can be sent again with it.
    expect(api.setComputeSshKey).toHaveBeenCalledWith('new-key');
    await waitFor(() => expect(within(setup).getByText('Control-plane key')).toBeVisible());
    const sshKey = screen.getByRole('region', { name: 'SSH key' });
    await waitFor(() =>
      expect(within(sshKey).getByLabelText('SSH key every server signs in with')).toHaveTextContent(
        'Control-plane key',
      ),
    );
    expect(vi.mocked(api.createAutomaticComputeSetup).mock.calls[0][0].control).toEqual({
      connection_id: 'new-key',
      address: 'control.example.org',
      port: 22,
      username: 'ops',
    });
    // The account list beside it reads the new key, kept as the one every server uses.
    const accounts = screen
      .getByRole('heading', { name: 'Accounts & SSH keys' })
      .closest('section')!;
    expect(await within(accounts).findByText('Used by every new server.')).toBeInTheDocument();

    // Once the setup is saved it uses the key, which can no longer be removed.
    const control = { connection_id: 'new-key', address: 'control.example.org', port: 22 };
    vi.mocked(api.getComputeAutomaticSetup).mockResolvedValue({
      available: true,
      deployment_sha: 'c'.repeat(40),
      blocked_reasons: [],
      defaults: {
        control: { ...control, username: 'ops' },
        chat_network_pool: '172.29.0.0/16',
        dns_server: '1.1.1.1',
        protected_cidrs: ['203.0.113.0/24'],
        slots: 2,
      },
    });
    await act(async () => fireEvent.click(configure));
    expect(
      await screen.findByText(/Server setup is saved\. Add servers under/),
    ).toBeInTheDocument();
    expect(api.saveComputeConnection).toHaveBeenCalledOnce();
    expect(vi.mocked(api.createAutomaticComputeSetup).mock.calls[1][0].control).toMatchObject({
      connection_id: 'new-key',
    });
    expect(
      await within(accounts).findByText('Used by every new server and Server setup.'),
    ).toBeInTheDocument();
    expect(
      within(accounts).queryByRole('button', { name: 'Remove Control-plane key' }),
    ).not.toBeInTheDocument();
  });
});
