// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { saveConfiguration } from '@/lib/api/adminConfiguration';
import * as api from '@/lib/api/compute';
import type {
  CloudLabAutoscalingSnapshot,
  ComputeAllocation,
  ComputeCatalog,
  ComputeConnection,
} from '@/lib/api/compute';
import { APIError } from '@/lib/utils/errors';
import { allocationFields, connectionFields, providerFields, renewalPolicy } from '@/test/compute';
import { held } from '@/test/heldRequest';

import { openAbout } from '../../aboutTestFixtures';
import CloudAccountsPage from './cloud-accounts/page';
import SshKeysPage from './ssh-keys/page';

const search = vi.hoisted(() => ({ value: '' }));
vi.mock('next/navigation', () => ({
  useSearchParams: () => new URLSearchParams(search.value),
}));
const toast = vi.hoisted(() => ({ success: vi.fn() }));
vi.mock('react-hot-toast', () => ({ default: toast }));
vi.mock('@/lib/api/adminConfiguration', async (original) => ({
  ...(await original<typeof import('@/lib/api/adminConfiguration')>()),
  getConfiguration: () => new Promise(() => {}),
  saveConfiguration: vi.fn(),
}));
vi.mock('@/lib/api/compute', async (original) => ({
  ...(await original<typeof import('@/lib/api/compute')>()),
  generateComputeSshKey: vi.fn(),
  getComputeProviders: vi.fn(),
  getComputeConnections: vi.fn(),
  getComputeServers: vi.fn(),
  getCloudLabAutoscaling: vi.fn(),
  getComputeAutomaticSetup: vi.fn(),
  removeComputeConnection: vi.fn(),
  saveComputeConnection: vi.fn(),
  validateComputeConnection: vi.fn(),
}));

const provider = { ...providerFields, capabilities: {}, fields: [], connection_fields: [] };
const catalog: ComputeCatalog = {
  revision: 0,
  secret_store_configured: true,
  ssh_connection_id: 'new-servers',
  deployment_profiles: [],
  providers: [
    {
      ...provider,
      id: 'existing_ssh',
      label: 'Existing SSH server',
      modes: ['attach'],
      secret_label: 'SSH private key',
    },
    { ...provider, id: 'cloudlab', label: 'CloudLab', modes: ['provision'] },
    {
      ...provider,
      id: 'chameleon',
      label: 'Chameleon',
      modes: ['provision'],
      connection_fields: [
        {
          key: 'application_credential_id',
          label: 'Application credential ID',
          type: 'text',
          required: true,
          description: 'Create one in Identity → Application Credentials.',
        },
      ],
      secret_label: 'Application credential secret',
    },
  ],
};

function connection(
  id: string,
  name: string,
  provider_id = 'existing_ssh',
  over: Partial<ComputeConnection> = {},
): ComputeConnection {
  return {
    ...connectionFields,
    id,
    name,
    provider_id,
    configuration: {},
    status: 'verified',
    masked_summary: '',
    revision: 4,
    blocked_reasons: [],
    ...over,
  };
}

const connections = [
  connection('spare-key', 'spare key'),
  connection('server-key', 'web key'),
  connection('new-servers', 'servers'),
  connection('control-key', 'control key'),
  connection('lab-account', 'lab account', 'cloudlab'),
  connection('free-account', 'free account', 'chameleon'),
];

const server = (over: Partial<ComputeAllocation>): ComputeAllocation => ({
  ...allocationFields,
  id: 'web-1',
  name: 'web-1',
  provider_id: 'existing_ssh',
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
});

