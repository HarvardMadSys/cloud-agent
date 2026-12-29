// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import * as api from '@/lib/api/compute';

import type {
  ComputeAllocation,
  ComputeCatalog,
  ComputeConnection,
  ComputeOperation,
} from '@/lib/api/compute';

import { expectReady } from '@/test/heldRequest';
import {
  allocationFields,
  connectionFields,
  nodeAddress,
  operationFields,
  passingCheck,
  providerFields,
  renewalPolicy,
  serverHost,
} from '@/test/compute';
import { openAbout } from '../aboutTestFixtures';
import AddComputeServer from './AddComputeServer';
import ComputeConnectionForm from './ComputeConnectionForm';
import ComputeResourcePanel from './ComputeResourcePanel';

import { chooseOption } from '@/components/ui/__tests__/select';

vi.mock('@/lib/api/compute', () => ({
  getComputeProviders: vi.fn(),
  getComputeConnections: vi.fn(),
  getComputeServers: vi.fn(),
  removeComputeServer: vi.fn(),
  getComputeOperations: vi.fn(),
  checkComputeServer: vi.fn(),
  createComputeServer: vi.fn(),
  importComputeResource: vi.fn(),
  saveComputeDeploymentProfile: vi.fn(),
  getComputeAutomaticSetup: vi.fn(),
  createAutomaticComputeSetup: vi.fn(),
  saveComputeConnection: vi.fn(),
  validateComputeConnection: vi.fn(),
  setComputePolicy: vi.fn(),
  getRetirementImpact: vi.fn(),
  extendComputeAllocation: vi.fn(),
  retireComputeAllocation: vi.fn(),
  rotateComputeAllocation: vi.fn(),
  actOnComputeOperation: vi.fn(),
  resolveComputeOperation: vi.fn(),
  confirmComputeOperationAbsent: vi.fn(),
}));

vi.mock('@/lib/api/admin', () => ({ forgetAgentRunnerHost: vi.fn() }));

vi.mock('./CloudLabAutoscaling', () => ({
  default: () => <p>CloudLab auto-scaling controls</p>,
}));

const catalog: ComputeCatalog = {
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
      fields: [{ key: 'address', label: 'Host address', type: 'text', required: true }],
      connection_fields: [{ key: 'known_hosts', label: 'Verified host keys', type: 'textarea' }],
      secret_label: 'SSH private key',
    },
    {
      ...providerFields,
      id: 'cloudlab',
      label: 'CloudLab',
      modes: ['provision', 'attach'],
      capabilities: { extend: true, import: true },
      requires_ssh_connection: true,
      fields: [
        { key: 'project', label: 'Project', type: 'text', modes: ['provision'], required: true },
        { key: 'profile', label: 'Profile', type: 'text', modes: ['provision'], required: true },
        {
          key: 'experiment_id',
          label: 'Experiment ID',
          type: 'text',
          modes: ['attach'],
          required: true,
        },
        {
          key: 'host_key_source',
          label: 'SSH host-key checking',
          type: 'select',
          default: 'registration',
          advanced: true,
          deployment_only: true,
          modes: ['provision'],
          options: [
            { value: 'registration', label: 'Registered by the node at first boot' },
            { value: 'known_hosts', label: 'Verified keys saved on the SSH key' },
          ],
        },
      ],
      connection_fields: [],
      secret_label: 'Portal API token',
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
  },
  {
    ...connectionFields,
    id: 'cloudlab-account',
    name: 'FAST25',
    provider_id: 'cloudlab',
    configuration: {},
    status: 'verified',
    masked_summary: 'CloudLab credential configured',
    revision: 1,
    blocked_reasons: [],
  },
];
const cloudLabSshKey: ComputeConnection = {
  ...connections[0],
  configuration: {},
  status: 'unverified',
  blocked_reasons: [
    { code: 'connection_unverified', message: 'Validate this connection before deployment.' },
  ],
};

