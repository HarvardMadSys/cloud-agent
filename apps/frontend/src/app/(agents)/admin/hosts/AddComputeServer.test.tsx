// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import type { ComponentProps } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import * as api from '@/lib/api/compute';
import type {
  ComputeCatalog,
  ComputeConnection,
  ComputeOperation,
  ServerCheck,
} from '@/lib/api/compute';
import { connectionFields, operationFields, passingCheck, providerFields } from '@/test/compute';
import { expectReady } from '@/test/heldRequest';
import { optionNames } from '@/components/ui/__tests__/select';

import { serverDrafts } from '@/lib/serverDrafts';
import AddComputeServer from './AddComputeServer';

vi.mock('@/lib/api/compute', () => ({
  checkComputeServer: vi.fn(),
  createComputeServer: vi.fn(),
  getComputeOperations: vi.fn(),
  importComputeResource: vi.fn(),
  saveComputeConnection: vi.fn(),
}));

const catalog: ComputeCatalog = {
  revision: 0,
  secret_store_configured: true,
  ssh_connection_id: 'ssh-account',
  deployment_profiles: [{ id: 'secure-kata', label: 'Kata isolation' }],
  providers: [
    {
      ...providerFields,
      id: 'existing_ssh',
      label: 'Existing SSH server',
      modes: ['attach'],
      capabilities: {},
      fields: [
        { key: 'address', label: 'Host address', type: 'text', required: true },
        { key: 'username', label: 'SSH user', type: 'text', required: true, section: 'access' },
      ],
      connection_fields: [{ key: 'known_hosts', label: 'Verified host keys', type: 'textarea' }],
      secret_label: 'SSH private key',
    },
  ],
};
const connections: ComputeConnection[] = [
  {
    ...connectionFields,
    id: 'ssh-account',
    name: 'Lab key',
    provider_id: 'existing_ssh',
    configuration: { known_hosts: 'verified-public-key' },
    status: 'verified',
    masked_summary: 'SSH credential configured',
    revision: 1,
    blocked_reasons: [],
    public_key_fingerprint: 'SHA256:labKey',
  },
];
const sudo = {
  code: 'privileged_deploy',
  message: 'The SSH user needs passwordless sudo: add a NOPASSWD rule for it in /etc/sudoers.d.',
};
const storage = {
  code: 'data_mount_unavailable',
  message: 'Sandbox storage must be a writable mount point, such as a mounted data disk.',
};

function operation(): ComputeOperation {
  return {
    ...operationFields,
    id: 'op-a',
    request_id: 'req-a',
    kind: 'acquire',
    allocation_id: 'resource-a',
    state: 'running',
    step: 'deploying',
    message: 'Deploying',
    created_at: '2026-12-09T01:00:00Z',
    updated_at: '2026-12-09T01:00:00Z',
    allowed_actions: [],
    blocked_reasons: [],
  };
}

beforeEach(() => {
  serverDrafts.clear();
  vi.resetAllMocks();
  vi.mocked(api.checkComputeServer).mockResolvedValue({ check: passingCheck() });
  vi.mocked(api.createComputeServer).mockResolvedValue({ operation: operation() });
  vi.mocked(api.getComputeOperations).mockResolvedValue({ operations: [] });
});
afterEach(cleanup);

type AddProps = ComponentProps<typeof AddComputeServer>;

/** The form, which reads again what it shows unless `reread` answers something else. */
function Add({
  catalog: offered = catalog,
  connections: saved = connections,
  ...props
}: Partial<AddProps>) {
  return (
    <AddComputeServer
      catalog={offered}
      connections={saved}
      reread={async () => ({ catalog: offered, connections: saved })}
      onOperation={vi.fn()}
      {...props}
    />
  );
}
function renderAdd(onOperation = vi.fn()) {
  render(<Add onOperation={onOperation} />);
  return onOperation;
}
function fillSshForm(path = '/home/agent/cloud-agent') {
  fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'Test server' } });
  fireEvent.change(screen.getByLabelText('Host address'), { target: { value: 'host.example' } });
  fireEvent.change(screen.getByLabelText('SSH user'), { target: { value: 'agent' } });
  fireEvent.change(screen.getByLabelText('Folder for sandboxes'), { target: { value: path } });
}
const add = () => fireEvent.click(screen.getByRole('button', { name: 'Check and add' }));

