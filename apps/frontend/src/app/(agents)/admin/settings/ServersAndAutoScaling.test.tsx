// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import toast from 'react-hot-toast';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { openReview, saveIn } from '@/components/features/admin/values/editingTestHelpers';
import { ToastProvider } from '@/components/providers/ToastProvider';
import * as api from '@/lib/api/adminConfiguration';
import * as compute from '@/lib/api/compute';
import type {
  AutomaticComputeSetupStatus,
  ComputeCatalog,
  ComputeConnection,
  ComputeSetup,
} from '@/lib/api/compute';
import { appQueryClient } from '@/lib/query/appQueryClient';
import { APIError } from '@/lib/utils/errors';
import { autoscalingPool } from '@/test/autoscaling';
import { connectionFields, providerFields } from '@/test/compute';
import { runnerPool } from '@/test/runnerPool';
import { settingsServer } from '@/test/settings';

import { SettingsPages } from './SettingsPages';

vi.mock('next/navigation', async () => (await import('@/test/windowNavigation')).windowNavigation);
vi.mock('@/components/providers/AuthProvider', async (original) => ({
  ...(await original<typeof import('@/components/providers/AuthProvider')>()),
  useSignedInAccount: () => 'admin-a',
}));
vi.mock('@/lib/api/adminConfiguration', async (original) => ({
  ...(await original<typeof import('@/lib/api/adminConfiguration')>()),
  getConfiguration: vi.fn(),
  saveConfiguration: vi.fn(),
  getRecentSaves: vi.fn(async () => ({ changes: [], next_before: null })),
}));
vi.mock('@/lib/api/adminSettings', () => ({
  getAgentAdminSettings: vi.fn(async () => Promise.reject(new Error('not part of this test'))),
}));
vi.mock('@/lib/api/admin', async (original) => ({
  ...(await original<typeof import('@/lib/api/admin')>()),
  getAgentRunnerHosts: vi.fn(async () => runnerPool({ hosts: [] })),
  listAdminAuditLog: vi.fn(async () => ({ entries: [], next_before_id: null })),
}));
vi.mock('@/lib/api/compute', async (original) => ({
  ...(await original<typeof import('@/lib/api/compute')>()),
  createAutomaticComputeSetup: vi.fn(),
  getCloudLabAutoscaling: vi.fn(),
  getCloudLabPreferredNodes: vi.fn(),
  getComputeAutomaticSetup: vi.fn(),
  getComputeConnections: vi.fn(),
  getComputeProviders: vi.fn(),
  getComputeServers: vi.fn(async () => Promise.reject(new Error('not part of this test'))),
  getComputeSetups: vi.fn(),
  retryAutoscaling: vi.fn(),
  validateComputeConnection: vi.fn(),
}));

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
const provider = (id: string, label: string): ComputeCatalog['providers'][number] => ({
  ...providerFields,
  id,
  label,
  modes: ['provision'],
  capabilities: {},
  fields: [],
  connection_fields: [],
});
const catalog: ComputeCatalog = {
  revision: 1,
  ssh_connection_id: 'servers-key',
  providers: [provider('cloudlab', 'CloudLab'), provider('existing_ssh', 'Existing server')],
  deployment_profiles: [],
  secret_store_configured: true,
};
const setup = (id: string): ComputeSetup =>
  ({ id, label: id, ready: true, pending: false, automatic: true, servers: [] }) as never;
const prepared: AutomaticComputeSetupStatus = {
  available: true,
  blocked_reasons: [],
  deployment_sha: 'c'.repeat(40),
  revision: 1,
  values_changed: false,
};
const LAB = connection('lab', 'cloudlab');
const KEY = connection('servers-key', 'existing_ssh');

