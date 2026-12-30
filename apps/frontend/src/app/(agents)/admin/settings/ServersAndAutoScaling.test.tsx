// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import toast from 'react-hot-toast';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { openReview, saveIn } from '@/components/features/admin/values/editingTestHelpers';
import { ToastProvider } from '@/components/ui/ToastProvider';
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
import { autoscalingMember, autoscalingPool } from '@/test/autoscaling';
import { connectionFields, providerFields } from '@/test/compute';
import { runnerPool } from '@/test/runnerPool';
import { ADA, settingsServer } from '@/test/settings';

import { openAbout } from '../aboutTestFixtures';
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
vi.mock('@/lib/api/admin', async (original) => ({
  ...(await original<typeof import('@/lib/api/admin')>()),
  getAgentRunnerHosts: vi.fn(async () => runnerPool({ hosts: [] })),
  listAdminAuditLog: vi.fn(async () => ({ entries: [], next_before_id: null })),
}));
vi.mock('@/lib/api/compute', async (original) => ({
  ...(await original<typeof import('@/lib/api/compute')>()),
  createAutomaticComputeSetup: vi.fn(),
  generateComputeSshKey: vi.fn(),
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
const setup = (id: string, over: Partial<ComputeSetup> = {}): ComputeSetup =>
  ({
    id,
    label: id,
    ready: true,
    pending: false,
    automatic: true,
    autoscaling: false,
    servers: [],
    ...over,
  }) as never;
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
  // What stands beside these settings comes with them.
  await act(() => vi.dynamicImportSettled());
  return view;
}

const at = () => `${window.location.pathname}${window.location.hash}`;
const group = (name: string) => screen.getByRole('region', { name });
const row = (id: string) =>
  document.querySelector<HTMLElement>(`[data-setting="${id.replace('/', '//')}"]`)!;
const control = (key: string) => document.getElementById(`setting-${key}`)!;
const SERVERS = '/admin/settings/servers';
const POOL = '/admin/settings/auto-scaling';
/** All that auto-scaling needs before it can be on. */
const READY = {
  'compute/ssh_connection_id': { value: 'servers-key' },
  'autoscaling/connection_id': { value: 'lab' },
  'autoscaling/max_hosts': { value: 1 },
  'autoscaling/deployment_profiles': { value: 'one' },
  'autoscaling/cloudlab.project': { value: 'project-a' },
  'autoscaling/cloudlab.profile_project': { value: 'project-a' },
  'autoscaling/cloudlab.profile_name': { value: 'profile-a' },
  'autoscaling/cloudlab.ssh_username': { value: 'ada' },
};
const ON = { ...READY, 'autoscaling/enabled': { value: true } };

beforeEach(() => {
  appQueryClient.clear();
  save.mockReset();
  answer();
  vi.mocked(compute.getCloudLabAutoscaling).mockResolvedValue(autoscalingPool());
});
afterEach(() => {
  act(() => toast.remove());
  cleanup();
  vi.useRealTimers();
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

  it('says which account waits for its token', async () => {
    answer({ connections: [{ ...LAB, status: 'needs_token' }, KEY] });
    await open(SERVERS);
    expect(line('Cloud accounts')).toHaveTextContent(
      'Cloud accountslab needs its token again.labManage',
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
    const saves = save.getMockImplementation()!;
    save.mockImplementation(async (change) => {
      answer({ connections: [KEY], setups: [] });
      return saves(change);
    });
    const use = within(line('SSH keys')).getByRole('button', { name: 'Use servers-key' });
    use.focus();
    fireEvent.click(use);
    expect(await screen.findByText('New servers use servers-key')).toBeVisible();
    // The button is gone, and the keyboard goes on in its row.
    await waitFor(() =>
      expect(within(line('SSH keys')).getByRole('button', { name: 'servers-key' })).toHaveFocus(),
    );
    // The setting under the rows has it at once.
    await waitFor(() =>
      expect(within(row('compute/ssh_connection_id')).getByRole('combobox')).toHaveTextContent(
        'servers-key',
      ),
    );
  });

  it('keeps the keyboard in the row once a key was created', async () => {
    answer({ chosen: null, connections: [], setups: [] });
    vi.mocked(compute.generateComputeSshKey).mockResolvedValue({ connection: KEY });
    vi.mocked(compute.validateComputeConnection).mockResolvedValue({} as never);
    await open(SERVERS);
    const saves = save.getMockImplementation()!;
    save.mockImplementation(async (change) => {
      answer({ connections: [KEY], setups: [] });
      return saves(change);
    });
    const create = within(line('SSH keys')).getByRole('button', { name: 'Create key' });
    create.focus();
    fireEvent.click(create);
    const dialog = await screen.findByRole('dialog', { name: 'Create an SSH key' });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Create' }));
    await waitFor(() => expect(create).not.toBeInTheDocument());
    await waitFor(() =>
      expect(within(line('SSH keys')).getByRole('button', { name: 'servers-key' })).toHaveFocus(),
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

  it('says that the key cannot be named, and reads the keys again', async () => {
    vi.mocked(compute.getComputeConnections).mockRejectedValue(new Error('No answer'));
    await open(SERVERS, settingsServer(READY));
    const said = await within(group('New servers')).findByText(/No answer/);
    expect(said).toBeVisible();
    expect(screen.getAllByText(/No answer/)).toHaveLength(1);
    answer();
    fireEvent.click(within(group('New servers')).getByRole('button', { name: 'Retry' }));
    await waitFor(() =>
      expect(within(row('compute/ssh_connection_id')).getByRole('combobox')).toHaveTextContent(
        'servers-key',
      ),
    );
    await waitFor(() => expect(screen.queryByText(/No answer/)).toBeNull());
  });

  it('says what the values of new servers are for, and the longest lease of Chameleon', async () => {
    await open(SERVERS);
    for (const provider of ['CloudLab', 'Chameleon']) {
      const about = openAbout(provider);
      expect(about).toHaveTextContent('Servers already added keep theirs');
      expect(about).toHaveTextContent('Only the lease length can be changed as a server is added.');
      fireEvent.keyDown(about, { key: 'Escape' });
    }
    expect(openAbout('Template name')).toHaveTextContent('The name of the CloudLab profile');
    expect(openAbout('Node type parameter')).toHaveTextContent('usually phystype');
    const lease = row('compute/chameleon.duration');
    fireEvent.click(within(lease).getByRole('button', { name: 'About Lease length' }));
    expect(screen.getByRole('dialog', { name: 'About Lease length' })).toHaveTextContent(
      'Allowed1 hour to 7 days',
    );
    fireEvent.change(within(lease).getByRole('textbox'), { target: { value: '8' } });
    expect(within(lease).getByRole('alert')).toHaveTextContent('7 days');
  });

  it('is no page for who may not administer any more', async () => {
    vi.mocked(compute.getComputeAutomaticSetup).mockRejectedValue(
      new APIError('FORBIDDEN', 'Forbidden', 403),
    );
    await open(SERVERS);
    expect(await screen.findByText(/You no longer have administrator access/)).toBeVisible();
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
  /** One node type with free nodes. */
  const FREE = {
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
  } as never;

  it('shows the saved default of new servers, and stores it as the pool is turned on', async () => {
    const server = settingsServer({ ...READY, 'compute/cloudlab.duration': { value: 168 } });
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

  const needs = () => document.getElementById('setting-autoscaling.enabled-needs');

  it('says at the switch what is missing, before and after it is pressed', async () => {
    const pinned = { 'servers/active_host': { value: 'elm' } };
    await open(POOL, settingsServer(pinned));
    expect(needs()).toHaveTextContent(
      'Account: Choose the one that auto-scaling uses.' +
        'SSH key: Choose the one that new servers accept.' +
        'Most servers: Allow one server or more.' +
        'Server setups: Up to 1 server needs 1 setup, and the list has none.' +
        'Project: Auto-scaling needs a value.' +
        'Template project: Auto-scaling needs a value.' +
        'Template name: Auto-scaling needs a value.' +
        'SSH user: Auto-scaling needs a value.' +
        'Start on: New sandboxes start on one chosen server. Choose Any server.',
    );
    // Nothing is wrong with a pool that is off.
    expect(needs()).not.toHaveAttribute('role', 'alert');
    expect(control('autoscaling.enabled')).not.toHaveAttribute('aria-invalid');
    fireEvent.click(control('autoscaling.enabled'));
    expect(needs()).toHaveAttribute('role', 'alert');
    const review = await openReview();
    expect(review).toHaveTextContent('Account: Choose the one that auto-scaling uses.');
    saveIn(review);
    expect(save).not.toHaveBeenCalled();
    // Each leads to where it is solved, and what is entered stays.
    fireEvent.click(within(review).getByRole('button', { name: 'SSH key' }));
    await waitFor(() => expect(window.location.pathname).toBe(SERVERS));
    await waitFor(() =>
      expect(row('compute/ssh_connection_id')).toContainElement(
        document.activeElement as HTMLElement | null,
      ),
    );
    expect(screen.getByText('1 unsaved change')).toBeInTheDocument();
  });

  it('says nothing at the switch once all is there, and can be saved', async () => {
    const { 'autoscaling/connection_id': _, ...rest } = READY;
    await open(POOL, settingsServer(rest));
    fireEvent.click(control('autoscaling.enabled'));
    expect(needs()).toHaveTextContent('Account: Choose the one that auto-scaling uses.');
    fireEvent.click(control('autoscaling.connection_id'));
    fireEvent.click(await screen.findByRole('option', { name: 'lab' }));
    expect(needs()).toBeNull();
    saveIn(await openReview());
    await waitFor(() => expect(save).toHaveBeenCalled());
  });

  it('holds nothing back for what may be solved by now', async () => {
    answer({ connections: [{ ...LAB, status: 'unverified' }, KEY] });
    await open(POOL, settingsServer(READY));
    await waitFor(() => expect(needs()).toHaveTextContent('Cloud accounts: Check lab first.'));
    expect(within(needs()!).getByRole('link', { name: 'Cloud accounts' })).toHaveAttribute(
      'href',
      `${SERVERS}/cloud-accounts`,
    );
    fireEvent.click(control('autoscaling.enabled'));
    const review = await openReview();
    expect(review).toHaveTextContent('Cloud accounts: Check lab first.');
    saveIn(review);
    await waitFor(() => expect(save).toHaveBeenCalled());
  });

  it('says in the review that another provider brings its own settings', async () => {
    await open(POOL, settingsServer(READY));
    fireEvent.click(control('autoscaling.provider_id'));
    fireEvent.click(await screen.findByRole('option', { name: 'Chameleon' }));
    expect(await openReview()).toHaveTextContent(
      'The pool grows with the new provider. The old provider’s settings do not carry over.',
    );
  });

  it('fixes the provider while the pool has servers, and says why', async () => {
    const member = autoscalingMember('elm');
    vi.mocked(compute.getCloudLabAutoscaling).mockResolvedValue({
      ...autoscalingPool(),
      members: [member],
    });
    await open(POOL, settingsServer(ON));
    await waitFor(() =>
      expect(row('autoscaling/provider_id')).toHaveTextContent(
        'Remove every server of the pool first',
      ),
    );
    expect(within(row('autoscaling/provider_id')).queryByRole('combobox')).toBeNull();
    expect(row('autoscaling/provider_id')).toHaveTextContent('CloudLab');
  });

  it('lets the provider be changed once nothing is left of the servers', async () => {
    vi.mocked(compute.getCloudLabAutoscaling).mockResolvedValue({
      ...autoscalingPool(),
      members: [
        { ...autoscalingMember('elm'), state: 'blocked', ended: true },
        { ...autoscalingMember('oak'), state: 'released' },
      ],
    });
    await open(POOL, settingsServer(ON));
    await waitFor(() => expect(compute.getCloudLabAutoscaling).toHaveResolved());
    const provider = within(row('autoscaling/provider_id'));
    expect(await provider.findByRole('combobox')).toBeInTheDocument();
    expect(provider.queryByText(/Remove every server/)).toBeNull();
  });

  it('says at the switch what the control plane would refuse', async () => {
    answer();
    vi.mocked(compute.getComputeProviders).mockResolvedValue({
      ...catalog,
      providers: [provider('existing_ssh', 'Existing server')],
      secret_store_configured: false,
    });
    await open(POOL, settingsServer(READY));
    await waitFor(() =>
      expect(needs()).toHaveTextContent(
        'Server credential key: Auto-scaling needs a value.' +
          'CloudLab API address: Auto-scaling needs a value.',
      ),
    );
    // The way there keeps what is not saved: both are settings of the same editor.
    fireEvent.click(within(needs()!).getByRole('link', { name: 'CloudLab API address' }));
    await waitFor(() => expect(window.location.pathname).toBe(SERVERS));
    await waitFor(() =>
      expect(row('application/compute.cloudlab_api_url')).toContainElement(
        document.activeElement as HTMLElement | null,
      ),
    );
  });

  it('shows the SSH key that it signs in with, and leads to it', async () => {
    await open(POOL, settingsServer(READY));
    const change = within(group('Pool')).getByRole('link', { name: 'Change SSH key' });
    await waitFor(() =>
      expect(change.parentElement!.parentElement!).toHaveTextContent('SSH keyservers-keyChange'),
    );
    expect(change).toHaveAttribute('href', `${SERVERS}#ssh_connection_id`);
  });

  it.each([
    [SERVERS, 'New servers'],
    [POOL, 'Pool'],
  ])('opens the key from its name, and keeps what is not saved: %s', async (address, title) => {
    vi.mocked(compute.getComputeServers).mockResolvedValue({ allocations: [], hosts: [] } as never);
    answer({ connections: [LAB, { ...KEY, public_key_fingerprint: 'SHA256:made-up' }] });
    await open(address, settingsServer(READY));
    if (address === POOL) fireEvent.click(control('autoscaling.enabled'));
    const name = await within(group(title)).findByRole('button', { name: 'servers-key' });
    name.focus();
    fireEvent.click(name);
    const drawer = await screen.findByRole('dialog', { name: 'servers-key' });
    await waitFor(() => expect(drawer).toHaveTextContent('SHA256:made-up'));
    expect(drawer).toHaveTextContent('Public key');
    await waitFor(() => expect(drawer).toHaveTextContent('Used byNew servers'));
    fireEvent.click(within(drawer).getByRole('button', { name: 'Close' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(name).toHaveFocus();
    if (address === POOL) expect(screen.getByText('1 unsaved change')).toBeInTheDocument();
  });

  it.each([
    ['CloudLab defaults', SERVERS, 'cloudlab.project', 'Project'],
    ['Chameleon defaults', SERVERS, 'chameleon.image', 'Image'],
    ['Auto-scaling', POOL, 'autoscaling.max_hosts', 'Most servers'],
  ])('asks before a change of %s is left behind', async (_, address, key, name) => {
    await open(address);
    const reloads = () => window.dispatchEvent(new Event('beforeunload', { cancelable: true }));
    expect(reloads()).toBe(true);
    fireEvent.change(control(key), { target: { value: '3' } });
    expect(reloads()).toBe(false);
    // The pages under Servers hold none of these settings.
    const link = document.createElement('a');
    document.body.append(link);
    for (const href of ['/admin/users', `${SERVERS}/setup`]) {
      link.href = href;
      fireEvent.click(link);
      const question = await screen.findByRole('dialog', { name: 'Leave without saving?' });
      expect(question).toHaveTextContent(`1 change is not saved: ${name}.`);
      fireEvent.click(within(question).getByRole('button', { name: 'Stay' }));
    }
    link.remove();
    expect(control(key)).toHaveValue('3');
  });

  it('says how many setups are chosen and needed, and which are in use', async () => {
    const used = { autoscaling: true, servers: [{ id: '1', name: 'elm' }] };
    answer({ setups: [setup('one', used), setup('two')] });
    await open(`${POOL}#deployment_profiles`, settingsServer(READY));
    await waitFor(() =>
      expect(row('autoscaling/deployment_profiles')).toHaveTextContent(
        '1 chosen, 1 needed. In use now: one (elm).',
      ),
    );
  });

  it('says what could not be read, and reads it again', async () => {
    vi.mocked(compute.getComputeConnections).mockRejectedValue(new Error('No answer'));
    vi.mocked(compute.getComputeSetups).mockRejectedValue(new Error('No answer'));
    vi.mocked(compute.getCloudLabAutoscaling).mockRejectedValue(new Error('It is away'));
    await open(POOL, settingsServer(ON));
    const named = await screen.findByText(
      'Could not read the accounts and server setups: No answer',
    );
    const pool = await within(group('Pool')).findByText(
      'Could not read what auto-scaling does now: It is away',
    );
    answer();
    vi.mocked(compute.getCloudLabAutoscaling).mockResolvedValue(
      autoscalingPool({}, { blocker_code: 'failed_servers', blocker_message: '3 servers failed.' }),
    );
    fireEvent.click(screen.getAllByRole('button', { name: 'Retry' })[0]);
    await waitFor(() => expect(named).not.toBeInTheDocument());
    expect(control('autoscaling.connection_id')).toHaveTextContent('lab');
    // It is read with the others.
    await waitFor(() => expect(pool).not.toBeInTheDocument());
    expect(within(group('Pool')).getByText('3 servers failed.')).toBeVisible();
  });

  it('leads to what the pool does now, whatever that is', async () => {
    await open(POOL);
    expect(within(group('Pool')).getByRole('link', { name: 'What it does now' })).toHaveAttribute(
      'href',
      '/admin/servers?auto-scaling',
    );
  });

  /** What the control plane answers where `key` was reviewed with others that were changed. */
  const changedBeside = (key: string, value: api.ChangedSetting['value']) =>
    new APIError(api.CONFIGURATION_CHANGED, 'Changed meanwhile.', 409, {
      settings: [
        {
          document: 'autoscaling',
          key,
          value,
          revision: 4,
          also_changed: [
            {
              document: 'autoscaling',
              key: 'enabled',
              value: true,
              by: ADA.actor_label,
              at: '2026-12-29T10:00:00Z',
            },
          ],
        },
      ],
    });

  it('asks about a setting that is not among the changes, and saves with it', async () => {
    await open(POOL, settingsServer(READY));
    fireEvent.change(control('autoscaling.cooldown_seconds'), { target: { value: '15' } });
    save.mockRejectedValueOnce(changedBeside('cooldown_seconds', 600));
    const review = await openReview();
    saveIn(review);
    const keep = await within(review).findByRole('button', { name: 'Save with these' });
    expect(review).toHaveTextContent(
      /Auto-scaling › Pool › Auto-scaling is now on, changed by Ada Marsh/,
    );
    fireEvent.click(keep);
    saveIn(review);
    await waitFor(() => expect(save).toHaveBeenCalledTimes(2));
    expect(save.mock.lastCall![0].documents[0]).toMatchObject({
      reviewed: { cooldown_seconds: 4 },
      changes: { cooldown_seconds: 900 },
    });
  });

  it('asks the same of the parameters, of which the server says only that they are set', async () => {
    const before = JSON.stringify({ disk: 'nvme' });
    const states = { ...READY, 'autoscaling/cloudlab.bindings': { value: before } };
    await open(`${POOL}#cloudlab.bindings`, settingsServer(states));
    fireEvent.change(control('autoscaling.cloudlab.bindings'), { target: { value: '{}' } });
    save.mockRejectedValueOnce(changedBeside('cloudlab.bindings', true));
    const review = await openReview();
    saveIn(review);
    fireEvent.click(await within(review).findByRole('button', { name: 'Save with these' }));
    expect(review).toHaveTextContent(`From${before}to{}`);
  });

  it('asks again where the default was changed meanwhile, and sends the new revision', async () => {
    const server = settingsServer({ ...READY, 'compute/cloudlab.duration': { value: 168 } });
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
    vi.mocked(compute.getCloudLabPreferredNodes).mockResolvedValue(FREE);
    await open(POOL, settingsServer({ 'compute/cloudlab.node_types': { value: 'c6620' } }));
    fireEvent.click(within(group('Hardware')).getByRole('button', { name: 'Free nodes' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Add d760' }));
    const table = screen.getByRole('dialog', { name: 'Free node types' });
    expect(table).toHaveTextContent('In order: c6620, d760');
    fireEvent.click(within(table).getByRole('button', { name: 'Done' }));
    expect(row('autoscaling/cloudlab.node_types')).toHaveTextContent('c6620');
    expect(row('autoscaling/cloudlab.node_types')).toHaveTextContent('d760');
  });

  it('asks for one node type alone from what is free', async () => {
    vi.mocked(compute.getCloudLabPreferredNodes).mockResolvedValue(FREE);
    const states = { 'autoscaling/cloudlab.bindings': { value: '{"disk": "nvme"}' } };
    await open(POOL, settingsServer(states));
    fireEvent.click(within(group('Hardware')).getByRole('button', { name: 'Free nodes' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Use only d760' }));
    fireEvent.click(screen.getByRole('button', { name: 'Done' }));
    expect(group('Hardware')).toHaveTextContent('Parameters asks for d760');
    saveIn(await openReview());
    await waitFor(() => expect(save).toHaveBeenCalled());
    const { changes } = save.mock.lastCall![0].documents[0];
    expect(JSON.parse(String(changes['cloudlab.bindings']))).toEqual({
      disk: 'nvme',
      phystype: 'd760',
    });
  });

  it('says what an empty list of node types means, in the row and in the review', async () => {
    const pool = { ...READY, 'autoscaling/provider_id': { value: 'chameleon' } };
    const any = { 'compute/chameleon.node_types': { value: '' } };
    answer({ connections: [{ ...LAB, provider_id: 'chameleon' }, KEY] });
    await open(POOL, settingsServer({ ...pool, ...any }));
    expect(row('autoscaling/chameleon.node_types')).toHaveTextContent('Any type');
    fireEvent.click(control('autoscaling.enabled'));
    const kept = within(await openReview()).getByLabelText('Takes the values of new servers');
    expect(kept).toHaveTextContent('Node types, in orderAny type');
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
    const button = within(group('Pool')).getByRole('button', { name: 'Try again' });
    button.focus();
    fireEvent.click(button);
    await waitFor(() => expect(group('Pool')).not.toHaveTextContent('Stopped'));
    // What it does now stands in the place of the notice, and has the focus.
    const now = within(group('Pool')).getByText('On');
    expect(now.closest('[role="status"]')).not.toBeNull();
    expect(document.activeElement).toContainElement(now);
    expect(await screen.findByText('Auto-scaling can add servers again')).toBeVisible();
  });

  it('says so too if a read finds the pool running while Try again is on its way', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const stopped = autoscalingPool(
      {},
      { blocker_code: 'failed_servers', blocker_message: '3 servers failed in a row.' },
    );
    vi.mocked(compute.getCloudLabAutoscaling).mockResolvedValue(stopped);
    await open(POOL, settingsServer(ON));
    let answer = (_: Awaited<ReturnType<typeof compute.retryAutoscaling>>) => {};
    vi.mocked(compute.retryAutoscaling).mockReturnValue(
      new Promise((resolve) => (answer = resolve)),
    );
    const button = await within(group('Pool')).findByRole('button', { name: 'Try again' });
    button.focus();
    fireEvent.click(button);
    vi.mocked(compute.getCloudLabAutoscaling).mockResolvedValue(autoscalingPool());
    await act(async () => void (await vi.advanceTimersByTimeAsync(30_000)));
    await waitFor(() => expect(button).not.toBeInTheDocument());
    const now = within(group('Pool')).getByText('On');
    expect(document.activeElement).toContainElement(now);
    await act(async () => answer(autoscalingPool()));
    expect(now).toBeInTheDocument();
    expect(await screen.findByText('Auto-scaling can add servers again')).toBeVisible();
  });

  it('leads to the account whose token the pool waits for, and can be turned off before', async () => {
    const waits = 'The pool adds and removes no servers until its account lab has its token again.';
    const last_decision = { action: 'blocked', account: 'lab' };
    vi.mocked(compute.getCloudLabAutoscaling).mockResolvedValue(
      autoscalingPool(
        { connection_id: 'lab' },
        { blocker_code: 'account_needs_token', blocker_message: waits, last_decision },
      ),
    );
    answer({ connections: [{ ...LAB, status: 'needs_token' }, KEY] });
    await open(POOL, settingsServer(ON));
    const pool = within(group('Pool'));
    expect(await pool.findByText(waits)).toBeVisible();
    expect(pool.getByRole('link', { name: 'Open the account' })).toHaveAttribute(
      'href',
      '/admin/settings/servers/cloud-accounts?edit=lab',
    );
    fireEvent.click(control('autoscaling.enabled'));
    saveIn(await openReview());
    await waitFor(() => expect(save).toHaveBeenCalled());
    expect(save.mock.lastCall![0].documents[0].changes).toEqual({ enabled: false });
  });

  it('says nothing of a pool that works or is off', async () => {
    await open(POOL, settingsServer(ON));
    expect(within(group('Pool')).queryByRole('button', { name: 'Try again' })).toBeNull();
    expect(group('Pool')).not.toHaveTextContent('Stopped');
    expect(at()).toBe(POOL);
  });
});
