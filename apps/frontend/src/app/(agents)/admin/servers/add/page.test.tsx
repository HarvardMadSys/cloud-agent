// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import * as settings from '@/lib/api/adminSettings';
import * as api from '@/lib/api/compute';
import type { ComputeCatalog, ComputeConnection, ComputeProvider } from '@/lib/api/compute';
import { APIError } from '@/lib/utils/errors';
import { connectionFields, operationFields, providerFields } from '@/test/compute';

import AddServerPage from './page';

const push = vi.hoisted(() => vi.fn());
vi.mock('next/navigation', () => ({ useRouter: () => ({ push }) }));
vi.mock('react-hot-toast', () => ({ default: { success: vi.fn() } }));
vi.mock('@/lib/api/admin', async (original) => ({
  ...(await original<typeof import('@/lib/api/admin')>()),
  listAdminAuditLog: vi.fn(async () => ({ entries: [] })),
}));
vi.mock('@/lib/api/adminSettings', async (original) => ({
  ...(await original<typeof import('@/lib/api/adminSettings')>()),
  getAgentAdminSettings: vi.fn(),
  setAgentAdminSettings: vi.fn(),
}));
vi.mock('@/lib/api/compute', async (original) => ({
  ...(await original<typeof import('@/lib/api/compute')>()),
  createAutomaticComputeSetup: vi.fn(),
  createComputeServer: vi.fn(),
  generateComputeSshKey: vi.fn(),
  getCloudLabAutoscaling: vi.fn(),
  getComputeAutomaticSetup: vi.fn(),
  getComputeConnections: vi.fn(),
  getComputeProviders: vi.fn(),
  getComputeServers: vi.fn(),
  getComputeSetups: vi.fn(),
  saveComputeConnection: vi.fn(),
  setComputeSshKey: vi.fn(),
  validateComputeConnection: vi.fn(),
}));

const provider = { ...providerFields, capabilities: {}, fields: [], connection_fields: [] };
const providers: ComputeProvider[] = [
  {
    ...provider,
    id: 'existing_ssh',
    label: 'Existing SSH server',
    modes: ['attach'],
    secret_label: 'SSH private key',
  },
  {
    ...provider,
    id: 'cloudlab',
    label: 'CloudLab',
    modes: ['provision', 'attach'],
    requires_ssh_connection: true,
    capabilities: { import: true },
    secret_label: 'Portal API token',
  },
];
const connection = (id: string, provider_id: string): ComputeConnection => ({
  ...connectionFields,
  id,
  name: id,
  provider_id,
  configuration: {},
  status: 'verified',
  masked_summary: '',
  revision: 1,
  blocked_reasons: [],
});
const key = connection('servers', 'existing_ssh');
const account = connection('lab', 'cloudlab');

/** What the control plane has, which each step of an administrator adds to. */
let has: { encryption: boolean; key: string | null; setup: boolean; saved: ComputeConnection[] };

beforeEach(() => {
  vi.clearAllMocks();
  has = { encryption: true, key: 'servers', setup: true, saved: [key, account] };
  vi.mocked(api.getComputeProviders).mockImplementation(
    async (): Promise<ComputeCatalog> => ({
      revision: 0,
      secret_store_configured: has.encryption,
      ssh_connection_id: has.key,
      deployment_profiles: has.setup ? [{ id: 'automatic-1', label: 'Prepared 1' }] : [],
      providers,
    }),
  );
  vi.mocked(api.getComputeConnections).mockImplementation(async () => ({
    connections: has.saved,
  }));
  vi.mocked(api.getComputeServers).mockResolvedValue({
    allocations: [],
    hosts: [],
    active_host: null,
    observed_at: '2026-12-20T00:00:00Z',
  });
  vi.mocked(api.getCloudLabAutoscaling).mockRejectedValue(new Error('off'));
  vi.mocked(api.getComputeSetups).mockResolvedValue({ setups: [] });
  vi.mocked(api.getComputeAutomaticSetup).mockResolvedValue({
    revision: 0,
    available: true,
    deployment_sha: 'c'.repeat(40),
    blocked_reasons: [],
    defaults: {
      control: { connection_id: '', address: 'control.example', port: 22, username: 'operator' },
      chat_network_pool: '172.29.0.0/16',
      dns_server: '192.0.2.53',
      protected_cidrs: ['203.0.113.0/24'],
      slots: 2,
    },
  });
});
afterEach(cleanup);