/** The answers about accounts, keys and setups. */
function answer({
  chosen = 'servers-key' as string | null,
  connections = [LAB, KEY],
  setups = [setup('one'), setup('two')],
  status = {} as Partial<AutomaticComputeSetupStatus>,
} = {}) {
  vi.mocked(compute.getComputeProviders).mockResolvedValue({
    ...catalog,
    ssh_connection_id: chosen,
  });
  vi.mocked(compute.getComputeConnections).mockResolvedValue({ connections });
  vi.mocked(compute.getComputeSetups).mockResolvedValue({ setups });
  vi.mocked(compute.getComputeAutomaticSetup).mockResolvedValue({ ...prepared, ...status });
}

const save = vi.mocked(api.saveConfiguration);

/** The page at `address`, over a server that has `states` saved. */
async function open(address: string, server = settingsServer()) {
  vi.mocked(api.getConfiguration).mockImplementation(async () => server.read());
  save.mockImplementation(async (change) => {
    const settings = server.changedSince(change);
    if (settings.length) {
      throw new APIError(api.CONFIGURATION_CHANGED, 'Changed meanwhile.', 409, { settings });
    }
    return server.save(change);
  });
  window.history.replaceState(null, '', address);
  const view = render(
    <>
      <SettingsPages />
      <ToastProvider />
    </>,
  );
  await waitFor(() => expect(api.getConfiguration).toHaveBeenCalled());
  await act(async () => {});
  return view;
}

const at = () => `${window.location.pathname}${window.location.hash}`;
const group = (name: string) => screen.getByRole('region', { name });
const row = (id: string) =>
  document.querySelector<HTMLElement>(`[data-setting="${id.replace('/', '//')}"]`)!;
const control = (key: string) => document.getElementById(`setting-${key}`)!;
const SERVERS = '/admin/settings/servers';
const POOL = '/admin/settings/auto-scaling';
const ON = { 'autoscaling/enabled': { value: true } };

beforeEach(() => {
  appQueryClient.clear();
  save.mockReset();
  answer();
  vi.mocked(compute.getCloudLabAutoscaling).mockResolvedValue(autoscalingPool());
});
afterEach(() => {
  act(() => toast.remove());
  cleanup();
});