describe('adding an existing SSH server', () => {
  it('checks the server, then submits SSH credential references and leaves deployment selection to the server', async () => {
    let finish: (value: { check: ServerCheck }) => void = () => undefined;
    vi.mocked(api.checkComputeServer).mockReturnValueOnce(
      new Promise((resolve) => {
        finish = resolve;
      }),
    );
    const next = operation();
    const receive = renderAdd();
    expect(screen.queryByLabelText('Agent deployment')).not.toBeInTheDocument();
    expect(screen.queryByText('Deployment settings')).not.toBeInTheDocument();
    expect(screen.getByLabelText('Folder for sandboxes')).toHaveValue('');
    expect(screen.getByLabelText('Folder for sandboxes')).toBeRequired();
    fillSshForm(' /mnt/custom-data/ ');
    add();
    // It says it is checking the server while the check runs, and creates nothing yet.
    expect(await screen.findByRole('button', { name: 'Checking…' })).toHaveAttribute(
      'aria-disabled',
      'true',
    );
    expect(api.createComputeServer).not.toHaveBeenCalled();
    finish({ check: passingCheck() });
    await waitFor(() => expect(receive).toHaveBeenCalledWith(next, true));
    expectReady(await screen.findByRole('button', { name: 'Check and add' }));
    // It names no key: the machine must hold the one key every server signs in with.
    const key = screen.getByRole('region', { name: 'Let the service sign in' });
    expect(key).toHaveTextContent('Add this key to ~/.ssh/authorized_keys on the server first.');
    expect(key).toHaveTextContent('Lab keySHA256:labKey');
    expect(screen.queryByRole('combobox', { name: /SSH key/ })).not.toBeInTheDocument();
    const checked = {
      provider_id: 'existing_ssh',
      configuration: { address: 'host.example', username: 'agent' },
      sandbox_storage_path: '/mnt/custom-data',
    };
    // The machine is checked first, with the values of the server it adds.
    expect(api.checkComputeServer).toHaveBeenCalledWith(
      { ...checked, deployment_profile: undefined },
      expect.any(AbortSignal),
    );
    expect(vi.mocked(api.checkComputeServer).mock.invocationCallOrder[0]).toBeLessThan(
      vi.mocked(api.createComputeServer).mock.invocationCallOrder[0],
    );
    expect(api.createComputeServer).toHaveBeenCalledWith(
      expect.objectContaining({ ...checked, mode: 'attach' }),
    );
    expect(vi.mocked(api.createComputeServer).mock.calls[0][0]).not.toHaveProperty(
      'deployment_profile',
    );
    for (const call of [api.checkComputeServer, api.createComputeServer]) {
      expect(JSON.stringify(vi.mocked(call).mock.calls)).not.toContain('verified-public-key');
    }
  });

  it('adds nothing when the check fails, shows the fixes, and adds the server once it passes', async () => {
    vi.mocked(api.checkComputeServer).mockResolvedValueOnce({
      check: passingCheck({ ready: false, blocked_reasons: [sudo, storage] }),
    });
    const receive = renderAdd();
    fillSshForm();
    add();
    expect(await screen.findByText('host.example is not ready. Nothing was added.')).toBeVisible();
    expect(screen.getByText(sudo.message)).toBeVisible();
    expect(screen.getByText(storage.message)).toBeVisible();
    // Each fix names the machine it is for, not whichever one a terminal is open on.
    expect(
      screen.getByText('Run on host.example, as an account that can already use sudo:'),
    ).toBeVisible();
    expect(
      screen.getByText('To bind a folder on the system disk, run on host.example:'),
    ).toBeVisible();
    // The sudoers rule is validated before it is installed, already read-only.
    expect(
      screen.getByText(
        /echo 'agent ALL=\(ALL\) NOPASSWD:ALL' > "\$rule" sudo visudo -cf "\$rule" && sudo install -m 0440 -o root -g root "\$rule" \/etc\/sudoers\.d\/90-cloud-agent/,
      ),
    ).toBeVisible();
    expect(
      screen.getByText(/'\/home\/agent\/cloud-agent \/home\/agent\/cloud-agent none bind 0 0'/),
    ).toBeVisible();
    expect(screen.getByText('Fix the server, then press Check and add again.')).toBeVisible();
    expect(api.createComputeServer).not.toHaveBeenCalled();
    expect(receive).not.toHaveBeenCalled();

    // The machine was fixed: the same button checks again, then adds it.
    add();
    await waitFor(() => expect(receive).toHaveBeenCalledWith(operation(), true));
    expect(api.checkComputeServer).toHaveBeenCalledTimes(2);
    expect(api.createComputeServer).toHaveBeenCalledTimes(1);
    expect(screen.queryByText(/is not ready/)).not.toBeInTheDocument();
  });

  it('names a machine that could not be checked, and gives no commands for it', async () => {
    const reason = {
      code: 'ssh_connection_failed',
      message: 'Cloud Agent could not sign in over SSH.',
    };
    vi.mocked(api.checkComputeServer).mockResolvedValueOnce({
      check: passingCheck({
        ready: false,
        reachable: false,
        operating_system: null,
        architecture: null,
        blocked_reasons: [reason],
      }),
    });
    renderAdd();
    fillSshForm();
    add();
    expect(
      await screen.findByText('Cloud Agent could not check host.example. Nothing was added.'),
    ).toBeVisible();
    expect(screen.getByText(reason.message)).toBeVisible();
    expect(screen.queryByText(/NOPASSWD/)).not.toBeInTheDocument();
    expect(api.createComputeServer).not.toHaveBeenCalled();
  });

  it('re-sends a create whose response was lost without checking the machine again', async () => {
    // The first create may have been recorded and hold the only free setup, so
    // a second check would be refused before the create could be recovered.
    vi.mocked(api.checkComputeServer)
      .mockResolvedValueOnce({ check: passingCheck() })
      .mockRejectedValue(new Error('All configured server setups are in use.'));
    vi.mocked(api.createComputeServer)
      .mockRejectedValueOnce(new Error('Connection interrupted'))
      .mockResolvedValueOnce({ operation: operation() });
    const receive = renderAdd();
    fillSshForm();
    add();
    expect(await screen.findByRole('alert')).toHaveTextContent('Connection interrupted');
    add();
    await waitFor(() => expect(receive).toHaveBeenCalledWith(operation(), true));
    expect(api.checkComputeServer).toHaveBeenCalledTimes(1);
    const [first, second] = vi.mocked(api.createComputeServer).mock.calls;
    expect(second[0].request_id).toBe(first[0].request_id);
  });

  it('drops a failed check as soon as the values it checked change', async () => {
    vi.mocked(api.checkComputeServer).mockResolvedValueOnce({
      check: passingCheck({ ready: false, blocked_reasons: [storage] }),
    });
    renderAdd();
    fillSshForm();
    add();
    expect(await screen.findByText(storage.message)).toBeVisible();
    fireEvent.change(screen.getByLabelText('Folder for sandboxes'), {
      target: { value: '/mnt/data' },
    });
    expect(screen.queryByText(storage.message)).not.toBeInTheDocument();
    expect(api.createComputeServer).not.toHaveBeenCalled();
  });

  it('keeps the form and reports a check the control plane refused', async () => {
    vi.mocked(api.checkComputeServer).mockRejectedValueOnce(
      new Error('All configured server setups are in use.'),
    );
    renderAdd();
    fillSshForm();
    add();
    expect(await screen.findByText('All configured server setups are in use.')).toBeVisible();
    expect(api.createComputeServer).not.toHaveBeenCalled();
    expect(api.getComputeOperations).not.toHaveBeenCalled();
    expect(screen.getByLabelText('Host address')).toHaveValue('host.example');
  });
});