beforeEach(() => {
  search.value = '';
  vi.mocked(api.getComputeProviders).mockResolvedValue(catalog);
  vi.mocked(api.getComputeConnections).mockResolvedValue({ connections });
  vi.mocked(api.getComputeServers).mockResolvedValue({
    allocations: [
      // An ended server keeps its key until its records are removed.
      server({ state: 'terminated', connection_id: 'server-key' }),
      server({
        id: 'web-2',
        name: 'web-2',
        provider_id: 'cloudlab',
        connection_id: 'lab-account',
        ssh_connection_id: 'server-key',
      }),
    ],
    hosts: [],
    active_host: null,
    observed_at: '2026-12-01T00:00:00Z',
  });
  vi.mocked(api.getCloudLabAutoscaling).mockResolvedValue({
    policy: { connection_id: 'lab-account' },
  } as CloudLabAutoscalingSnapshot);
  vi.mocked(api.getComputeAutomaticSetup).mockResolvedValue({
    revision: 0,
    available: true,
    deployment_sha: null,
    blocked_reasons: [],
    defaults: {
      control: { connection_id: 'control-key', address: '192.0.2.10', port: 22, username: 'ops' },
      chat_network_pool: '10.0.0.0/16',
      dns_server: '192.0.2.53',
      protected_cidrs: ['192.0.2.0/24'],
      slots: 2,
    },
  });
  vi.mocked(api.validateComputeConnection).mockImplementation(async (id) => ({
    connection: connections.find((item) => item.id === id)!,
  }));
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

const row = (name: string) =>
  screen.getByRole('button', { name: `Actions for ${name}` }).closest('tr')!;

function choose(name: string, item: string) {
  const menu = screen.getByRole('button', { name: `Actions for ${name}` });
  menu.focus();
  fireEvent.click(menu);
  fireEvent.click(screen.getByRole('menuitem', { name: item }));
}

async function openAccounts() {
  render(<CloudAccountsPage />);
  await screen.findByText('lab account');
}

async function openKeys() {
  render(<SshKeysPage />);
  await screen.findByText('spare key');
}

describe('Cloud accounts', () => {
  it('lists the accounts, each with its provider, its state and what uses it', async () => {
    vi.mocked(api.getComputeConnections).mockResolvedValue({
      connections: [
        ...connections,
        connection('new', 'new account', 'cloudlab', {
          status: 'unverified',
          blocked_reasons: [{ code: 'connection_unverified', message: 'Validate it first.' }],
        }),
        connection('bad', 'bad account', 'cloudlab', {
          status: 'rejected',
          blocked_reasons: [{ code: 'credential_invalid', message: 'CloudLab refused the token.' }],
        }),
        connection('old', 'old account', 'cloudlab', {
          status: 'needs_token',
          observed_at: new Date().toISOString(),
          blocked_reasons: [{ code: 'credential_address_changed', message: 'Enter it again.' }],
        }),
      ],
    });
    await openAccounts();
    // The browser's tab names the page, and not Settings, which it belongs to.
    expect(document.title).toMatch(/^Cloud accounts · Admin/);
    expect(row('lab account')).toHaveTextContent('CloudLab');
    expect(row('lab account')).toHaveTextContent('Checked');
    expect(row('lab account')).toHaveTextContent('Auto-scaling, 1 server');
    expect(row('free account')).toHaveTextContent('Nothing');
    expect(row('new account')).toHaveTextContent('Not checked');
    expect(row('new account')).not.toHaveTextContent('Validate it first.');
    expect(row('bad account')).toHaveTextContent('RefusedCloudLab refused the token.');
    // The time is that of the last check, which this state does not come from.
    expect(row('old account')).toHaveTextContent('Token neededEnter it again.');
    expect(screen.queryByText('spare key')).not.toBeInTheDocument();
  });

  it('opens the form of the account that its address names, once', async () => {
    window.history.replaceState(
      null,
      '',
      '/admin/settings/servers/cloud-accounts?edit=lab-account',
    );
    search.value = 'edit=lab-account';
    await openAccounts();
    const dialog = screen.getByRole('dialog', { name: 'Edit lab account' });
    expect(within(dialog).getByPlaceholderText('Leave blank to keep the current credential'));
    // A reload or Back does not open it again.
    expect(window.location.search).toBe('');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    cleanup();
    search.value = 'edit=gone';
    await openAccounts();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    cleanup();
    // One whose saved token is not used says that it has to be entered.
    vi.mocked(api.getComputeConnections).mockResolvedValue({
      connections: connections.map((it) => ({ ...it, status: 'needs_token' as const })),
    });
    search.value = 'edit=lab-account';
    await openAccounts();
    expect(screen.getByPlaceholderText('Enter the token again')).toBeInTheDocument();
  });

  it('names the servers that use an account once it is opened', async () => {
    await openAccounts();
    fireEvent.click(within(row('lab account')).getByText('Auto-scaling, 1 server'));
    const drawer = screen.getByRole('dialog', { name: 'lab account' });
    expect(drawer).toHaveTextContent('CloudLab');
    expect(drawer).toHaveTextContent('Auto-scaling');
    expect(within(drawer).getByRole('link', { name: 'web-2' })).toHaveAttribute(
      'href',
      '/admin/servers/web-2',
    );
    fireEvent.click(within(drawer).getByRole('button', { name: 'Close' }));
    fireEvent.click(screen.getByRole('button', { name: 'free account' }));
    expect(screen.getByRole('dialog', { name: 'free account' })).toHaveTextContent(
      'Used byNothing',
    );
  });

  it('says who added an account and when, as far as either was recorded', async () => {
    const added_by = {
      actor_id: 'admin:acc-ada',
      actor_type: 'admin' as const,
      actor_account_id: 'acc-ada',
      actor_label: 'Ada Marsh',
      actor_deleted: false,
      actor_erased: false,
    };
    const created_at = new Date(Date.now() - 2 * 3_600_000).toISOString();
    vi.mocked(api.getComputeConnections).mockResolvedValue({
      connections: [
        connection('lab-account', 'lab account', 'cloudlab', { created_at, added_by }),
        connection('old-account', 'old account', 'cloudlab', { created_at: null }),
        connection('kept-account', 'kept account', 'cloudlab', { created_at }),
      ],
    });
    await openAccounts();
    fireEvent.click(screen.getByRole('button', { name: 'lab account' }));
    const drawer = screen.getByRole('dialog', { name: 'lab account' });
    expect(drawer).toHaveTextContent('Added 2h ago by Ada Marsh');
    fireEvent.click(within(drawer).getByRole('button', { name: 'Close' }));
    fireEvent.click(screen.getByRole('button', { name: 'old account' }));
    const old = screen.getByRole('dialog', { name: 'old account' });
    expect(old).not.toHaveTextContent('Added');
    fireEvent.click(within(old).getByRole('button', { name: 'Close' }));
    fireEvent.click(screen.getByRole('button', { name: 'kept account' }));
    const kept = screen.getByRole('dialog', { name: 'kept account' });
    expect(within(kept).getByText(/^Added/)).toHaveTextContent(/^Added 2h ago$/);
  });

  it('adds an account with its own fields, and says in its row why the check refused it', async () => {
    const added = connection('chi', 'Chameleon account', 'chameleon', { status: 'unverified' });
    vi.mocked(api.saveComputeConnection).mockImplementation(async () => {
      vi.mocked(api.getComputeConnections).mockResolvedValue({
        connections: [{ ...added, status: 'rejected' }, ...connections],
      });
      return { connection: added };
    });
    vi.mocked(api.validateComputeConnection).mockRejectedValue(
      new APIError('credential_invalid', 'Chameleon rejected the application credential.', 400),
    );
    await openAccounts();
    fireEvent.click(screen.getByRole('button', { name: 'Add account' }));
    const form = screen.getByRole('dialog', { name: 'Add a cloud account' });
    expect(within(form).queryByLabelText('Application credential ID')).not.toBeInTheDocument();
    fireEvent.click(within(form).getByRole('radio', { name: 'Chameleon' }));
    expect(openAbout('Application credential ID')).toHaveTextContent(/Application Credentials/);
    fireEvent.change(within(form).getByRole('textbox', { name: 'Application credential ID' }), {
      target: { value: 'credential-id' },
    });
    fireEvent.change(within(form).getByLabelText('Application credential secret'), {
      target: { value: 'credential-secret' },
    });
    fireEvent.click(within(form).getByRole('button', { name: 'Add and check' }));

    // Its state is under the name on a phone and in a column elsewhere: one of the two is drawn.
    const [refusal] = await screen.findAllByRole('alert');
    expect(refusal).toHaveTextContent('Chameleon rejected the application credential.');
    expect(row('Chameleon account')).toContainElement(refusal);
    await waitFor(() => expect(row('Chameleon account')).toHaveTextContent('Refused'));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(api.saveComputeConnection).toHaveBeenCalledWith({
      name: 'Chameleon account',
      provider_id: 'chameleon',
      configuration: { application_credential_id: 'credential-id' },
      secret: 'credential-secret',
    });
    // Only an SSH key becomes the one that new servers accept.
    expect(saveConfiguration).not.toHaveBeenCalled();
  });

  it('opens the form a link names, and any provider where it names an unknown one', async () => {
    search.value = 'add=chameleon';
    window.history.replaceState(null, '', '/admin/settings/servers/cloud-accounts?add=chameleon');
    await openAccounts();
    expect(screen.getByRole('radio', { name: 'Chameleon' })).toBeChecked();
    // A reload or Back does not open it again.
    expect(window.location.search).toBe('');
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    cleanup();

    search.value = 'add=unknown';
    await openAccounts();
    expect(screen.getByRole('radio', { name: 'CloudLab' })).toBeChecked();
  });

  it('leads back to where it was opened from, also once the form that was asked for is closed', async () => {
    search.value = 'add=cloudlab&from=add-server';
    render(<CloudAccountsPage />);
    const dialog = await screen.findByRole('dialog', { name: 'Add a cloud account' });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Close' }));
    expect(screen.getByRole('link', { name: 'Back to Add server' })).toHaveAttribute(
      'href',
      '/admin/servers/add',
    );
    cleanup();
    search.value = '';
    render(<CloudAccountsPage />);
    expect(await screen.findByRole('link', { name: 'Servers settings' })).toHaveAttribute(
      'href',
      '/admin/settings/servers',
    );
  });

  it('checks an account again, and says so in its row meanwhile', async () => {
    const answer = held<{ connection: ComputeConnection }>();
    vi.mocked(api.validateComputeConnection).mockReturnValue(answer.promise);
    await openAccounts();
    choose('lab account', 'Check');
    expect(within(row('lab account')).getAllByRole('status')[0]).toHaveTextContent('Checking…');
    await answer.answer({ connection: connections[4] });
    expect(api.validateComputeConnection).toHaveBeenCalledWith('lab-account');
    expect(toast.success).toHaveBeenCalledWith('lab account works');
    expect(row('lab account')).toHaveTextContent('Checked');
  });

  it('says what uses an account that cannot be removed, and sends nothing', async () => {
    await openAccounts();
    choose('lab account', 'Remove');
    const dialog = screen.getByRole('dialog', { name: 'lab account is in use' });
    expect(dialog).toHaveTextContent('Auto-scaling');
    expect(within(dialog).getByRole('link', { name: 'web-2' })).toHaveAttribute(
      'href',
      '/admin/servers/web-2',
    );
    fireEvent.click(within(dialog).getByRole('button', { name: 'Close' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(api.removeComputeConnection).not.toHaveBeenCalled();
  });

  it('asks before it removes one, keeps the question with a refusal, and then takes the row away', async () => {
    vi.mocked(api.removeComputeConnection)
      .mockRejectedValueOnce(new APIError('connection_in_use', 'A server still uses it.', 409))
      .mockImplementationOnce(async () => {
        vi.mocked(api.getComputeConnections).mockResolvedValue({
          connections: connections.filter(({ id }) => id !== 'free-account'),
        });
        return { removed: true };
      });
    await openAccounts();
    choose('free account', 'Remove');
    const dialog = screen.getByRole('dialog', { name: 'Remove free account?' });
    expect(dialog).toHaveTextContent('Its credential is deleted here. This cannot be undone.');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Remove' }));
    expect(await within(dialog).findByText('A server still uses it.')).toBeVisible();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Remove' }));
    await waitFor(() => expect(screen.queryByText('free account')).not.toBeInTheDocument());
    expect(api.removeComputeConnection).toHaveBeenLastCalledWith('free-account', 4);
    expect(toast.success).toHaveBeenCalledWith('free account removed');
    await waitFor(() => expect(screen.getByRole('heading', { level: 1 })).toHaveFocus());
  });
});

describe('SSH keys', () => {
  it('lists the keys, marks the one new servers accept, and shows no account', async () => {
    await openKeys();
    expect(within(row('servers')).getByText('New servers', { selector: 'span' })).toBeVisible();
    expect(row('web key')).toHaveTextContent('2 servers');
    expect(row('control key')).toHaveTextContent('Server setup');
    expect(row('spare key')).toHaveTextContent('Nothing');
    expect(screen.queryByText('lab account')).not.toBeInTheDocument();
  });

  it('says behind the (i) of each list what chooses from it', async () => {
    await openAccounts();
    expect(openAbout('Cloud accounts')).toHaveTextContent(
      'Add server and auto-scaling choose from these accounts.',
    );
    cleanup();
    await openKeys();
    expect(openAbout('SSH keys')).toHaveTextContent(
      /^New servers and Server setup use the one that is chosen in Settings › Servers\./,
    );
  });

  it('opens a key: its public half, the machines it may sign in to, and what uses it', async () => {
    const publicKey = 'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIKeptBesideItsPrivateKey';
    vi.mocked(api.getComputeConnections).mockResolvedValue({
      connections: [
        connection('spare-key', 'spare key', 'existing_ssh', {
          configuration: { known_hosts: '', public_key: publicKey },
          public_key_fingerprint: 'SHA256:publicHalf',
          host_keys: [],
        }),
        connection('server-key', 'web key', 'existing_ssh', {
          host_keys: [
            {
              hosts: ['[203.0.113.7]:2222', '|1|hashed'],
              type: 'ecdsa-sha2-nistp256',
              fingerprint: 'SHA256:webEcdsa',
              marker: null,
            },
          ],
          unreadable_host_keys: 1,
        }),
      ],
    });
    await openKeys();
    expect(row('spare key')).toHaveTextContent('SHA256:publicHalf');
    expect(row('web key')).toHaveTextContent('Check reads its fingerprint');
    fireEvent.click(screen.getByRole('button', { name: 'spare key' }));
    let drawer = screen.getByRole('dialog', { name: 'spare key' });
    expect(within(drawer).getByLabelText('Public key of spare key')).toHaveTextContent(publicKey);
    expect(
      within(drawer).getByRole('button', { name: 'Copy the public key of spare key' }),
    ).toBeVisible();
    expect(drawer).toHaveTextContent('Used byNothing');
    expect(drawer).toHaveTextContent('FingerprintED25519 SHA256:publicHalf');
    fireEvent.click(within(drawer).getByRole('button', { name: 'Close' }));

    fireEvent.click(screen.getByRole('button', { name: 'web key' }));
    drawer = screen.getByRole('dialog', { name: 'web key' });
    expect(drawer).toHaveTextContent(
      '[203.0.113.7]:2222, a hashed host name · ECDSA SHA256:webEcdsa',
    );
    // A line OpenSSH skips is not taken for none.
    expect(drawer).toHaveTextContent(/can’t be read/);
    expect(within(drawer).getByRole('link', { name: 'web-1' })).toHaveAttribute(
      'href',
      '/admin/servers/web-1',
    );
  });

  it('checks the first key and leaves the choice of it to the settings', async () => {
    const made = connection('made', 'servers', 'existing_ssh', { status: 'unverified' });
    vi.mocked(api.getComputeProviders).mockResolvedValue({ ...catalog, ssh_connection_id: null });
    vi.mocked(api.getComputeConnections).mockResolvedValue({ connections: [] });
    vi.mocked(api.generateComputeSshKey).mockImplementation(async () => {
      vi.mocked(api.getComputeConnections).mockResolvedValue({ connections: [made] });
      return { connection: made };
    });
    vi.mocked(api.validateComputeConnection).mockResolvedValue({
      connection: { ...made, status: 'verified' },
    });
    render(<SshKeysPage />);
    await screen.findByText('No SSH keys yet.');
    fireEvent.click(screen.getByRole('button', { name: 'Create key' }));
    const dialog = screen.getByRole('dialog', { name: 'Create an SSH key' });
    expect(within(dialog).getByLabelText('Name')).toHaveValue('servers');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Create' }));
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('servers works'));
    expect(api.generateComputeSshKey).toHaveBeenCalledWith('servers');
    expect(saveConfiguration).not.toHaveBeenCalled();
  });

  it('chooses no key when one that is there is checked', async () => {
    vi.mocked(api.getComputeProviders).mockResolvedValue({ ...catalog, ssh_connection_id: null });
    await openKeys();
    choose('spare key', 'Check');
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('spare key works'));
    expect(saveConfiguration).not.toHaveBeenCalled();
  });

  it('says why the check of a key refuses it', async () => {
    vi.mocked(api.validateComputeConnection).mockRejectedValue(new Error('It does not load.'));
    await openKeys();
    choose('spare key', 'Check');
    const [refusal] = await screen.findAllByRole('alert');
    expect(refusal).toHaveTextContent('It does not load.');
  });

  it('offers a name that no key has, and keeps the form with a refusal', async () => {
    vi.mocked(api.generateComputeSshKey).mockRejectedValue(
      new APIError('secret_store_unavailable', 'Compute secret storage is not configured.', 503),
    );
    await openKeys();
    fireEvent.click(screen.getByRole('button', { name: 'Create key' }));
    const dialog = screen.getByRole('dialog', { name: 'Create an SSH key' });
    expect(within(dialog).getByLabelText('Name')).toHaveValue('servers 2');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Create' }));
    expect(
      await within(dialog).findByText('Compute secret storage is not configured.'),
    ).toBeVisible();
    expect(api.validateComputeConnection).not.toHaveBeenCalled();
  });

  it('edits a key without asking for its private half, and checks it after', async () => {
    vi.mocked(api.saveComputeConnection).mockResolvedValue({
      connection: connection('server-key', 'web key 2', 'existing_ssh', { revision: 5 }),
    });
    await openKeys();
    choose('web key', 'Edit');
    const dialog = screen.getByRole('dialog', { name: 'Edit web key' });
    const name = within(dialog).getByLabelText('Key name');
    expect(name).toHaveValue('web key');
    fireEvent.change(name, { target: { value: 'web key 2' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save and check' }));
    await waitFor(() => expect(api.validateComputeConnection).toHaveBeenCalledWith('server-key'));
    expect(api.saveComputeConnection).toHaveBeenCalledWith(
      { name: 'web key 2', provider_id: 'existing_ssh', configuration: {}, expected_revision: 4 },
      'server-key',
    );
  });
});

describe.each([
  ['Cloud accounts', openAccounts, ['Add account'], 'lab account'],
  ['SSH keys', openKeys, ['Add mine', 'Create key'], 'spare key'],
] as const)('%s', (_page, open, adds, name) => {
  it('adds, edits and checks nothing until a credential can be kept', async () => {
    vi.mocked(api.getComputeProviders).mockResolvedValue({
      ...catalog,
      secret_store_configured: false,
    });
    await open();
    expect(screen.getByRole('alert')).toHaveTextContent(
      'Nothing can be added before the server credential key is set.',
    );
    for (const add of adds) expect(screen.getByRole('button', { name: add })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: `Actions for ${name}` }));
    for (const item of ['Check', 'Edit'])
      expect(screen.getByRole('menuitem', { name: item })).toBeDisabled();
    expect(screen.getByRole('menuitem', { name: 'Remove' })).toBeEnabled();
  });

  it('is for admins only', async () => {
    vi.mocked(api.getComputeProviders).mockRejectedValue(
      new APIError('FORBIDDEN', 'Forbidden', 403),
    );
    render(_page === 'SSH keys' ? <SshKeysPage /> : <CloudAccountsPage />);
    expect(await screen.findByText('Admin access required')).toBeVisible();
  });
});