describe('Settings, Servers', () => {
  const line = (name: string) =>
    within(group('New servers')).getByRole('link', { name: `Manage ${name}` }).parentElement!
      .parentElement!;

  it('says what new servers are made with, each with the way to its page', async () => {
    await open(`${SERVERS}?from=add-server`);
    expect(line('Cloud accounts')).toHaveTextContent('Cloud accountslabManage');
    expect(line('SSH keys')).toHaveTextContent('SSH keysservers-keyManage');
    expect(line('Server setup')).toHaveTextContent('2 preparedManage');
    expect(
      within(group('New servers'))
        .getAllByRole('link', { name: /^Manage / })
        .map((link) => link.getAttribute('href')),
    ).toEqual(
      ['cloud-accounts', 'ssh-keys', 'setup'].map((page) => `${SERVERS}/${page}?from=add-server`),
    );
  });

  it('gives new servers their first key here', async () => {
    answer({ chosen: null, connections: [KEY], setups: [] });
    vi.mocked(compute.validateComputeConnection).mockResolvedValue({} as never);
    const server = settingsServer();
    await open(SERVERS, server);
    expect(line('Cloud accounts')).toHaveTextContent('None');
    expect(line('SSH keys')).toHaveTextContent('New servers have no key to accept yet.');
    expect(line('Server setup')).toHaveTextContent('Not prepared');
    fireEvent.click(within(line('SSH keys')).getByRole('button', { name: 'Use servers-key' }));
    expect(await screen.findByText('New servers use servers-key')).toBeVisible();
    // The setting under the rows has it at once.
    await waitFor(() =>
      expect(within(row('compute/ssh_connection_id')).getByRole('combobox')).toHaveTextContent(
        'servers-key',
      ),
    );
  });

  it('offers to prepare again once a value was changed', async () => {
    await open(SERVERS);
    expect(within(line('Server setup')).queryByRole('button', { name: 'Prepare' })).toBeNull();
    answer({ status: { values_changed: true } });
    fireEvent.change(control('server_setup.slots'), { target: { value: '4' } });
    saveIn(await openReview());
    fireEvent.click(await within(line('Server setup')).findByRole('button', { name: 'Prepare' }));
    expect(line('Server setup')).toHaveTextContent('Values changed since');
    expect(await screen.findByRole('dialog', { name: 'Prepare again?' })).toBeVisible();
  });

  it('shows the settings when the rest cannot be read, and reads it again', async () => {
    vi.mocked(compute.getComputeAutomaticSetup).mockRejectedValueOnce(new Error('No answer'));
    await open(SERVERS);
    expect(await within(group('New servers')).findByText(/No answer/)).toBeVisible();
    expect(row('compute/ssh_connection_id')).toBeVisible();
    fireEvent.click(within(group('New servers')).getByRole('button', { name: 'Retry' }));
    await waitFor(() => expect(line('Server setup')).toHaveTextContent('2 prepared'));
  });

  it('is no page for who may not administer any more', async () => {
    vi.mocked(compute.getComputeAutomaticSetup).mockRejectedValue(
      new APIError('FORBIDDEN', 'Forbidden', 403),
    );
    await open(SERVERS);
    expect(await screen.findByText(/visible to admins only/)).toBeVisible();
  });

  it.each([
    ['compute-setting-ssh-key', SERVERS, 'compute/ssh_connection_id'],
    ['compute-setting-ssh_connection_id', SERVERS, 'compute/ssh_connection_id'],
    ['compute-setting-accounts', SERVERS, 'compute/ssh_connection_id'],
    ['compute-setting-keys', SERVERS, 'compute/ssh_connection_id'],
    ['compute-setting-setup', SERVERS, 'compute/ssh_connection_id'],
    ['compute-setting-cloudlab', SERVERS, 'compute/cloudlab.project'],
    ['cloudlab-setting-profile_name', SERVERS, 'compute/cloudlab.profile_name'],
    ['compute-setting-chameleon', SERVERS, 'compute/chameleon.duration'],
    ['compute-setting-autoscaling', POOL, 'autoscaling/enabled'],
  ])('leads the former address %s to its setting', async (hash, page, id) => {
    // Where the old tab is sent, and where the forms stood last.
    for (const from of [`${SERVERS}?tab=compute#${hash}`, `${POOL}#${hash}`]) {
      const view = await open(from);
      await waitFor(() =>
        expect(row(id)).toContainElement(document.activeElement as HTMLElement | null),
      );
      expect(document.activeElement).not.toBe(document.body);
      expect(window.location.pathname).toBe(page);
      view.unmount();
      appQueryClient.clear();
    }
  });
});