describe('adding a CloudLab server', () => {
  const setting = { setting: true, required: true, type: 'text' } as const;
  const cloudLab = (
    profileName: string,
    signInKey: string | null = 'ssh-account',
  ): ComputeCatalog => ({
    ...catalog,
    ssh_connection_id: signInKey,
    providers: [
      ...catalog.providers,
      {
        ...providerFields,
        id: 'cloudlab',
        label: 'CloudLab',
        modes: ['provision', 'attach'],
        capabilities: { import: true },
        requires_ssh_connection: true,
        fields: [
          { ...setting, key: 'project', label: 'CloudLab project', default: 'research' },
          {
            key: 'external_id',
            label: 'Experiment UUID',
            type: 'text',
            required: true,
            modes: ['attach'],
          },
          {
            ...setting,
            key: 'profile_name',
            label: 'Template name',
            default: profileName,
            modes: ['provision'],
          },
          {
            key: 'duration',
            label: 'Initial duration (hours)',
            type: 'number',
            default: 4,
            modes: ['provision'],
          },
          {
            ...setting,
            key: 'node_types',
            label: 'Preferred node types',
            type: 'string_list',
            required: false,
            default: ['r650', 'r6525'],
            modes: ['provision'],
          },
          {
            ...setting,
            key: 'ssh_username',
            label: 'CloudLab SSH user',
            default: 'researcher',
            deployment_only: true,
            section: 'access',
          },
        ],
        connection_fields: [],
        secret_label: 'Portal API token',
      },
    ],
  });
  const account: ComputeConnection = {
    ...connections[0],
    id: 'cloudlab-account',
    name: 'Lab account',
    provider_id: 'cloudlab',
    configuration: {},
  };
  function renderCloudLab(profileName = 'worker', signInKey: string | null = 'ssh-account') {
    render(
      <Add catalog={cloudLab(profileName, signInKey)} connections={[...connections, account]} />,
    );
    fireEvent.click(screen.getByRole('radio', { name: /CloudLab/ }));
  }

  it('shows what Settings set up and sends none of it, so the control plane fills it', async () => {
    renderCloudLab();
    const saved = screen.getByRole('region', { name: 'From settings' });
    for (const text of ['research', 'worker', 'r650, r6525', 'researcher']) {
      expect(saved).toHaveTextContent(text);
    }
    // The one key Settings names: no SSH key is chosen here.
    expect(saved).toHaveTextContent('Lab keySHA256:labKey');
    expect(screen.getByRole('link', { name: 'Change the SSH key' })).toHaveAttribute(
      'href',
      '/admin/settings/servers?from=add-server#compute-setting-ssh-key',
    );
    expect(screen.queryByRole('region', { name: 'SSH access' })).not.toBeInTheDocument();
    expect(screen.queryByText('Select…')).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'CloudLab settings' })).toHaveAttribute(
      'href',
      '/admin/settings/servers?from=add-server#compute-setting-cloudlab',
    );
    for (const label of ['CloudLab project', 'Template name', 'CloudLab SSH user']) {
      expect(screen.queryByLabelText(label)).not.toBeInTheDocument();
    }
    fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'Experiment' } });
    fireEvent.click(screen.getByRole('button', { name: 'Create server' }));
    await waitFor(() =>
      expect(api.createComputeServer).toHaveBeenCalledWith(
        expect.objectContaining({
          provider_id: 'cloudlab',
          connection_id: 'cloudlab-account',
          configuration: { duration: 4 },
        }),
      ),
    );
    expect(vi.mocked(api.createComputeServer).mock.calls[0][0]).not.toHaveProperty(
      'ssh_connection_id',
    );
  });

  it('waits for the SSH key that new servers accept, and needs none to only list one', () => {
    renderCloudLab('worker', null);
    expect(screen.getByRole('region', { name: 'From settings' })).toHaveTextContent(
      'SSH keyNone yet',
    );
    expect(screen.getByRole('button', { name: 'Create server' })).toBeDisabled();
    fireEvent.click(screen.getByRole('radio', { name: 'One I have' }));
    fireEvent.click(screen.getByText('More options'));
    fireEvent.click(screen.getByRole('checkbox', { name: 'Only list it' }));
    expect(screen.getByRole('region', { name: 'From settings' })).not.toHaveTextContent('SSH key');
    expectReady(screen.getByRole('button', { name: 'Add to the list' }));
  });

  it('warns when new nodes check host keys the sign-in SSH key does not hold', () => {
    render(
      <Add
        catalog={cloudLab('worker')}
        connections={[{ ...connections[0], configuration: {} }, account]}
      />,
    );
    fireEvent.click(screen.getByRole('radio', { name: /CloudLab/ }));
    const keys = screen.getByRole('link', { name: 'SSH keys' });
    expect(keys.closest('p')).toHaveTextContent(
      'Lab key has no verified host keys, which this server checks. Add them to it under SSH keys.',
    );
    expect(keys).toHaveAttribute('href', '/admin/settings/servers/ssh-keys?from=add-server');
  });

  it('offers every account of the provider, and marks one that cannot be used', () => {
    render(
      <Add
        catalog={cloudLab('worker')}
        connections={[
          ...connections,
          { ...account, status: 'rejected' },
          { ...account, id: 'moved-account', name: 'Moved account', status: 'needs_token' },
          { ...account, id: 'other-account', name: 'Other account' },
        ]}
      />,
    );
    expect(optionNames(screen.getByRole('combobox', { name: 'Account' }))).toEqual(
      expect.arrayContaining([
        'Lab account (refused)',
        'Moved account (token needed)',
        'Other account',
      ]),
    );
  });

  it('points to Settings for a required value left blank, only where this server needs it', () => {
    renderCloudLab('');
    expect(screen.getByRole('alert')).toHaveTextContent('Set Template name first.');
    expect(screen.getByRole('link', { name: 'Open CloudLab settings' })).toHaveAttribute(
      'href',
      '/admin/settings/servers?from=add-server#compute-setting-cloudlab',
    );
    expect(screen.getByRole('button', { name: 'Create server' })).toBeDisabled();
    // An existing experiment needs no template.
    fireEvent.click(screen.getByRole('radio', { name: 'One I have' }));
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expectReady(screen.getByRole('button', { name: 'Connect server' }));
  });
});