function operation(over: Partial<ComputeOperation> = {}): ComputeOperation {
  return {
    ...operationFields,
    id: 'op-a',
    request_id: 'req-a',
    kind: 'acquire',
    allocation_id: 'resource-a',
    state: 'running',
    step: 'waiting_nodes',
    message: 'Waiting for nodes',
    created_at: '2026-10-04T08:00:00Z',
    updated_at: '2026-10-04T08:01:00Z',
    allowed_actions: [],
    blocked_reasons: [],
    ...over,
  };
}
function allocation(over: Partial<ComputeAllocation> = {}): ComputeAllocation {
  return {
    ...allocationFields,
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
    nodes: [{ ...nodeAddress, id: 'node-a', name: 'node 1', hosts: ['host-a'] }],
    policy: renewalPolicy(),
    ...over,
  };
}

beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(api.getComputeProviders).mockResolvedValue(catalog);
  vi.mocked(api.getComputeConnections).mockResolvedValue({ connections });
  vi.mocked(api.getComputeServers).mockResolvedValue({
    allocations: [allocation()],
    hosts: [serverHost('old-host', 'draining', { retained_groups: 3 })],
    active_host: 'host-a',
    observed_at: '2026-10-04T08:00:00Z',
  });
  vi.mocked(api.getComputeOperations).mockResolvedValue({ operations: [] });
  vi.mocked(api.checkComputeServer).mockResolvedValue({ check: passingCheck() });
  vi.mocked(api.getComputeAutomaticSetup).mockResolvedValue({
    available: true,
    deployment_sha: 'c'.repeat(40),
    blocked_reasons: [],
  });
});
afterEach(cleanup);

function renderAdd(onOperation = vi.fn(), testCatalog = catalog, saved = connections) {
  render(<AddComputeServer catalog={testCatalog} connections={saved} onOperation={onOperation} />);
  return onOperation;
}
function fillSshForm() {
  fireEvent.change(screen.getByLabelText('Server name'), { target: { value: 'Test server' } });
  fireEvent.change(screen.getByLabelText('Host address'), { target: { value: 'host.example' } });
  fireEvent.change(screen.getByLabelText('Sandbox storage path'), {
    target: { value: '/mnt/user-data' },
  });
}

