// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import * as api from '@/lib/api/compute';
import type {
  CloudLabAutoscalingPolicy,
  CloudLabAutoscalingSnapshot,
  ComputeAllocation,
  ComputeCatalog,
  ComputeConnection,
} from '@/lib/api/compute';
import { APIError } from '@/lib/utils/errors';
import { allocationFields, connectionFields, providerFields, renewalPolicy } from '@/test/compute';

import { openAbout } from '../aboutTestFixtures';
import ComputeResources from './ComputeResources';
import SavedConnections from './SavedConnections';
import { chooseOption } from '@/components/ui/__tests__/select';

vi.mock('@/lib/api/compute', () => ({
  generateComputeSshKey: vi.fn(),
  getComputeProviders: vi.fn(),
  getComputeOperations: vi.fn(),
  getComputeConnections: vi.fn(),
  getComputeServers: vi.fn(),
  getCloudLabAutoscaling: vi.fn(),
  getComputeAutomaticSetup: vi.fn(),
  removeComputeConnection: vi.fn(),
  saveComputeConnection: vi.fn(),
  validateComputeConnection: vi.fn(),
}));

const IN_USE =
  'A server or autoscaling still uses this account; remove the server, or choose another account for autoscaling, first.';

const catalog: ComputeCatalog = {
  revision: 0,
  secret_store_configured: true,
  ssh_connection_id: null,
  deployment_profiles: [],
  providers: [
    {
      ...providerFields,
      id: 'existing_ssh',
      label: 'Existing SSH server',
      modes: ['attach'],
      capabilities: {},
      fields: [],
      connection_fields: [],
      secret_label: 'SSH private key',
    },
    {
      ...providerFields,
      id: 'cloudlab',
      label: 'CloudLab',
      modes: ['provision'],
      capabilities: {},
      fields: [],
      connection_fields: [],
    },
    {
      ...providerFields,
      id: 'chameleon',
      label: 'Chameleon',
      modes: ['provision'],
      capabilities: {},
      fields: [],
      connection_fields: [
        {
          key: 'application_credential_id',
          label: 'Application credential ID',
          type: 'text',
          required: true,
          description: 'Create one under Identity → Application Credentials at the site.',
        },
      ],
      secret_label: 'Application credential secret',
    },
  ],
};

function connection(id: string, name: string, provider_id = 'existing_ssh'): ComputeConnection {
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
  };
}

// In list order: three keys nothing uses, between one that servers use, an
// account that a server and auto-scaling use, and the key server setup and
// auto-scaling use.
const connections = [
  connection('spare-key', 'spare key'),
  connection('server-key', 'web key'),
  connection('old-key', 'old key'),
  connection('lab-account', 'lab account', 'cloudlab'),
  connection('control-key', 'control key'),
  connection('last-key', 'last key'),
];

function server(over: Partial<ComputeAllocation>): ComputeAllocation {
  return {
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
  };
}