describe('Settings, Auto-scaling', () => {
  const LEASE = 'autoscaling.cloudlab.duration';

  it('shows the saved default of new servers, and stores it as the pool is turned on', async () => {
    const server = settingsServer({ 'compute/cloudlab.duration': { value: 168 } });
    await open(POOL, server);
    // 168 hours.
    expect(control(LEASE)).toHaveValue('7');
    expect(row('autoscaling/cloudlab.duration')).toHaveTextContent('Default of new servers');
    fireEvent.click(control('autoscaling.enabled'));
    const review = await openReview();
    expect(review).toHaveTextContent('Takes the values of new servers');
    expect(review).toHaveTextContent('Lease length7 days');
    saveIn(review);
    await waitFor(() => expect(save).toHaveBeenCalled());
    expect(save.mock.lastCall![0].documents).toEqual([
      {
        document: 'autoscaling',
        reviewed_revision: 1,
        reviewed: { enabled: 1 },
        changes: { enabled: true },
        defaults_revision: 1,
      },
    ]);
  });

  it('asks again where the default was changed meanwhile, and sends the new revision', async () => {
    const server = settingsServer({ 'compute/cloudlab.duration': { value: 168 } });
    await open(POOL, server);
    fireEvent.click(control('autoscaling.enabled'));
    server.save({
      documents: [
        { document: 'compute', reviewed_revision: 1, changes: { 'cloudlab.duration': 24 } },
      ],
    });
    const review = await openReview();
    saveIn(review);
    const keep = await within(review).findByRole('button', { name: 'Save with these' });
    expect(review).toHaveTextContent(/Lease length.*1 day/);
    fireEvent.click(keep);
    fireEvent.click(await within(review).findByRole('button', { name: 'Save' }));
    await waitFor(() => expect(save).toHaveBeenCalledTimes(2));
    expect(save.mock.lastCall![0].documents[0]).toMatchObject({ defaults_revision: 2 });
  });

  it('puts another node type in the list from what is free', async () => {
    vi.mocked(compute.getCloudLabPreferredNodes).mockResolvedValue({
      observed_at: '2026-12-29T10:00:00Z',
      filters: {
        general_purpose_only: true,
        minimum_introduced_year: 2017,
        minimum_memory_gib: 128,
        minimum_physical_cores: 16,
        total_greater_than: 20,
      },
      nodes: [
        {
          site: 'Utah',
          node_type: 'd760',
          available: 3,
          total: 40,
          physical_cores: 64,
          logical_threads: 128,
          memory_gib: 512,
          introduced_year: 2024,
        },
      ],
    } as never);
    await open(POOL, settingsServer({ 'compute/cloudlab.node_types': { value: 'c6620' } }));
    fireEvent.click(within(group('Hardware')).getByRole('button', { name: 'Free nodes' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Add d760' }));
    const table = screen.getByRole('dialog', { name: 'Free node types' });
    expect(table).toHaveTextContent('In order: c6620, d760');
    fireEvent.click(within(table).getByRole('button', { name: 'Done' }));
    expect(row('autoscaling/cloudlab.node_types')).toHaveTextContent('c6620');
    expect(row('autoscaling/cloudlab.node_types')).toHaveTextContent('d760');
  });

  it('has no table of free nodes for a provider without one', async () => {
    await open(POOL, settingsServer({ 'autoscaling/provider_id': { value: 'chameleon' } }));
    expect(group('Hardware')).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Free nodes' })).toBeNull();
  });

  it('says that the parameters name a node type, and gives the list back its use', async () => {
    const pinned = JSON.stringify({ phystype: 'd6515', disk: 'nvme' });
    await open(POOL, settingsServer({ 'autoscaling/cloudlab.bindings': { value: pinned } }));
    expect(group('Hardware')).toHaveTextContent('Parameters asks for d6515');
    fireEvent.click(screen.getByRole('button', { name: 'Use the list' }));
    expect(group('Hardware')).not.toHaveTextContent('Parameters asks for');
    saveIn(await openReview());
    await waitFor(() => expect(save).toHaveBeenCalled());
    const { changes } = save.mock.lastCall![0].documents[0];
    expect(JSON.parse(String(changes['cloudlab.bindings']))).toEqual({ disk: 'nvme' });
  });

  it('says why the pool has stopped, and lets it try again', async () => {
    const stopped = autoscalingPool(
      {},
      {
        blocker_code: 'failed_servers',
        blocker_message: '3 servers failed in a row. Then choose Try again.',
      },
    );
    vi.mocked(compute.getCloudLabAutoscaling).mockResolvedValue(stopped);
    await open(POOL, settingsServer(ON));
    expect(await within(group('Pool')).findByText(/3 servers failed in a row/)).toBeVisible();
    vi.mocked(compute.getCloudLabAutoscaling).mockResolvedValue(autoscalingPool());
    vi.mocked(compute.retryAutoscaling).mockResolvedValue(autoscalingPool());
    fireEvent.click(within(group('Pool')).getByRole('button', { name: 'Try again' }));
    await waitFor(() => expect(group('Pool')).not.toHaveTextContent('Stopped'));
    expect(await screen.findByText('Auto-scaling can add servers again')).toBeVisible();
  });

  it('says nothing of a pool that works or is off', async () => {
    await open(POOL, settingsServer(ON));
    expect(within(group('Pool')).queryByRole('button', { name: 'Try again' })).toBeNull();
    expect(group('Pool')).not.toHaveTextContent('Stopped');
    expect(at()).toBe(POOL);
  });
});