describe('server acquisition UI', () => {
  it('requests CloudLab with catalog defaults, optional values and the chosen account, and only enabled providers', async () => {
    vi.mocked(api.createComputeServer).mockResolvedValue({ operation: operation() });
    const cloudLabCatalog: ComputeCatalog = {
      ...catalog,
      providers: catalog.providers.map((provider) => {
        if (provider.id !== 'cloudlab') return provider;
        return {
          ...provider,
          fields: [
            ...provider.fields.map((field) =>
              field.key === 'project'
                ? { ...field, default: 'FAST25-AE' }
                : field.key === 'profile'
                  ? { ...field, default: 'small-lan' }
                  : field,
            ),
            { key: 'group', label: 'Project group', type: 'text', advanced: true },
            {
              key: 'bindings',
              label: 'Profile parameters',
              type: 'json',
              default: {},
              advanced: true,
            },
          ],
        };
      }),
    };
    renderAdd(vi.fn(), cloudLabCatalog);
    expect(screen.queryByRole('radio', { name: /AWS/ })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('radio', { name: /CloudLab/ }));
    expect(screen.getByLabelText('Project')).toHaveValue('FAST25-AE');
    expect(screen.getByLabelText('Profile')).toHaveValue('small-lan');
    fireEvent.change(screen.getByLabelText('Server name'), { target: { value: 'Cloud machine' } });
    fireEvent.change(screen.getByLabelText('Sandbox storage path'), {
      target: { value: '/mnt/cloudlab-data' },
    });
    expect(screen.getByText('Additional options')).toBeVisible();
    expect(screen.getByLabelText('Project group')).toBeVisible();
    expect(screen.getByLabelText('Profile parameters')).toBeVisible();
    expect(screen.getByLabelText('Project group').closest('details')).toBeNull();
    fireEvent.change(screen.getByLabelText('Project group'), { target: { value: 'research' } });
    fireEvent.click(screen.getByRole('button', { name: 'Create server' }));
    await waitFor(() =>
      expect(api.createComputeServer).toHaveBeenCalledWith(
        expect.objectContaining({
          provider_id: 'cloudlab',
          mode: 'provision',
          connection_id: 'cloudlab-account',
          configuration: {
            project: 'FAST25-AE',
            profile: 'small-lan',
            group: 'research',
            bindings: {},
            host_key_source: 'registration',
          },
          sandbox_storage_path: '/mnt/cloudlab-data',
        }),
      ),
    );
    // A machine CloudLab has yet to create cannot be checked before it is added.
    expect(api.checkComputeServer).not.toHaveBeenCalled();
  });

  it("starts a new CloudLab server's storage where small-lan mounts its data disk", async () => {
    vi.mocked(api.createComputeServer).mockResolvedValue({ operation: operation() });
    renderAdd();
    expect(screen.getByLabelText('Sandbox storage path')).toHaveValue('');
    fireEvent.click(screen.getByRole('radio', { name: /CloudLab/ }));
    expect(screen.getByLabelText('Sandbox storage path')).toHaveValue('/mydata');
    expect(openAbout('Sandbox storage path')).toHaveTextContent(
      'small-lan profile mounts its data disk at /mydata',
    );
    // An existing experiment's disk is wherever its own profile put it.
    fireEvent.click(screen.getByRole('radio', { name: 'Connect existing' }));
    expect(screen.getByLabelText('Sandbox storage path')).toHaveValue('');
    fireEvent.click(screen.getByRole('radio', { name: 'Create new' }));
    fireEvent.change(screen.getByLabelText('Server name'), { target: { value: 'Cloud machine' } });
    fireEvent.change(screen.getByLabelText('Project'), { target: { value: 'FAST25-AE' } });
    fireEvent.change(screen.getByLabelText('Profile'), { target: { value: 'small-lan' } });
    fireEvent.click(screen.getByRole('button', { name: 'Create server' }));
    await waitFor(() =>
      expect(api.createComputeServer).toHaveBeenCalledWith(
        expect.objectContaining({
          provider_id: 'cloudlab',
          mode: 'provision',
          sandbox_storage_path: '/mydata',
        }),
      ),
    );
  });

  it('keeps a storage path the administrator typed when the server type changes', () => {
    renderAdd();
    fireEvent.click(screen.getByRole('radio', { name: /CloudLab/ }));
    fireEvent.change(screen.getByLabelText('Sandbox storage path'), {
      target: { value: '/data/cloudlab' },
    });
    fireEvent.click(screen.getByRole('radio', { name: 'Connect existing' }));
    expect(screen.getByLabelText('Sandbox storage path')).toHaveValue('/data/cloudlab');
    fireEvent.click(screen.getByRole('radio', { name: /Existing SSH server/ }));
    expect(screen.getByLabelText('Sandbox storage path')).toHaveValue('/data/cloudlab');
  });

  it('warns when a new CloudLab node checks host keys its SSH key does not hold', () => {
    renderAdd(vi.fn(), catalog, [cloudLabSshKey, connections[1]]);
    fireEvent.click(screen.getByRole('radio', { name: /CloudLab/ }));
    const checking = screen.getByLabelText('SSH host-key checking');
    expect(checking).toHaveTextContent('Registered by the node at first boot');
    expect(screen.queryByText(/has no verified host keys/)).not.toBeInTheDocument();

    chooseOption(checking, 'Verified keys saved on the SSH key');
    expect(
      screen.getByText(
        'Lab key has no verified host keys, which this server checks. Add them to it under Settings → Compute.',
      ),
    ).toBeVisible();
  });

  it('checks an existing CloudLab experiment against the keys saved on its SSH key', () => {
    renderAdd(vi.fn(), catalog, [cloudLabSshKey, connections[1]]);
    fireEvent.click(screen.getByRole('radio', { name: /CloudLab/ }));
    fireEvent.click(screen.getByRole('radio', { name: 'Connect existing' }));

    expect(screen.queryByLabelText('SSH host-key checking')).not.toBeInTheDocument();
    expect(screen.getByText(/^Lab key has no verified host keys/)).toBeVisible();
  });

  it.each([
    '',
    'data/sandboxes',
    '/mnt/data//sandboxes',
    '/mnt/../data',
    '/mnt/data;touch',
    '/mnt',
    '/etc/sandboxes',
    `/mnt/${'a'.repeat(4092)}`,
  ])('rejects invalid sandbox storage path %j before sending anything', async (path) => {
    renderAdd();
    fillSshForm();
    const storage = screen.getByLabelText('Sandbox storage path');
    fireEvent.change(storage, { target: { value: path } });
    fireEvent.submit(storage.closest('form')!);
    expect(await screen.findByRole('alert')).toHaveTextContent('Sandbox storage path');
    expect(storage).toHaveAttribute('aria-invalid', 'true');
    expect(storage).toHaveFocus();
    expect(api.createComputeServer).not.toHaveBeenCalled();
    expect(api.getComputeOperations).not.toHaveBeenCalled();
  });

  it.each([' / '])(
    'rejects root storage path %j without falling back to defaults',
    async (path) => {
      renderAdd();
      fillSshForm();
      const storage = screen.getByLabelText('Sandbox storage path');
      fireEvent.change(storage, { target: { value: path } });
      fireEvent.click(screen.getByRole('button', { name: 'Add server' }));
      expect(await screen.findByRole('alert')).toHaveTextContent(
        'Sandbox storage path must point to a dedicated mounted data disk outside system and service directories.',
      );
      expect(storage).toHaveAttribute('aria-invalid', 'true');
      expect(storage).toHaveFocus();
      expect(api.createComputeServer).not.toHaveBeenCalled();
      expect(api.getComputeOperations).not.toHaveBeenCalled();
    },
  );

  it('asks for no key when several are saved: the machine signs in with the one Settings names', async () => {
    vi.mocked(api.createComputeServer).mockResolvedValue({ operation: operation() });
    renderAdd(vi.fn(), { ...catalog, ssh_connection_id: 'other-key' }, [
      ...connections,
      { ...connections[0], id: 'other-key', name: 'Other key' },
    ]);
    fillSshForm();
    expect(screen.queryByRole('combobox', { name: 'Use SSH key' })).not.toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'SSH key' })).toHaveTextContent(
      /^SSH keyChange the SSH keyOther key/,
    );
    fireEvent.click(screen.getByRole('button', { name: 'Add server' }));
    await waitFor(() => expect(api.createComputeServer).toHaveBeenCalled());
    expect(vi.mocked(api.createComputeServer).mock.calls[0][0]).not.toHaveProperty('connection_id');
    expect(api.saveComputeConnection).not.toHaveBeenCalled();
  });

  it('rejects an overlong experiment name before saving credentials or submitting', async () => {
    const limited: ComputeCatalog = {
      ...catalog,
      providers: catalog.providers.map((provider) => ({
        ...provider,
        fields: [
          ...provider.fields,
          {
            key: 'name',
            label: 'CloudLab experiment name',
            type: 'text' as const,
            max_length: 16,
            advanced: true,
          },
        ],
      })),
    };
    renderAdd(vi.fn(), limited);
    fillSshForm();
    const input = screen.getByLabelText('CloudLab experiment name');
    expect(input).toHaveAttribute('maxlength', '16');
    fireEvent.change(input, { target: { value: 'cloud-agent-staging' } });
    fireEvent.click(screen.getByRole('button', { name: 'Add server' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'CloudLab experiment name must be 16 characters or fewer.',
    );
    expect(input).toHaveFocus();
    expect(input).toBeVisible();
    expect(input.closest('details')).toBeNull();
    expect(api.createComputeServer).not.toHaveBeenCalled();
    expect(api.saveComputeConnection).not.toHaveBeenCalled();
  });

  it('focuses visible invalid JSON before saving credentials or creating a server', async () => {
    const withJson: ComputeCatalog = {
      ...catalog,
      providers: catalog.providers.map((provider) => ({
        ...provider,
        fields: [
          ...provider.fields,
          {
            key: 'bindings',
            label: 'Profile parameters',
            type: 'json',
            advanced: true,
            default: {},
          },
        ],
      })),
    };
    vi.mocked(api.createComputeServer).mockResolvedValue({ operation: operation() });
    renderAdd(vi.fn(), withJson);
    fillSshForm();
    expect(screen.getByLabelText('Profile parameters')).toBeVisible();
    fireEvent.change(screen.getByLabelText('Profile parameters'), { target: { value: '{broken' } });
    fireEvent.click(screen.getByRole('button', { name: 'Add server' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Profile parameters must contain valid JSON.',
    );
    expect(screen.getByLabelText('Profile parameters')).toBeVisible();
    expect(screen.getByLabelText('Profile parameters')).toHaveFocus();
    expect(api.createComputeServer).not.toHaveBeenCalled();
    expect(api.saveComputeConnection).not.toHaveBeenCalled();
    fireEvent.change(screen.getByLabelText('Profile parameters'), {
      target: { value: '{"nodes":1}' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Add server' }));
    await waitFor(() =>
      expect(api.createComputeServer).toHaveBeenCalledWith(
        expect.objectContaining({
          configuration: { address: 'host.example', bindings: { nodes: 1 } },
        }),
      ),
    );
  });

  it('imports observation only without a deployment or SSH credential, and resets that choice for creation', async () => {
    const observedCatalog: ComputeCatalog = {
      ...catalog,
      deployment_profiles: [],
      providers: catalog.providers.map((provider) => ({
        ...provider,
        fields: [
          ...provider.fields,
          {
            key: 'ssh_username',
            label: 'CloudLab SSH user',
            type: 'text',
            required: true,
            deployment_only: true,
            section: 'access',
          },
        ],
      })),
    };
    vi.mocked(api.importComputeResource).mockResolvedValue({
      operation: operation({ kind: 'import' }),
    });
    renderAdd(vi.fn(), observedCatalog);
    fireEvent.click(screen.getByRole('radio', { name: /CloudLab/ }));
    expect(screen.getByRole('alert')).toHaveTextContent(
      'No server setup is configured. Configure it before this server can run sandboxes.',
    );
    expect(screen.getByRole('button', { name: 'Create server' })).toBeDisabled();
    fireEvent.click(screen.getByRole('radio', { name: 'Connect existing' }));
    fireEvent.change(screen.getByLabelText('Server name'), {
      target: { value: 'Observed experiment' },
    });
    fireEvent.change(screen.getByLabelText('Experiment ID'), { target: { value: 'experiment-a' } });
    fireEvent.change(screen.getByLabelText('CloudLab SSH user'), { target: { value: 'unused' } });
    fireEvent.change(screen.getByLabelText('Sandbox storage path'), {
      target: { value: '/mnt/unused-data' },
    });
    fireEvent.click(
      screen.getByRole('checkbox', { name: 'Only track this resource (skip server setup)' }),
    );
    expect(screen.queryByText(/No server setup is configured/)).not.toBeInTheDocument();
    expect(screen.queryByLabelText('CloudLab SSH user')).not.toBeInTheDocument();
    // Only tracked: no sign-in SSH key is needed, or shown.
    expect(screen.queryByRole('region', { name: 'SSH key' })).not.toBeInTheDocument();
    expectReady(screen.getByRole('button', { name: 'Import resource' }));
    expect(screen.queryByLabelText('Sandbox storage path')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Import resource' }));
    await waitFor(() =>
      expect(api.importComputeResource).toHaveBeenCalledWith(
        expect.objectContaining({
          configuration: { experiment_id: 'experiment-a' },
          connection_id: 'cloudlab-account',
        }),
      ),
    );
    expect(vi.mocked(api.importComputeResource).mock.calls[0][0]).not.toHaveProperty(
      'ssh_connection_id',
    );
    expect(vi.mocked(api.importComputeResource).mock.calls[0][0]).not.toHaveProperty(
      'sandbox_storage_path',
    );
    expect(api.createComputeServer).not.toHaveBeenCalled();
    expect(api.saveComputeConnection).not.toHaveBeenCalled();
    await waitFor(() => expect(screen.getByRole('radio', { name: 'Create new' })).toBeEnabled());
    fireEvent.click(screen.getByRole('radio', { name: 'Create new' }));
    expect(screen.getByRole('button', { name: 'Create server' })).toBeDisabled();
    expect(screen.getByRole('alert')).toHaveTextContent('No server setup is configured.');
    expect(screen.queryByRole('button', { name: 'Import resource' })).not.toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'SSH key' })).toHaveTextContent('Lab key');
    expect(screen.getByLabelText('Sandbox storage path')).toHaveValue('/mnt/unused-data');
  });

  it('recovers an acquisition whose response was lost instead of issuing another create', async () => {
    const next = operation();
    vi.mocked(api.createComputeServer).mockRejectedValue(new Error('Connection interrupted'));
    vi.mocked(api.getComputeOperations).mockImplementation(async (requestId) => ({
      operations: [{ ...next, request_id: requestId! }],
    }));
    const receive = renderAdd();
    fillSshForm();
    fireEvent.click(screen.getByRole('button', { name: 'Add server' }));
    await waitFor(() =>
      expect(receive).toHaveBeenCalledWith(expect.objectContaining({ id: next.id }), true),
    );
    expect(api.createComputeServer).toHaveBeenCalledTimes(1);
    expect(api.getComputeOperations).toHaveBeenCalledWith(
      vi.mocked(api.createComputeServer).mock.calls[0][0].request_id,
    );
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('preserves the request ID after an unknown result, but changes it when inputs change', async () => {
    vi.mocked(api.createComputeServer).mockRejectedValue(new Error('Connection interrupted'));
    renderAdd();
    fillSshForm();
    const submit = screen.getByRole('button', { name: 'Add server' });
    fireEvent.click(submit);
    await screen.findByRole('alert');
    const first = vi.mocked(api.createComputeServer).mock.calls[0][0];
    fireEvent.click(submit);
    await waitFor(() => expect(api.createComputeServer).toHaveBeenCalledTimes(2));
    expect(vi.mocked(api.createComputeServer).mock.calls[1][0].request_id).toBe(first.request_id);
    await waitFor(() => expectReady(submit));
    fireEvent.change(screen.getByLabelText('Server name'), {
      target: { value: 'Different machine' },
    });
    fireEvent.click(submit);
    await waitFor(() => expect(api.createComputeServer).toHaveBeenCalledTimes(3));
    expect(vi.mocked(api.createComputeServer).mock.calls[2][0].request_id).not.toBe(
      first.request_id,
    );
  });

  it('with no account saved, points to Settings and sends nothing', async () => {
    renderAdd(vi.fn(), catalog, [connections[0]]);
    fireEvent.click(screen.getByRole('radio', { name: /CloudLab/ }));
    expect(
      screen.getByText(
        'No CloudLab account is saved yet. Add it under Settings → Compute, then choose it here.',
      ),
    ).toBeVisible();
    expect(screen.getByRole('link', { name: 'Add an account in Settings' })).toHaveAttribute(
      'href',
      '/admin/settings?tab=compute&add=cloudlab#compute-setting-accounts',
    );
    // The SSH key comes from Settings: none is chosen or added here.
    expect(screen.queryByRole('link', { name: /SSH key in Settings/ })).not.toBeInTheDocument();
    // No secret is typed here.
    expect(screen.queryByLabelText('Portal API token')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('SSH private key')).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Server name'), { target: { value: 'Research' } });
    fireEvent.change(screen.getByLabelText('Project'), { target: { value: 'FAST25' } });
    fireEvent.change(screen.getByLabelText('Profile'), { target: { value: 'small' } });
    fireEvent.change(screen.getByLabelText('Sandbox storage path'), {
      target: { value: '/mnt/cloudlab-data' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Create server' }));
    expect(
      await screen.findByText(
        'Add a CloudLab account under Settings → Compute before adding this server.',
      ),
    ).toBeVisible();
    expect(api.createComputeServer).not.toHaveBeenCalled();
    expect(api.saveComputeConnection).not.toHaveBeenCalled();
  });
});

describe('connection credentials', () => {
  it('writes a credential only in the connection request and clears it after saving', async () => {
    const saved = vi.fn();
    vi.mocked(api.saveComputeConnection).mockResolvedValue({ connection: connections[0] });
    const local = vi.spyOn(Storage.prototype, 'setItem');
    render(<ComputeConnectionForm catalog={catalog} connection={connections[0]} onSaved={saved} />);
    fireEvent.change(screen.getByLabelText('Key name'), { target: { value: 'Lab key' } });
    expect(screen.getByLabelText('Verified host keys')).toHaveValue('verified-public-key');
    fireEvent.change(screen.getByLabelText('SSH private key'), {
      target: { value: 'sensitive-private-key' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }));
    await waitFor(() => expect(saved).toHaveBeenCalledWith(connections[0]));
    expect(api.saveComputeConnection).toHaveBeenCalledWith(
      expect.objectContaining({ secret: 'sensitive-private-key' }),
      'ssh-account',
    );
    expect(screen.getByLabelText('SSH private key')).toHaveValue('');
    expect(local).not.toHaveBeenCalled();
    local.mockRestore();
  });

  it('does not populate a previous secret when rotating, and sends the observed revision', async () => {
    vi.mocked(api.saveComputeConnection).mockResolvedValue({ connection: connections[0] });
    const { rerender } = render(
      <ComputeConnectionForm catalog={catalog} connection={connections[0]} onSaved={vi.fn()} />,
    );
    expect(screen.getByLabelText('SSH private key')).toHaveValue('');
    rerender(
      <ComputeConnectionForm
        catalog={catalog}
        connection={{ ...connections[0], revision: 2, name: 'Changed elsewhere' }}
        onSaved={vi.fn()}
      />,
    );
    expect(screen.getByLabelText('Key name')).toHaveValue('Lab key');
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }));
    await waitFor(() =>
      expect(api.saveComputeConnection).toHaveBeenCalledWith(
        expect.objectContaining({ expected_revision: 1 }),
        'ssh-account',
      ),
    );
    expect(vi.mocked(api.saveComputeConnection).mock.calls[0][0]).not.toHaveProperty('secret');
  });
});

describe('resource management', () => {
  it('keeps renewal policy save separate from confirmed extension and preserves conflict edits', async () => {
    vi.mocked(api.setComputePolicy).mockRejectedValue(
      new Error('The policy was updated by another administrator.'),
    );
    render(
      <ComputeResourcePanel
        section="lease"
        allocation={allocation()}
        onSaved={vi.fn()}
        onOperation={vi.fn()}
      />,
    );
    fireEvent.change(screen.getByLabelText('Renewal reason'), {
      target: { value: 'Preserve evaluation' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Save renewal policy' }));
    await screen.findByRole('alert');
    expect(screen.getByLabelText('Renewal reason')).toHaveValue('Preserve evaluation');
    expect(api.extendComputeAllocation).not.toHaveBeenCalled();
    expect(api.setComputePolicy).toHaveBeenCalledWith(
      'resource-a',
      expect.objectContaining({ reason: 'Preserve evaluation' }),
      2,
      undefined,
    );
  });

  it('previews whole-resource dependencies and honors blocked retirement actions', async () => {
    vi.mocked(api.getRetirementImpact).mockResolvedValue({
      allocation_id: 'resource-a',
      revision: 2,
      nodes: allocation().nodes,
      hosts: ['host-a'],
      active_attempts: 1,
      retained_groups: 2,
      global_active_host: 'host-a',
      allowed_actions: [],
      blocked_reasons: [
        { code: 'retained_groups', message: 'Retained sandboxes prevent release.' },
      ],
    });
    render(
      <ComputeResourcePanel
        section="retire"
        allocation={allocation()}
        onSaved={vi.fn()}
        onOperation={vi.fn()}
      />,
    );
    fireEvent.click(screen.getByRole('button', { name: 'Preview the release' }));
    expect(await screen.findByText('1 node · 1 running turn · 2 sandboxes')).toBeInTheDocument();
    const release = screen.getByRole('button', { name: 'Release server' });
    expect(release).toBeDisabled();
    expect(release).toHaveClass('ui-button-danger'); // Releasing ends the machines: red.
    expect(api.retireComputeAllocation).not.toHaveBeenCalled();
  });

  it('requires explicit complete-scope adoption before asking to manage an observed resource', async () => {
    const observed = allocation({ management_mode: 'observe' });
    vi.mocked(api.setComputePolicy).mockResolvedValue({
      allocation: { ...observed, management_mode: 'manage', revision: 3 },
    });
    render(
      <ComputeResourcePanel
        section="lease"
        allocation={observed}
        onSaved={vi.fn()}
        onOperation={vi.fn()}
      />,
    );
    fireEvent.click(screen.getByRole('checkbox', { name: /I authorize lifecycle management/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Save renewal policy' }));
    await waitFor(() =>
      expect(api.setComputePolicy).toHaveBeenCalledWith('resource-a', observed.policy, 2, 'manage'),
    );
    expect(api.retireComputeAllocation).not.toHaveBeenCalled();
  });

  it('saves replacement timing and ordered node types without moving a node', async () => {
    const resource = allocation();
    vi.mocked(api.setComputePolicy).mockImplementation(async (_id, policy) => ({
      allocation: { ...resource, policy, revision: 3 },
    }));
    render(
      <ComputeResourcePanel
        section="lease"
        allocation={resource}
        onSaved={vi.fn()}
        onOperation={vi.fn()}
      />,
    );
    fireEvent.click(screen.getByLabelText('Request renewal automatically'));
    fireEvent.click(screen.getByRole('checkbox', { name: /Replace the server when renewal/ }));
    fireEvent.change(screen.getByLabelText('Node types to use, newest first'), {
      target: { value: 'r6615, c6620  d6515' },
    });
    fireEvent.change(screen.getByLabelText('Renewal reason'), {
      target: { value: 'Keep evaluation sessions' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Save renewal policy' }));
    await waitFor(() =>
      expect(api.setComputePolicy).toHaveBeenCalledWith(
        resource.id,
        expect.objectContaining({
          enabled: true,
          rotation_enabled: true,
          renew_before_seconds: 10800,
          max_node_age_seconds: 604800,
          node_types: ['r6615', 'c6620', 'd6515'],
        }),
        2,
        undefined,
      ),
    );
    expect(api.rotateComputeAllocation).not.toHaveBeenCalled();
  });

  it('disables replacement together with automatic renewal', async () => {
    const resource = allocation();
    resource.policy = {
      ...resource.policy,
      enabled: true,
      rotation_enabled: true,
      node_types: ['r6615'],
      reason: 'Keep evaluation sessions',
    };
    vi.mocked(api.setComputePolicy).mockImplementation(async (_id, policy) => ({
      allocation: { ...resource, policy, revision: 3 },
    }));
    render(
      <ComputeResourcePanel
        section="lease"
        allocation={resource}
        onSaved={vi.fn()}
        onOperation={vi.fn()}
      />,
    );
    fireEvent.click(screen.getByLabelText('Request renewal automatically'));
    expect(
      screen.getByRole('checkbox', { name: /Replace the server when renewal/ }),
    ).not.toBeChecked();
    expect(
      screen.getByRole('checkbox', { name: /Replace the server when renewal/ }),
    ).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: 'Save renewal policy' }));
    await waitFor(() =>
      expect(api.setComputePolicy).toHaveBeenCalledWith(
        resource.id,
        expect.objectContaining({ enabled: false, rotation_enabled: false }),
        2,
        undefined,
      ),
    );
  });

  it('recovers a submitted replacement after the response is lost', async () => {
    vi.mocked(api.rotateComputeAllocation).mockRejectedValue(new Error('Connection lost'));
    const moved = operation({ kind: 'rotate', state: 'waiting' });
    vi.mocked(api.getComputeOperations).mockImplementation(async (requestId) => ({
      operations: [{ ...moved, request_id: requestId! }],
    }));
    const onOperation = vi.fn();
    render(
      <ComputeResourcePanel
        section="lease"
        allocation={allocation({ allowed_actions: ['rotate'] })}
        onSaved={vi.fn()}
        onOperation={onOperation}
      />,
    );
    fireEvent.click(screen.getByText('Replace server'));
    fireEvent.click(screen.getByRole('button', { name: 'Start replacement' }));
    await waitFor(() => expect(onOperation).toHaveBeenCalled());
    const request = vi.mocked(api.rotateComputeAllocation).mock.calls[0][1];
    expect(request.expected_revision).toBe(2);
    expect(api.getComputeOperations).toHaveBeenCalledWith(request.request_id);
    expect(onOperation).toHaveBeenCalledWith({ ...moved, request_id: request.request_id });
    expect(api.rotateComputeAllocation).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('shows the replacement status and suppresses unsupported actions', () => {
    render(
      <ComputeResourcePanel
        section="lease"
        allocation={allocation({
          allowed_actions: [],
          rotation: {
            enabled: true,
            decide_at: '2026-10-10T10:00:00Z',
            replace_after: '2026-10-15T10:00:00Z',
            last: {
              id: 'move-a',
              state: 'blocked',
              step: 'selecting_candidate',
              message: 'No replacement node could be prepared.',
              updated_at: '2026-10-10T11:00:00Z',
              completed_at: null,
            },
          },
        })}
        onSaved={vi.fn()}
        onOperation={vi.fn()}
      />,
    );
    expect(screen.getByText(/Last move needs attention/)).toHaveTextContent(
      'No replacement node could be prepared.',
    );
    expect(screen.queryByRole('button', { name: 'Start replacement' })).not.toBeInTheDocument();
  });
});