beforeEach(() => {
  vi.mocked(api.getComputeProviders).mockResolvedValue(catalog);
  vi.mocked(api.getComputeOperations).mockResolvedValue({ operations: [] });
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
  // Only the two connections the list reads.
  const policy: Pick<CloudLabAutoscalingPolicy, 'connection_id'> = {
    connection_id: 'lab-account',
  };
  vi.mocked(api.getCloudLabAutoscaling).mockResolvedValue({
    policy,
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
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

async function openList({
  onChanged = vi.fn(),
  adding,
  using = catalog,
}: { onChanged?: () => void; adding?: string; using?: ComputeCatalog } = {}) {
  render(<SavedConnections catalog={using} adding={adding} onChanged={onChanged} />);
  await screen.findByText('spare key');
  return onChanged;
}

function row(name: string): HTMLElement {
  return screen.getByText(name, { selector: 'p' }).closest('li')!;
}

function confirmRemoval(name: string) {
  fireEvent.click(screen.getByRole('button', { name: `Remove ${name}` }));
  const group = screen.getByRole('alertdialog', { name: `Remove ${name}?` });
  const yes = within(group).getByRole('button', { name: `Delete ${name}` });
  yes.focus();
  fireEvent.click(yes);
}

function listed(name: 'Cloud accounts' | 'SSH keys'): HTMLElement[] {
  return within(screen.getByRole('list', { name })).getAllByRole('listitem');
}

describe('SavedConnections', () => {
  it('lists cloud accounts and SSH keys apart, with Remove only for one nothing uses', async () => {
    await openList();

    const accounts = listed('Cloud accounts');
    const keys = listed('SSH keys');
    const removable = (rows: HTMLElement[]) =>
      rows.map((item) => within(item).queryByRole('button', { name: /^Remove / }) !== null);
    expect(removable(accounts)).toEqual([false]);
    expect(removable(keys)).toEqual([true, false, true, false, true]);
    for (const item of [...accounts, ...keys]) {
      expect(within(item).getByRole('button', { name: /^Check / })).toBeVisible();
      expect(within(item).getByRole('button', { name: /^Edit / })).toBeVisible();
    }
    expect(accounts[0]).toHaveTextContent('CloudLab account · Verified');
    expect(accounts[0]).toHaveTextContent('Used by web-2 and auto-scaling.');
    expect(keys[0]).toHaveTextContent('SSH key · Verified');
    expect(keys[0]).toHaveTextContent('Not used by any server, auto-scaling or Server setup.');
    expect(keys[1]).toHaveTextContent('Used by web-1 and web-2.');
    expect(keys[3]).toHaveTextContent('Used by Server setup.');
  });

  it('keeps the one SSH key every new server signs in with, and says so', async () => {
    await openList({ using: { ...catalog, ssh_connection_id: 'spare-key' } });

    const [spare] = listed('SSH keys');
    expect(spare).toHaveTextContent('Used by every new server.');
    expect(within(spare).queryByRole('button', { name: /^Remove / })).not.toBeInTheDocument();
  });

  it('shows what each SSH key holds: its public key and the machines it may sign in to', async () => {
    const publicKey = 'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIKeptBesideItsPrivateKey';
    vi.mocked(api.getComputeConnections).mockResolvedValue({
      connections: [
        {
          ...connection('spare-key', 'spare key'),
          configuration: { known_hosts: '', public_key: publicKey },
          public_key_fingerprint: 'SHA256:publicHalf',
          host_keys: [],
        },
        {
          ...connection('server-key', 'web key'),
          configuration: { known_hosts: '203.0.113.7 ssh-ed25519 AAAA' },
          public_key_fingerprint: null,
          host_keys: [
            {
              hosts: ['203.0.113.7'],
              type: 'ssh-ed25519',
              fingerprint: 'SHA256:webEd25519',
              marker: null,
            },
            {
              hosts: ['[203.0.113.7]:2222', '|1|hashed'],
              type: 'ecdsa-sha2-nistp256',
              fingerprint: 'SHA256:webEcdsa',
              marker: null,
            },
          ],
        },
        {
          ...connection('garbled-key', 'garbled key'),
          configuration: { known_hosts: '203.0.113.8 ssh-ed25519 AAAA.' },
          host_keys: [],
          unreadable_host_keys: 1,
        },
        connection('lab-account', 'lab account', 'cloudlab'),
      ],
    });
    await openList();

    const spare = row('spare key');
    // The fingerprint sits beside the name, as wherever the key is named.
    expect(spare).toHaveTextContent('spare keySHA256:publicHalf');
    expect(spare).toHaveTextContent(`Public key${publicKey}`);
    expect(within(spare).getByLabelText('Public key of spare key')).toHaveTextContent(publicKey);
    expect(spare).toHaveTextContent(
      'Verified host keysNone. To use this key for Server setup or a machine you already have, add that machine’s host keys with Edit.',
    );
    const web = row('web key');
    // Saved before its public half was kept: Check derives it, which the row says once.
    expect(web).toHaveTextContent(
      'web keyNo fingerprint yet: Check reads it from the private key.',
    );
    expect(web).toHaveTextContent('Public keyNot shown yet.Verified host keys');
    expect(within(web).getAllByText(/Check reads it from the private key/)).toHaveLength(1);
    expect(within(web).queryByLabelText('Public key of web key')).not.toBeInTheDocument();
    expect(web).toHaveTextContent('203.0.113.7 · ED25519 SHA256:webEd25519');
    expect(web).toHaveTextContent('[203.0.113.7]:2222, a hashed host name · ECDSA SHA256:webEcdsa');
    // A line OpenSSH skips is not taken for none.
    expect(row('garbled key')).toHaveTextContent(
      'Verified host keysOne saved line can’t be read, so OpenSSH skips it and this key covers no machine yet. Replace it with Edit.',
    );
    // An account holds neither.
    expect(row('lab account')).not.toHaveTextContent('Verified host keys');
    expect(row('lab account')).not.toHaveTextContent('Public key');
  });

  it('adds an SSH key, then checks it at once', async () => {
    vi.mocked(api.saveComputeConnection).mockResolvedValue({
      connection: { ...connection('new-key', 'deploy key'), status: 'unverified' },
    });
    vi.mocked(api.validateComputeConnection).mockResolvedValue({
      connection: connection('new-key', 'deploy key'),
    });
    const onChanged = await openList();

    fireEvent.click(screen.getByRole('button', { name: 'Add SSH key' }));
    const form = screen.getByRole('form', { name: 'Add SSH key' });
    expect(within(form).getByLabelText('Key name')).toHaveFocus();
    expect(screen.queryByRole('button', { name: 'Add account' })).not.toBeInTheDocument();
    fireEvent.change(within(form).getByLabelText('Key name'), {
      target: { value: 'deploy key' },
    });
    fireEvent.change(within(form).getByLabelText('SSH private key'), {
      target: { value: 'PRIVATE KEY' },
    });
    fireEvent.click(within(form).getByRole('button', { name: 'Save and check' }));

    expect(await screen.findByRole('status')).toHaveTextContent(
      'deploy key was saved and verified.',
    );
    expect(api.saveComputeConnection).toHaveBeenCalledWith({
      name: 'deploy key',
      provider_id: 'existing_ssh',
      configuration: {},
      secret: 'PRIVATE KEY',
    });
    expect(api.validateComputeConnection).toHaveBeenCalledWith('new-key');
    expect(screen.queryByRole('form')).not.toBeInTheDocument();
    const rows = listed('SSH keys');
    expect(rows[0]).toHaveTextContent('deploy key');
    expect(rows[0]).toHaveTextContent('SSH key · Verified');
    expect(onChanged).toHaveBeenCalledOnce();
  });

  it('generates an SSH key, checks it at once, and shows only its public key to copy', async () => {
    const publicKey = 'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIMadeByTheControlPlaneForThisTest';
    const made = {
      ...connection('made-key', 'Chameleon nodes'),
      status: 'unverified',
      configuration: { known_hosts: '', public_key: publicKey },
    };
    vi.mocked(api.generateComputeSshKey).mockResolvedValue({ connection: made });
    vi.mocked(api.validateComputeConnection).mockResolvedValue({
      connection: { ...made, status: 'verified' },
    });
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(window.navigator, 'clipboard', {
      value: { writeText },
      configurable: true,
    });
    const onChanged = await openList();

    fireEvent.click(screen.getByRole('button', { name: 'Generate SSH key' }));
    const form = screen.getByRole('form', { name: 'Generate SSH key' });
    expect(within(form).getByLabelText('Key name')).toHaveFocus();
    expect(screen.queryByRole('button', { name: 'Add SSH key' })).not.toBeInTheDocument();
    fireEvent.change(within(form).getByLabelText('Key name'), {
      target: { value: ' Chameleon nodes ' },
    });
    fireEvent.click(within(form).getByRole('button', { name: 'Generate and check' }));

    expect(await screen.findByRole('status')).toHaveTextContent(
      'Chameleon nodes was saved and verified.',
    );
    expect(api.generateComputeSshKey).toHaveBeenCalledWith('Chameleon nodes');
    expect(api.saveComputeConnection).not.toHaveBeenCalled();
    expect(api.validateComputeConnection).toHaveBeenCalledWith('made-key');
    expect(screen.queryByRole('form')).not.toBeInTheDocument();
    const item = row('Chameleon nodes');
    expect(item).toHaveTextContent('SSH key · Verified');
    expect(within(item).getByLabelText('Public key of Chameleon nodes')).toHaveTextContent(
      publicKey,
    );
    const copy = within(item).getByRole('button', {
      name: 'Copy the public key of Chameleon nodes',
    });
    fireEvent.click(copy);
    await waitFor(() => expect(copy).toHaveTextContent('Copied'));
    expect(writeText).toHaveBeenCalledWith(publicKey);
    expect(onChanged).toHaveBeenCalledOnce();
    // A key saved without a public key, as before it was kept, shows none
    // until Check or a save derives it.
    expect(within(row('spare key')).queryByLabelText(/^Public key of/)).not.toBeInTheDocument();
  });

  it('says how to copy a public key where the browser has no clipboard', async () => {
    const publicKey = 'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIKeptBesideItsPrivateKey';
    vi.mocked(api.getComputeConnections).mockResolvedValue({
      connections: [
        {
          ...connection('spare-key', 'spare key'),
          configuration: { known_hosts: '', public_key: publicKey },
        },
      ],
    });
    // A page served over plain HTTP has none.
    Object.defineProperty(window.navigator, 'clipboard', { value: undefined, configurable: true });
    await openList();

    const copy = within(row('spare key')).getByRole('button', {
      name: 'Copy the public key of spare key',
    });
    fireEvent.click(copy);

    expect(await within(row('spare key')).findByRole('alert')).toHaveTextContent(
      'Could not copy. Select the key and copy it.',
    );
    expect(copy).toHaveTextContent('Copy');
    expect(within(row('spare key')).getByLabelText('Public key of spare key')).toHaveTextContent(
      publicKey,
    );
  });

  it('keeps the generate form open with the refusal when the key cannot be made', async () => {
    vi.mocked(api.generateComputeSshKey).mockRejectedValue(
      new APIError('secret_store_unavailable', 'Compute secret storage is not configured.', 503),
    );
    await openList();

    fireEvent.click(screen.getByRole('button', { name: 'Generate SSH key' }));
    const form = screen.getByRole('form', { name: 'Generate SSH key' });
    fireEvent.click(within(form).getByRole('button', { name: 'Generate and check' }));

    expect(
      await within(form).findByText('Compute secret storage is not configured.'),
    ).toBeVisible();
    expect(api.generateComputeSshKey).toHaveBeenCalledWith('Node SSH key');
    expect(api.validateComputeConnection).not.toHaveBeenCalled();
    fireEvent.click(within(form).getByRole('button', { name: 'Cancel' }));
    expect(screen.queryByRole('form')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Generate SSH key' })).toBeVisible();
  });

  it('adds a Chameleon account with its own fields, and names its check failure', async () => {
    vi.mocked(api.saveComputeConnection).mockResolvedValue({
      connection: {
        ...connection('chi', 'Chameleon account', 'chameleon'),
        status: 'unverified',
      },
    });
    vi.mocked(api.validateComputeConnection).mockRejectedValue(
      new APIError('credential_invalid', 'Chameleon rejected the application credential.', 400),
    );
    vi.mocked(api.getComputeConnections)
      .mockResolvedValueOnce({ connections })
      .mockResolvedValueOnce({
        connections: [
          { ...connection('chi', 'Chameleon account', 'chameleon'), status: 'rejected' },
          ...connections,
        ],
      });
    await openList();

    fireEvent.click(screen.getByRole('button', { name: 'Add account' }));
    let form = screen.getByRole('form', { name: 'Add account' });
    expect(within(form).queryByLabelText('Application credential ID')).not.toBeInTheDocument();
    chooseOption(within(form).getByRole('combobox'), 'Chameleon');
    form = screen.getByRole('form', { name: 'Add account' });
    expect(openAbout('Application credential ID')).toHaveTextContent(
      /Identity → Application Credentials/,
    );
    fireEvent.change(within(form).getByRole('textbox', { name: 'Application credential ID' }), {
      target: { value: 'credential-id' },
    });
    fireEvent.change(within(form).getByLabelText('Application credential secret'), {
      target: { value: 'credential-secret' },
    });
    fireEvent.click(within(form).getByRole('button', { name: 'Save and check' }));

    const refusal = await screen.findByRole('alert');
    expect(refusal).toHaveTextContent(
      'Chameleon account was saved, but it did not pass its check: Chameleon rejected the application credential.',
    );
    expect(api.saveComputeConnection).toHaveBeenCalledWith({
      name: 'Chameleon account',
      provider_id: 'chameleon',
      configuration: { application_credential_id: 'credential-id' },
      secret: 'credential-secret',
    });
    await waitFor(() =>
      expect(row('Chameleon account')).toHaveTextContent('Chameleon account · Rejected'),
    );
    expect(row('Chameleon account')).toContainElement(refusal);
  });

  it('opens the add form a link names, and ignores a provider it does not know', async () => {
    await openList({ adding: 'cloudlab' });
    const form = screen.getByRole('form', { name: 'Add account' });
    expect(within(form).getByRole('combobox')).toHaveTextContent('CloudLab');
    fireEvent.click(within(form).getByRole('button', { name: 'Cancel' }));
    expect(screen.queryByRole('form')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Add account' })).toBeVisible();
    cleanup();

    await openList({ adding: 'unknown' });
    expect(screen.queryByRole('form')).not.toBeInTheDocument();
  });

  it('checks a saved account, and edits one, checking it again after the save', async () => {
    vi.mocked(api.validateComputeConnection).mockImplementation(async (id) => ({
      connection: id === 'server-key' ? connection(id, 'web key 2') : connection(id, 'lab account'),
    }));
    vi.mocked(api.saveComputeConnection).mockResolvedValue({
      connection: { ...connection('server-key', 'web key 2'), revision: 5 },
    });
    const onChanged = await openList();

    fireEvent.click(screen.getByRole('button', { name: 'Check lab account' }));
    expect(await screen.findByRole('status')).toHaveTextContent('lab account is verified.');
    expect(api.validateComputeConnection).toHaveBeenCalledWith('lab-account');

    const edit = screen.getByRole('button', { name: 'Edit web key' });
    fireEvent.click(edit);
    expect(edit).toHaveAttribute('aria-expanded', 'true');
    const name = within(row('web key')).getByLabelText('Key name');
    expect(name).toHaveValue('web key');
    fireEvent.change(name, { target: { value: 'web key 2' } });
    fireEvent.click(within(row('web key')).getByRole('button', { name: 'Save changes' }));

    await waitFor(() =>
      expect(screen.getByRole('status')).toHaveTextContent('web key 2 was saved and verified.'),
    );
    expect(api.saveComputeConnection).toHaveBeenCalledWith(
      { name: 'web key 2', provider_id: 'existing_ssh', configuration: {}, expected_revision: 4 },
      'server-key',
    );
    expect(api.validateComputeConnection).toHaveBeenLastCalledWith('server-key');
    expect(screen.queryByLabelText('Key name')).not.toBeInTheDocument();
    expect(onChanged).toHaveBeenCalledTimes(2);
  });

  it('adds nothing until the control plane can keep credentials', async () => {
    await openList({ using: { ...catalog, secret_store_configured: false } });

    expect(
      screen.getByText(
        'Set the compute credential encryption key, under Settings → Operations → Advanced, to add accounts and SSH keys.',
      ),
    ).toBeVisible();
    expect(screen.queryByRole('button', { name: /^Add / })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Generate SSH key' })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Check spare key' }));
    expect(screen.getByRole('button', { name: 'Edit spare key' })).toHaveAttribute(
      'aria-disabled',
      'true',
    );
    expect(api.validateComputeConnection).not.toHaveBeenCalled();
  });

  it('asks before removing, and Cancel sends nothing and returns to Remove', async () => {
    await openList();

    const remove = screen.getByRole('button', { name: 'Remove spare key' });
    remove.focus();
    fireEvent.click(remove);
    expect(remove).toHaveAttribute('aria-expanded', 'true');
    const group = screen.getByRole('alertdialog', { name: 'Remove spare key?' });
    expect(group).toHaveAccessibleDescription(
      'Its saved credential is deleted. This cannot be undone.',
    );
    const cancel = within(group).getByRole('button', { name: 'Cancel' });
    cancel.focus();
    fireEvent.click(cancel);

    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument();
    await waitFor(() => expect(remove).toHaveFocus());
    expect(api.removeComputeConnection).not.toHaveBeenCalled();
  });

  it('moves focus to the next Remove once one is removed, else the one before, else the heading', async () => {
    vi.mocked(api.removeComputeConnection).mockResolvedValue({ removed: true });
    const onChanged = await openList();

    confirmRemoval('spare key');
    await waitFor(() => expect(screen.queryByText('spare key')).not.toBeInTheDocument());
    expect(api.removeComputeConnection).toHaveBeenCalledWith('spare-key', 4);
    expect(onChanged).toHaveBeenCalledOnce();
    expect(screen.getByRole('status')).toHaveTextContent('spare key was removed.');
    // The key servers use has no Remove: the next one is old key's.
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Remove old key' })).toHaveFocus(),
    );

    confirmRemoval('last key');
    await waitFor(() => expect(screen.queryByText('last key')).not.toBeInTheDocument());
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Remove old key' })).toHaveFocus(),
    );

    confirmRemoval('old key');
    await waitFor(() =>
      expect(screen.getByRole('heading', { name: 'Accounts & SSH keys' })).toHaveFocus(),
    );
    expect(screen.queryByRole('button', { name: /^Remove / })).not.toBeInTheDocument();
    expect(onChanged).toHaveBeenCalledTimes(3);
  });

  it('keeps focus on the delete button while it is sent, and shows a refusal plainly', async () => {
    let refuse: (error: unknown) => void = () => {};
    vi.mocked(api.removeComputeConnection).mockReturnValueOnce(
      new Promise((_, reject) => {
        refuse = reject;
      }),
    );
    const onChanged = await openList();

    confirmRemoval('spare key');
    const sending = screen.getByRole('button', { name: 'Removing…' });
    expect(sending).toHaveFocus();
    expect(sending).toHaveAttribute('aria-disabled', 'true');
    fireEvent.click(sending);
    fireEvent.click(screen.getByRole('button', { name: 'Remove old key' }));
    expect(api.removeComputeConnection).toHaveBeenCalledOnce();
    expect(screen.queryByRole('alertdialog', { name: 'Remove old key?' })).not.toBeInTheDocument();

    await act(async () => refuse(new APIError('connection_in_use', IN_USE, 409)));

    expect(await screen.findByRole('alert')).toHaveTextContent(IN_USE);
    expect(screen.getByRole('button', { name: 'Remove spare key' })).toBeInTheDocument();
    const again = screen.getByRole('button', { name: 'Delete spare key' });
    expect(again).toHaveFocus();
    expect(again).toHaveAttribute('aria-disabled', 'false');
    expect(onChanged).not.toHaveBeenCalled();
  });
});

describe('ComputeResources', () => {
  it('sends setup to Settings: its toolbar links there and adds no account itself', async () => {
    render(<ComputeResources onHostsChanged={vi.fn()} />);
    await waitFor(() => expect(api.getComputeConnections).toHaveBeenCalledOnce());

    const servers = screen.getByRole('region', { name: 'Servers' });
    expect(within(servers).getByRole('link', { name: 'Setup' })).toHaveAttribute(
      'href',
      '/admin/settings?tab=compute',
    );
    for (const name of ['Accounts & SSH keys', 'Server setup', 'Auto-scaling']) {
      expect(within(servers).queryByRole('button', { name })).not.toBeInTheDocument();
    }
  });
});
