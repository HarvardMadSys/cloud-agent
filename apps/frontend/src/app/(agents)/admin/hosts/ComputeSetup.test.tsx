// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { useState } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import * as api from '@/lib/api/compute';
import type {
  AutomaticComputeSetupRequest,
  ComputeCatalog,
  ComputeConnection,
} from '@/lib/api/compute';
import { expectReady, expectWaiting, press } from '@/test/heldRequest';
import { connectionFields, providerFields } from '@/test/compute';

import ComputeSetup from './ComputeSetup';

vi.mock('@/lib/api/compute', () => ({
  getComputeAutomaticSetup: vi.fn(),
  createAutomaticComputeSetup: vi.fn(),
  saveComputeDeploymentProfile: vi.fn(),
  saveComputeConnection: vi.fn(),
  validateComputeConnection: vi.fn(),
  setComputeSshKey: vi.fn(),
}));

const sshConnection = (id: string, name: string): ComputeConnection => ({
  ...connectionFields,
  id,
  name,
  provider_id: 'existing_ssh',
  configuration: { known_hosts: 'verified public key' },
  status: 'verified',
  masked_summary: 'SSH credential configured',
  revision: 1,
  blocked_reasons: [],
});
const connections: ComputeConnection[] = [
  {
    ...sshConnection('control-key', 'Control-plane administration'),
    public_key_fingerprint: 'SHA256:controlKey',
  },
  { ...sshConnection('portal', 'CloudLab portal'), provider_id: 'cloudlab' },
];
// Settings names the one SSH key every machine, this node included, signs in with.
const named: ComputeCatalog = {
  revision: 0,
  secret_store_configured: false,
  deployment_profiles: [],
  providers: [],
  ssh_connection_id: 'control-key',
};
const savedParameters: Omit<AutomaticComputeSetupRequest, 'request_id'> = {
  control: {
    connection_id: 'control-key',
    address: 'control.example.org',
    username: 'operator',
    port: 22,
  },
  chat_network_pool: '172.29.0.0/16',
  dns_server: '1.1.1.1',
  protected_cidrs: ['203.0.113.0/24', '198.51.100.0/24', '192.0.2.0/24'],
  slots: 2,
};
const machineDefaults = {
  control: { address: 'service-node.example.org' },
};

function fillAutomaticSetup() {
  fireEvent.change(screen.getByLabelText('SSH address'), {
    target: { value: 'control.example.org' },
  });
  fireEvent.change(screen.getByLabelText('SSH username'), {
    target: { value: 'operator' },
  });
  fireEvent.change(screen.getByLabelText('Sandbox network pool'), {
    target: { value: '172.29.0.0/16' },
  });
  fireEvent.change(screen.getByLabelText('Sandbox DNS server'), {
    target: { value: '1.1.1.1' },
  });
  fireEvent.change(screen.getByLabelText('Protected infrastructure networks'), {
    target: { value: '203.0.113.0/24, 198.51.100.0/24\n192.0.2.0/24' },
  });
}

beforeEach(() => {
  sessionStorage.clear();
  vi.clearAllMocks();
  vi.mocked(api.getComputeAutomaticSetup).mockResolvedValue({
    revision: 0,
    available: true,
    deployment_sha: 'c'.repeat(40),
    blocked_reasons: [],
  });
  vi.mocked(api.createAutomaticComputeSetup).mockResolvedValue({
    profiles: [
      { id: 'automatic-primary', label: 'Primary' },
      { id: 'automatic-spare', label: 'Replacement spare' },
    ],
  });
});

afterEach(cleanup);