it('takes a new Chameleon server’s image, networks and SSH user from Settings', async () => {
  const saved = (key: string, label: string, value: unknown) => ({
    key,
    label,
    type: 'text' as const,
    setting: true,
    default: value,
    modes: ['provision' as const],
  });
  const chameleon: ComputeCatalog = {
    ...catalog,
    providers: [
      ...catalog.providers,
      {
        ...providerFields,
        id: 'chameleon',
        label: 'Chameleon',
        modes: ['provision', 'attach'],
        capabilities: {},
        requires_ssh_connection: true,
        provision_storage_path: '/srv/cloud-agent',
        fields: [
          {
            key: 'duration',
            label: 'Initial duration (hours)',
            type: 'number',
            default: 24,
            modes: ['provision'],
          },
          saved('image', 'Image', 'CC-Ubuntu24.04'),
          saved('network', 'Network', 'sharednet1'),
          {
            ...saved('ssh_username', 'SSH user', 'cc'),
            required: true,
            deployment_only: true,
            modes: undefined,
          },
        ],
        connection_fields: [],
      },
    ],
  };
  const account = {
    ...connections[0],
    id: 'chi-account',
    provider_id: 'chameleon',
    configuration: {},
  };
  render(<Add catalog={chameleon} connections={[...connections, account]} />);
  fireEvent.click(screen.getByRole('radio', { name: /Chameleon/ }));
  const settings = screen.getByRole('region', { name: 'From settings' });
  for (const text of ['CC-Ubuntu24.04', 'sharednet1', 'cc'])
    expect(settings).toHaveTextContent(text);
  expect(settings).toHaveTextContent('Lab key');
  expect(screen.getByRole('link', { name: 'Chameleon settings' })).toHaveAttribute(
    'href',
    '/admin/settings/servers?from=add-server#compute-setting-chameleon',
  );
  expect(screen.queryByLabelText('Image')).not.toBeInTheDocument();
  // The node prepares its own storage: the path is shown, not asked, and not sent.
  expect(screen.queryByLabelText('Folder for sandboxes')).not.toBeInTheDocument();
  expect(screen.getByRole('region', { name: 'Server' })).toHaveTextContent(
    'Folder for sandboxes/srv/cloud-agent',
  );
  fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'Lease' } });
  fireEvent.click(screen.getByRole('button', { name: 'Create server' }));
  await waitFor(() =>
    expect(api.createComputeServer).toHaveBeenCalledWith(
      expect.objectContaining({ provider_id: 'chameleon', configuration: { duration: 24 } }),
    ),
  );
  expect(vi.mocked(api.createComputeServer).mock.calls[0][0]).not.toHaveProperty(
    'sandbox_storage_path',
  );
});