const lines = () =>
  within(screen.getByRole('region', { name: 'Needed first' }))
    .getAllByRole('listitem')
    .map((line) => line.textContent);

describe('what a server needs first', () => {
  it('is not mentioned when all is there', async () => {
    render(<AddServerPage />);
    expect(await screen.findByRole('region', { name: 'Server' })).toBeVisible();
    expect(document.title).toMatch(/^Add server · Admin/);
    expect(screen.queryByText('Needed first')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Create server' })).toBeEnabled();
    expect(api.getComputeAutomaticSetup).toHaveBeenCalledTimes(1);
  });

  it('is made here one after another, and then the server can be created', async () => {
    has = { encryption: false, key: null, setup: false, saved: [] };
    vi.mocked(settings.getAgentAdminSettings).mockResolvedValue({ revision: 7 } as never);
    vi.mocked(settings.setAgentAdminSettings).mockImplementation(async () => {
      has.encryption = true;
      return {} as never;
    });
    vi.mocked(api.generateComputeSshKey).mockImplementation(async () => {
      has.saved = [{ ...key, status: 'unverified' }];
      return { connection: has.saved[0] };
    });
    vi.mocked(api.validateComputeConnection).mockImplementation(async (id) => {
      const found = has.saved.find((item) => item.id === id)!;
      return { connection: { ...found, status: 'verified' } };
    });
    vi.mocked(api.setComputeSshKey).mockImplementation(async (id) => {
      has.key = id;
      return undefined as never;
    });
    vi.mocked(api.createAutomaticComputeSetup).mockImplementation(async () => {
      has.setup = true;
      return { profiles: [{}, {}] } as never;
    });
    vi.mocked(api.saveComputeConnection).mockImplementation(async () => {
      has.saved = [...has.saved, account];
      return { connection: account };
    });
    render(<AddServerPage />);
    await screen.findByRole('region', { name: 'Needed first' });
    expect(lines()).toEqual([
      'Encryption key for server secretsCreate',
      'SSH key that new servers acceptAfter the encryption key',
      'Server setupAfter the keys',
      'CloudLab accountAfter the encryption key',
    ]);
    expect(screen.getByRole('button', { name: 'Create server' })).toBeDisabled();

    fireEvent.click(screen.getByRole('button', { name: 'Create' }));
    await screen.findByRole('button', { name: 'Add mine' });
    expect(settings.setAgentAdminSettings).toHaveBeenCalledExactlyOnceWith(
      { compute_encryption_key: expect.stringMatching(/^[0-9a-f]{64}$/) },
      7,
      expect.any(AbortSignal),
    );

    fireEvent.click(screen.getByRole('button', { name: 'Create' }));
    let dialog = await screen.findByRole('dialog', { name: 'Create an SSH key' });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Create' }));
    const prepare = await screen.findByRole('button', { name: 'Prepare' });
    expect(api.setComputeSshKey).toHaveBeenCalledExactlyOnceWith('servers');

    await waitFor(() => expect(prepare).toBeEnabled());
    fireEvent.click(screen.getByRole('button', { name: 'Prepare' }));
    dialog = await screen.findByRole('dialog', { name: 'Prepare servers' });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Prepare' }));
    await waitFor(() => expect(lines()).toEqual(['CloudLab accountAdd']));

    fireEvent.click(screen.getByRole('button', { name: 'Add' }));
    dialog = await screen.findByRole('dialog', { name: 'Add a cloud account' });
    fireEvent.change(within(dialog).getByLabelText('Portal API token'), {
      target: { value: 'token' },
    });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Add and check' }));
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Create server' })).toBeEnabled(),
    );
    expect(screen.queryByText('Needed first')).not.toBeInTheDocument();
    // The account that was just added is the one chosen.
    expect(screen.getByRole('combobox', { name: 'Account' })).toHaveTextContent('lab');
  });

  it('leaves the keys and the setup out for a server that is only listed', async () => {
    has = { ...has, key: null, setup: false, saved: [account] };
    render(<AddServerPage />);
    await screen.findByRole('region', { name: 'Needed first' });
    fireEvent.click(screen.getByRole('radio', { name: 'One I have' }));
    expect(lines()).toHaveLength(2);
    fireEvent.click(screen.getByText('More options'));
    fireEvent.click(screen.getByRole('checkbox', { name: 'Only list it' }));
    expect(screen.queryByText('Needed first')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Add to the list' })).toBeEnabled();
  });

  it('checks the one key that is there, and says why it is refused', async () => {
    has = { ...has, key: null };
    vi.mocked(api.validateComputeConnection).mockRejectedValue(new Error('It cannot be read'));
    render(<AddServerPage />);
    fireEvent.click(await screen.findByRole('button', { name: 'Check' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('It cannot be read');
    expect(screen.getByRole('button', { name: 'Create server' })).toBeDisabled();
  });

  it('leads to the choice when several keys are there', async () => {
    has = { ...has, key: null, saved: [key, connection('other', 'existing_ssh'), account] };
    render(<AddServerPage />);
    expect(await screen.findByRole('link', { name: 'Choose' })).toHaveAttribute(
      'href',
      '/admin/settings?tab=compute#compute-setting-ssh-key',
    );
  });

  it('says why servers cannot be prepared, and leads to their page', async () => {
    has = { ...has, setup: false };
    vi.mocked(api.getComputeAutomaticSetup).mockResolvedValue({
      available: false,
      deployment_sha: null,
      blocked_reasons: [{ code: 'no_release', message: 'This service has no release.' }],
    } as never);
    render(<AddServerPage />);
    expect(await screen.findByRole('link', { name: 'Open' })).toHaveAttribute(
      'href',
      '/admin/settings/servers/setup',
    );
    expect(screen.getByRole('alert')).toHaveTextContent('This service has no release.');
  });
});

it('opens Operations on the list of servers once the server is being created', async () => {
  vi.mocked(api.createComputeServer).mockResolvedValue({ operation: operationFields as never });
  render(<AddServerPage />);
  fireEvent.change(await screen.findByLabelText('Name'), { target: { value: 'willow' } });
  fireEvent.change(screen.getByLabelText('Folder for sandboxes'), {
    target: { value: '/mnt/data' },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Create server' }));
  await waitFor(() => expect(push).toHaveBeenCalledExactlyOnceWith('/admin/servers?operations'));
  expect(vi.mocked(api.createComputeServer).mock.calls[0][0]).toMatchObject({
    name: 'willow',
    connection_id: 'lab',
  });
});

it('says why its reads failed, and reads again', async () => {
  vi.mocked(api.getComputeProviders).mockRejectedValueOnce(new Error('Not answering'));
  render(<AddServerPage />);
  expect(await screen.findByText(/Not answering/)).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
  expect(await screen.findByRole('region', { name: 'Server' })).toBeVisible();
});

it('shows nothing to an account that is no longer an administrator', async () => {
  vi.mocked(api.getComputeConnections).mockRejectedValue(
    new APIError('FORBIDDEN', 'Forbidden', 403),
  );
  render(<AddServerPage />);
  await waitFor(() => expect(screen.queryByText('Add server')).not.toBeInTheDocument());
});