describe('Server setup', () => {
  it('prefills deployment machine addresses and creates setup from edits without release uploads or manual secrets over SSH connections only', async () => {
    vi.mocked(api.getComputeAutomaticSetup).mockResolvedValue({
      revision: 0,
      available: true,
      deployment_sha: 'c'.repeat(40),
      blocked_reasons: [],
      machine_defaults: machineDefaults,
    });
    const saved = vi.fn();
    render(<ComputeSetup catalog={named} connections={connections} onSaved={saved} />);
    const configure = screen.getByRole('button', { name: 'Configure automatically' });
    await waitFor(() => expectReady(configure));
    expect(screen.getByLabelText('SSH address')).toHaveValue('service-node.example.org');
    expect(screen.queryByLabelText('Release bundle')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Host environment')).not.toBeInTheDocument();
    // No key is chosen here: setup signs in with the one key Settings names.
    expect(screen.getByText('Control-plane administration')).toBeVisible();
    expect(screen.getByText('Control-plane administration').parentElement).toHaveTextContent(
      /^Control-plane administrationSHA256:controlKey$/,
    );
    expect(screen.queryByRole('combobox', { name: 'SSH key' })).not.toBeInTheDocument();
    expect(screen.getByLabelText('Server setup capacity')).toHaveValue(2);
    expect(api.createAutomaticComputeSetup).not.toHaveBeenCalled();

    fillAutomaticSetup();
    fireEvent.click(configure);
    await waitFor(() => expect(saved).toHaveBeenCalledOnce());
    expect(api.createAutomaticComputeSetup).toHaveBeenCalledWith({
      request_id: expect.any(String),
      control: {
        connection_id: 'control-key',
        address: 'control.example.org',
        port: 22,
        username: 'operator',
      },
      chat_network_pool: '172.29.0.0/16',
      dns_server: '1.1.1.1',
      protected_cidrs: ['203.0.113.0/24', '198.51.100.0/24', '192.0.2.0/24'],
      slots: 2,
    });
    expect(api.saveComputeDeploymentProfile).not.toHaveBeenCalled();
  });

  it('offers automatic and manual setup as two named alternatives', async () => {
    render(<ComputeSetup catalog={named} connections={connections} onSaved={vi.fn()} />);
    const automatic = screen.getByRole('button', { name: 'Automatic setup' });
    const manual = screen.getByRole('button', { name: 'Manual setup' });
    expect(screen.getByLabelText('Server setup method')).toContainElement(manual);
    expect(screen.queryByText(/Advanced/)).not.toBeInTheDocument();
    expect(automatic).toHaveAttribute('aria-pressed', 'true');
    expect(manual).toHaveAttribute('aria-pressed', 'false');
    expect(screen.queryByLabelText('Release bundle')).not.toBeInTheDocument();
    fireEvent.click(manual);
    expect(manual).toHaveAttribute('aria-pressed', 'true');
    expect(automatic).toHaveAttribute('aria-pressed', 'false');
    expect(screen.getByLabelText('Release bundle')).toBeVisible();
    expect(screen.getByLabelText('SSH address')).not.toBeVisible();
    await waitFor(() => expect(api.getComputeAutomaticSetup).toHaveBeenCalled());
  });

  it('shows the deployment blocker and keeps manual setup available', async () => {
    vi.mocked(api.getComputeAutomaticSetup).mockResolvedValue({
      revision: 0,
      available: false,
      deployment_sha: null,
      blocked_reasons: [
        {
          code: 'release_missing',
          message: 'Redeploy the control plane with a Host release bundle.',
        },
      ],
    });
    render(<ComputeSetup catalog={named} connections={connections} onSaved={vi.fn()} />);
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Redeploy the control plane with a Host release bundle.',
    );
    expect(screen.getByRole('button', { name: 'Configure automatically' })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: 'Manual setup' }));
    expect(screen.getByLabelText('Release bundle')).toBeInTheDocument();
    expect(screen.getByLabelText('Host environment')).toBeInTheDocument();
    expect(api.createAutomaticComputeSetup).not.toHaveBeenCalled();
  });

  // A control in a closed section cannot be focused: the browser would show
  // nothing and Save would silently do nothing.
  it('opens the collapsed tunnel credentials a manual setup still needs', async () => {
    render(<ComputeSetup catalog={named} connections={connections} onSaved={vi.fn()} />);
    fireEvent.click(screen.getByRole('button', { name: 'Manual setup' }));
    for (const [label, value] of [
      ['Profile ID', 'primary-kata'],
      ['Display name', 'Primary Kata host'],
      ['Reviewed release revision', 'a'.repeat(40)],
      ['Host environment', 'SANDBOX=kata'],
    ]) {
      fireEvent.change(screen.getByLabelText(label), { target: { value } });
    }
    fireEvent.change(screen.getByLabelText('Release bundle'), {
      target: { files: [new File(['bundle'], 'release.tar.gz')] },
    });
    const credentials = screen.getByText('Tunnel credentials').closest('details');
    expect(credentials).not.toHaveAttribute('open');
    fireEvent.click(screen.getByRole('button', { name: 'Save server setup' }));
    expect(credentials).toHaveAttribute('open');
    expect(api.saveComputeDeploymentProfile).not.toHaveBeenCalled();
    await waitFor(() => expect(api.getComputeAutomaticSetup).toHaveBeenCalled());
  });

  it('opens the collapsed SSH port an automatic setup refuses', async () => {
    vi.mocked(api.getComputeAutomaticSetup).mockResolvedValue({
      revision: 0,
      available: true,
      deployment_sha: 'c'.repeat(40),
      blocked_reasons: [],
      machine_defaults: machineDefaults,
    });
    render(<ComputeSetup catalog={named} connections={connections} onSaved={vi.fn()} />);
    await waitFor(() =>
      expectReady(screen.getByRole('button', { name: 'Configure automatically' })),
    );
    fillAutomaticSetup();
    fireEvent.change(screen.getByLabelText('SSH port'), { target: { value: '' } });
    const port = screen.getByText('Different SSH address or port').closest('details');
    expect(port).not.toHaveAttribute('open');
    fireEvent.click(screen.getByRole('button', { name: 'Configure automatically' }));
    expect(port).toHaveAttribute('open');
    expect(api.createAutomaticComputeSetup).not.toHaveBeenCalled();
  });

  // The node that serves this site is the one servers connect to, so its
  // address comes from the deployment and is asked for only when it gave none.
  it("names this node's address and keeps it as an override, open only when none is known", async () => {
    vi.mocked(api.getComputeAutomaticSetup).mockResolvedValue({
      revision: 0,
      available: true,
      deployment_sha: 'c'.repeat(40),
      blocked_reasons: [],
      machine_defaults: machineDefaults,
    });
    const known = render(
      <ComputeSetup catalog={named} connections={connections} onSaved={vi.fn()} />,
    );
    // Not yet read: nothing claims the deployment has no address.
    expect(screen.queryByText(/does not name an SSH address/)).toBeNull();
    expect(await screen.findByText('service-node.example.org')).toBeVisible();
    const override = screen.getByText('Different SSH address or port').closest('details');
    expect(override).not.toHaveAttribute('open');
    expect(screen.getByLabelText('SSH address')).not.toBeVisible();
    expect(screen.getByLabelText('SSH username')).toBeVisible();
    fireEvent.change(screen.getByLabelText('SSH port'), { target: { value: '2222' } });
    expect(screen.getByText('service-node.example.org port 2222')).toBeVisible();
    known.unmount();

    vi.mocked(api.getComputeAutomaticSetup).mockResolvedValue({
      revision: 0,
      available: true,
      deployment_sha: 'c'.repeat(40),
      blocked_reasons: [],
      machine_defaults: { control: { address: '  ' } },
    });
    render(<ComputeSetup catalog={named} connections={connections} onSaved={vi.fn()} />);
    expect(await screen.findByText(/does not name an SSH address for this node/)).toBeVisible();
    await waitFor(() =>
      expect(screen.getByText('Different SSH address or port').closest('details')).toHaveAttribute(
        'open',
      ),
    );
    fireEvent.change(screen.getByLabelText('SSH address'), { target: { value: 'node.example' } });
    expect(screen.getByText('Different SSH address or port').closest('details')).toHaveAttribute(
      'open',
    );
  });

  it('preserves the intent after a failed response and changes it for changed inputs', async () => {
    vi.mocked(api.createAutomaticComputeSetup).mockRejectedValue(
      new Error('Connection timed out.'),
    );
    render(<ComputeSetup catalog={named} connections={connections} onSaved={vi.fn()} />);
    const configure = screen.getByRole('button', { name: 'Configure automatically' });
    await waitFor(() => expectReady(configure));
    fillAutomaticSetup();
    fireEvent.click(configure);
    expect(await screen.findByRole('alert')).toHaveTextContent('Connection timed out.');
    const firstId = vi.mocked(api.createAutomaticComputeSetup).mock.calls[0][0].request_id;
    fireEvent.click(screen.getByRole('button', { name: 'Manual setup' }));
    fireEvent.click(screen.getByRole('button', { name: 'Automatic setup' }));
    expect(screen.getByLabelText('SSH address')).toHaveValue('control.example.org');
    fireEvent.click(configure);
    await waitFor(() => expect(api.createAutomaticComputeSetup).toHaveBeenCalledTimes(2));
    await waitFor(() => expectReady(configure));
    expect(vi.mocked(api.createAutomaticComputeSetup).mock.calls[1][0].request_id).toBe(firstId);
    fireEvent.change(screen.getByLabelText('Sandbox DNS server'), {
      target: { value: '8.8.8.8' },
    });
    fireEvent.click(configure);
    await waitFor(() => expect(api.createAutomaticComputeSetup).toHaveBeenCalledTimes(3));
    expect(vi.mocked(api.createAutomaticComputeSetup).mock.calls[2][0].request_id).not.toBe(
      firstId,
    );
  });

  it('blocks setup while configuring and displays safe errors without changing the method', async () => {
    let rejectRequest!: (reason: Error) => void;
    vi.mocked(api.createAutomaticComputeSetup).mockImplementation(
      () =>
        new Promise((_resolve, reject) => {
          rejectRequest = reject;
        }),
    );
    const saved = vi.fn();
    render(<ComputeSetup catalog={named} connections={connections} onSaved={saved} />);
    await waitFor(() =>
      expectReady(screen.getByRole('button', { name: 'Configure automatically' })),
    );
    fillAutomaticSetup();
    press(screen.getByRole('button', { name: 'Configure automatically' }));
    expect(screen.getByRole('button', { name: 'Manual setup' })).toBeDisabled();
    await waitFor(() => expect(api.createAutomaticComputeSetup).toHaveBeenCalled());
    expectWaiting(
      screen.getByRole('button', { name: 'Configuring server setup…' }),
      api.createAutomaticComputeSetup,
    );
    rejectRequest(new Error('The selected SSH account needs passwordless sudo.'));
    expect(await screen.findByRole('alert')).toHaveTextContent('needs passwordless sudo');
    expect(saved).not.toHaveBeenCalled();
  });

  it('restores server-side defaults and resumes the pending request only after submission', async () => {
    vi.mocked(api.getComputeAutomaticSetup).mockResolvedValue({
      revision: 0,
      available: true,
      deployment_sha: 'c'.repeat(40),
      blocked_reasons: [],
      machine_defaults: machineDefaults,
      defaults: savedParameters,
      pending_request_id: 'setup-pending',
    });
    render(<ComputeSetup catalog={named} connections={connections} onSaved={vi.fn()} />);
    const retry = await screen.findByRole('button', { name: 'Retry automatic setup' });
    expect(screen.getByLabelText('SSH address')).toHaveValue('control.example.org');
    expect(screen.getByText('Control-plane administration')).toBeVisible();
    expect(screen.getByLabelText('Sandbox network pool')).toHaveValue('172.29.0.0/16');
    expect(api.createAutomaticComputeSetup).not.toHaveBeenCalled();
    fireEvent.click(retry);
    await waitFor(() =>
      expect(api.createAutomaticComputeSetup).toHaveBeenCalledWith({
        ...savedParameters,
        request_id: 'setup-pending',
      }),
    );
  });

  it('resumes a pending request with the key it started with, even after the one key changed', async () => {
    vi.mocked(api.getComputeAutomaticSetup).mockResolvedValue({
      revision: 0,
      available: true,
      deployment_sha: 'c'.repeat(40),
      blocked_reasons: [],
      defaults: savedParameters,
      pending_request_id: 'setup-pending',
    });
    const keys = [...connections, sshConnection('other-key', 'Other key')];
    render(
      <ComputeSetup
        catalog={{ ...named, ssh_connection_id: 'other-key' }}
        connections={keys}
        onSaved={vi.fn()}
      />,
    );
    const retry = await screen.findByRole('button', { name: 'Retry automatic setup' });
    // Another key would make it another request, reserving setups again.
    expect(screen.getByText('Control-plane administration')).toBeVisible();
    fireEvent.click(retry);
    await waitFor(() =>
      expect(api.createAutomaticComputeSetup).toHaveBeenLastCalledWith({
        ...savedParameters,
        request_id: 'setup-pending',
      }),
    );
  });

  it('starts a new setup with the one key named now', async () => {
    vi.mocked(api.createAutomaticComputeSetup).mockRejectedValue(new Error('Try again.'));
    vi.mocked(api.getComputeAutomaticSetup).mockResolvedValue({
      revision: 0,
      available: true,
      deployment_sha: 'c'.repeat(40),
      blocked_reasons: [],
      defaults: savedParameters,
      pending_request_id: 'setup-pending',
    });
    const keys = [...connections, sshConnection('other-key', 'Other key')];
    render(
      <ComputeSetup
        catalog={{ ...named, ssh_connection_id: 'other-key' }}
        connections={keys}
        onSaved={vi.fn()}
      />,
    );
    await screen.findByRole('button', { name: 'Retry automatic setup' });
    fireEvent.click(screen.getByRole('button', { name: 'Start new setup' }));
    expect(screen.getByText('Other key')).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Configure automatically' }));
    await waitFor(() => expect(api.createAutomaticComputeSetup).toHaveBeenCalled());
    const [sent] = vi.mocked(api.createAutomaticComputeSetup).mock.calls[0];
    expect(sent.control.connection_id).toBe('other-key');
    expect(sent.request_id).not.toBe('setup-pending');
  });

  it('recovers a browser request after reload before the server has saved defaults', async () => {
    vi.mocked(api.createAutomaticComputeSetup).mockRejectedValueOnce(
      new Error('Connection timed out.'),
    );
    const initial = render(
      <ComputeSetup catalog={named} connections={connections} onSaved={vi.fn()} />,
    );
    await waitFor(() =>
      expectReady(screen.getByRole('button', { name: 'Configure automatically' })),
    );
    fillAutomaticSetup();
    fireEvent.click(screen.getByRole('button', { name: 'Configure automatically' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Connection timed out.');
    const original = vi.mocked(api.createAutomaticComputeSetup).mock.calls[0][0];
    expect(original).toEqual({ ...savedParameters, request_id: expect.any(String) });
    initial.unmount();
    vi.mocked(api.getComputeAutomaticSetup).mockResolvedValue({
      revision: 0,
      available: true,
      deployment_sha: 'c'.repeat(40),
      blocked_reasons: [],
      machine_defaults: machineDefaults,
    });

    const saved = vi.fn();
    const restored = render(
      <ComputeSetup catalog={named} connections={connections} onSaved={saved} />,
    );
    const retry = await screen.findByRole('button', { name: 'Retry automatic setup' });
    expect(screen.getByLabelText('SSH address')).toHaveValue('control.example.org');
    expect(screen.getByLabelText('Sandbox DNS server')).toHaveValue('1.1.1.1');
    expect(api.createAutomaticComputeSetup).toHaveBeenCalledTimes(1);
    fireEvent.click(retry);
    await waitFor(() => expect(saved).toHaveBeenCalledOnce());
    expect(vi.mocked(api.createAutomaticComputeSetup).mock.calls[1][0]).toEqual(original);
    restored.unmount();

    render(<ComputeSetup catalog={named} connections={connections} onSaved={vi.fn()} />);
    await waitFor(() =>
      expectReady(screen.getByRole('button', { name: 'Configure automatically' })),
    );
    expect(screen.queryByRole('button', { name: 'Retry automatic setup' })).not.toBeInTheDocument();
  });

  it('reuses completed setup defaults for a control machine only without creating capacity until explicitly submitted', async () => {
    vi.mocked(api.getComputeAutomaticSetup).mockResolvedValue({
      revision: 0,
      available: true,
      deployment_sha: 'c'.repeat(40),
      blocked_reasons: [],
      machine_defaults: machineDefaults,
      defaults: savedParameters,
      pending_request_id: null,
    });
    const saved = vi.fn();
    render(<ComputeSetup catalog={named} connections={connections} onSaved={saved} />);
    const configure = screen.getByRole('button', { name: 'Configure automatically' });
    await waitFor(() => expectReady(configure));
    expect(screen.getByLabelText('Protected infrastructure networks')).toHaveValue(
      savedParameters.protected_cidrs.join('\n'),
    );
    expect(screen.queryByLabelText('Gateway host address')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Gateway SSH username')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Gateway SSH connection')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Gateway inference port')).not.toBeInTheDocument();
    expect(screen.queryByText('Gateway machine')).not.toBeInTheDocument();
    expect(api.createAutomaticComputeSetup).not.toHaveBeenCalled();
    fireEvent.click(configure);
    await waitFor(() => expect(saved).toHaveBeenCalledOnce());
    expect(api.createAutomaticComputeSetup).toHaveBeenCalledWith({
      ...savedParameters,
      request_id: expect.any(String),
    });
    const request = vi.mocked(api.createAutomaticComputeSetup).mock.calls[0][0];
    expect(request).not.toHaveProperty('gateway');
    expect(request).not.toHaveProperty('gateway_port');
  });

  it('starts a fresh request for unchanged settings when the administrator explicitly restarts', async () => {
    vi.mocked(api.getComputeAutomaticSetup).mockResolvedValue({
      revision: 0,
      available: true,
      deployment_sha: 'c'.repeat(40),
      blocked_reasons: [],
      defaults: savedParameters,
      pending_request_id: 'setup-stuck',
    });
    render(<ComputeSetup catalog={named} connections={connections} onSaved={vi.fn()} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Start new setup' }));
    expect(screen.getByLabelText('SSH address')).toHaveValue('control.example.org');
    expect(api.createAutomaticComputeSetup).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Configure automatically' }));
    await waitFor(() => expect(api.createAutomaticComputeSetup).toHaveBeenCalledOnce());
    const request = vi.mocked(api.createAutomaticComputeSetup).mock.calls[0][0];
    expect(request).toEqual({ ...savedParameters, request_id: expect.any(String) });
    expect(request.request_id).not.toBe('setup-stuck');
  });
});

describe('the SSH key automatic setup reaches this node with', () => {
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
        connection_fields: [
          { key: 'known_hosts', label: 'Verified SSH host keys', type: 'textarea' },
        ],
        secret_label: 'SSH private key',
      },
    ],
  };
  const unverified = (connection: ComputeConnection): ComputeConnection => ({
    ...connection,
    status: 'unverified',
    blocked_reasons: [
      { code: 'connection_unverified', message: 'Validate this connection before deployment.' },
    ],
  });

  // The servers page lists each key the form saves, so the form can choose it.
  function ServersPage({
    keySaved,
    onSaved,
  }: {
    keySaved: (connection: ComputeConnection) => void;
    onSaved: () => void;
  }) {
    const [keys, setKeys] = useState<ComputeConnection[]>([]);
    return (
      <ComputeSetup
        catalog={catalog}
        connections={keys}
        onConnectionSaved={(connection) => {
          keySaved(connection);
          setKeys((current) => [connection, ...current.filter((key) => key.id !== connection.id)]);
        }}
        onSaved={onSaved}
      />
    );
  }

  function fillMachineAndNetwork() {
    fireEvent.change(screen.getByLabelText('SSH address'), {
      target: { value: 'control.example.org' },
    });
    fireEvent.change(screen.getByLabelText('SSH username'), {
      target: { value: 'operator' },
    });
    fireEvent.change(screen.getByLabelText('Sandbox network pool'), {
      target: { value: '172.29.0.0/16' },
    });
    fireEvent.change(screen.getByLabelText('Sandbox DNS server'), {
      target: { value: '1.1.1.1' },
    });
    fireEvent.change(screen.getByLabelText('Protected infrastructure networks'), {
      target: { value: '203.0.113.0/24, 198.51.100.0/24\n192.0.2.0/24' },
    });
  }

  // A fresh deployment has no SSH key, and no other page adds one before a
  // server setup exists: Add server needs a setup first.
  it('is added in the form on a fresh deployment, verified, and saved only once', async () => {
    const added = unverified(sshConnection('new-key', 'Control-plane key'));
    vi.mocked(api.saveComputeConnection).mockResolvedValue({ connection: added });
    vi.mocked(api.validateComputeConnection).mockResolvedValue({
      connection: sshConnection('new-key', 'Control-plane key'),
    });
    vi.mocked(api.createAutomaticComputeSetup).mockRejectedValueOnce(
      new Error('Connection timed out.'),
    );
    const keySaved = vi.fn();
    const saved = vi.fn();
    render(<ServersPage keySaved={keySaved} onSaved={saved} />);
    const configure = screen.getByRole('button', { name: 'Configure automatically' });
    await waitFor(() => expectReady(configure));
    expect(screen.queryByText(/under Connections/)).not.toBeInTheDocument();
    expect(screen.getByText('A new key, added below')).toBeVisible();
    fillMachineAndNetwork();
    fireEvent.change(screen.getByLabelText('SSH private key'), {
      target: { value: 'private-key-input' },
    });
    // Setup refuses a key without verified host keys, so none is saved without them.
    fireEvent.click(configure);
    expect(api.saveComputeConnection).not.toHaveBeenCalled();
    fireEvent.change(screen.getByLabelText('Verified SSH host keys'), {
      target: { value: 'control.example.org ssh-ed25519 AAAAC3Nza' },
    });
    fireEvent.click(configure);
    expect(await screen.findByRole('alert')).toHaveTextContent('Connection timed out.');
    expect(api.saveComputeConnection).toHaveBeenCalledWith({
      name: 'Control-plane key',
      provider_id: 'existing_ssh',
      configuration: { known_hosts: 'control.example.org ssh-ed25519 AAAAC3Nza' },
      secret: 'private-key-input',
    });
    expect(api.validateComputeConnection).toHaveBeenCalledWith('new-key');
    // The key it adds becomes the one every server signs in with.
    expect(api.setComputeSshKey).toHaveBeenCalledWith('new-key');
    expect(keySaved).toHaveBeenLastCalledWith(expect.objectContaining({ status: 'verified' }));
    expect(screen.queryByLabelText('SSH private key')).not.toBeInTheDocument();
    expect(screen.getByText('Control-plane key')).toBeVisible();
    const request = { ...savedParameters, request_id: expect.any(String) };
    expect(api.createAutomaticComputeSetup).toHaveBeenLastCalledWith({
      ...request,
      control: { ...savedParameters.control, connection_id: 'new-key' },
    });

    fireEvent.click(configure);
    await waitFor(() => expect(saved).toHaveBeenCalledOnce());
    expect(api.saveComputeConnection).toHaveBeenCalledOnce();
    expect(api.setComputeSshKey).toHaveBeenCalledOnce();
    const [first, retry] = vi.mocked(api.createAutomaticComputeSetup).mock.calls;
    expect(retry[0]).toEqual(first[0]);
  });

  it('verifies a chosen key that is not verified yet before the setup is sent', async () => {
    const key = sshConnection('control-key', 'Control-plane administration');
    vi.mocked(api.validateComputeConnection).mockResolvedValue({ connection: key });
    const saved = vi.fn();
    render(
      <ComputeSetup
        catalog={{ ...catalog, ssh_connection_id: 'control-key' }}
        connections={[unverified(key)]}
        onConnectionSaved={vi.fn()}
        onSaved={saved}
      />,
    );
    const configure = screen.getByRole('button', { name: 'Configure automatically' });
    await waitFor(() => expectReady(configure));
    expect(screen.queryByText('A new key, added below')).toBeNull();
    expect(screen.queryByLabelText('SSH private key')).not.toBeInTheDocument();
    fillAutomaticSetup();
    fireEvent.click(configure);
    await waitFor(() => expect(saved).toHaveBeenCalledOnce());
    expect(api.validateComputeConnection).toHaveBeenCalledWith('control-key');
    expect(api.saveComputeConnection).not.toHaveBeenCalled();
    expect(api.setComputeSshKey).not.toHaveBeenCalled();
    expect(api.createAutomaticComputeSetup).toHaveBeenCalledWith({
      ...savedParameters,
      request_id: expect.any(String),
    });
  });

  it('says when the chosen key holds no verified host key for this node', async () => {
    const hostKey = (hosts: string[]) => ({
      hosts,
      type: 'ssh-ed25519',
      fingerprint: 'SHA256:machine',
      marker: null,
    });
    const keys: ComputeConnection[] = [
      { ...sshConnection('bare-key', 'Bare key'), host_keys: [] },
      { ...sshConnection('other-key', 'Other key'), host_keys: [hostKey(['198.51.100.9'])] },
      {
        ...sshConnection('control-key', 'Control-plane administration'),
        host_keys: [hostKey(['[control.example.org]:2222'])],
      },
    ];
    const setup = (id: string) => (
      <ComputeSetup
        catalog={{ ...catalog, ssh_connection_id: id }}
        connections={keys}
        onConnectionSaved={vi.fn()}
        onSaved={vi.fn()}
      />
    );
    const { rerender } = render(setup('bare-key'));
    await waitFor(() =>
      expectReady(screen.getByRole('button', { name: 'Configure automatically' })),
    );
    fireEvent.change(screen.getByLabelText('SSH address'), {
      target: { value: 'control.example.org' },
    });
    // Settings → Compute names the key; the warning follows it.
    const choose = (id: string) => rerender(setup(id));

    expect(screen.getByText(/^Bare key has no verified host keys\. Setup checks/)).toBeVisible();
    choose('other-key');
    expect(
      screen.getByText(
        /^None of the verified host keys on Other key is for control\.example\.org\./,
      ),
    ).toBeVisible();
    // On port 22 an entry for port 2222 is not this machine's; on 2222 it is.
    choose('control-key');
    expect(screen.getByText(/is for control\.example\.org\. Setup checks/)).toBeVisible();
    fireEvent.change(screen.getByLabelText('SSH port'), {
      target: { value: '2222' },
    });
    expect(screen.queryByText(/verified host keys/)).not.toBeInTheDocument();
  });

  it('leaves an address or port setup refuses to setup, and says when no host key can be read', async () => {
    const keys: ComputeConnection[] = [
      {
        ...sshConnection('other-key', 'Other key'),
        host_keys: [
          { hosts: ['198.51.100.9'], type: 'ssh-ed25519', fingerprint: 'SHA256:x', marker: null },
        ],
      },
      { ...sshConnection('garbled-key', 'Garbled key'), host_keys: [], unreadable_host_keys: 2 },
    ];
    const setup = (id: string) => (
      <ComputeSetup
        catalog={{ ...catalog, ssh_connection_id: id }}
        connections={keys}
        onConnectionSaved={vi.fn()}
        onSaved={vi.fn()}
      />
    );
    const { rerender } = render(setup('other-key'));
    await waitFor(() =>
      expectReady(screen.getByRole('button', { name: 'Configure automatically' })),
    );
    const address = screen.getByLabelText('SSH address');

    fireEvent.change(address, { target: { value: '[2001:db8::1]' } });
    expect(screen.queryByText(/verified host keys/)).not.toBeInTheDocument();
    fireEvent.change(address, { target: { value: 'control.example.org' } });
    expect(screen.getByText(/^None of the verified host keys on Other key is for/)).toBeVisible();
    fireEvent.change(screen.getByLabelText('SSH port'), {
      target: { value: '' },
    });
    expect(screen.queryByText(/verified host keys/)).not.toBeInTheDocument();
    rerender(setup('garbled-key'));
    expect(
      screen.getByText(/^None of the verified host keys on Garbled key can be read\. Setup checks/),
    ).toBeVisible();
  });
});
