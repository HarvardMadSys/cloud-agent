// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import * as api from '@/lib/api/compute';
import type {
  ComputeCatalog,
  ComputeConnection,
  ComputeOperation,
  ServerCheck,
} from '@/lib/api/compute';
import { passingCheck } from '@/test/compute';

import AddComputeServer from './AddComputeServer';

vi.mock('@/lib/api/compute', () => ({
  checkComputeServer: vi.fn(),
  createComputeServer: vi.fn(),
  getComputeOperations: vi.fn(),
  importComputeResource: vi.fn(),
  saveComputeConnection: vi.fn(),
}));

const catalog: ComputeCatalog = {
  secret_store_configured: true,
  deployment_profiles: [{ id: 'secure-kata', label: 'Kata isolation' }],
  providers: [
    {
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
    id: 'ssh-account',
    name: 'Lab key',
    provider_id: 'existing_ssh',
    configuration: { known_hosts: 'verified-public-key' },
    status: 'verified',
    masked_summary: 'SSH credential configured',
    revision: 1,
    blocked_reasons: [],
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
  vi.resetAllMocks();
  vi.mocked(api.checkComputeServer).mockResolvedValue({ check: passingCheck() });
  vi.mocked(api.createComputeServer).mockResolvedValue({ operation: operation() });
  vi.mocked(api.getComputeOperations).mockResolvedValue({ operations: [] });
});
afterEach(cleanup);

function renderAdd(onOperation = vi.fn()) {
  render(
    <AddComputeServer
      catalog={catalog}
      connections={connections}
      onOperation={onOperation}
      onConnectionSaved={vi.fn()}
    />,
  );
  return onOperation;
}
function fillSshForm(path = '/home/agent/cloud-agent') {
  fireEvent.change(screen.getByLabelText('Server name'), { target: { value: 'Test server' } });
  fireEvent.change(screen.getByLabelText('Host address'), { target: { value: 'host.example' } });
  fireEvent.change(screen.getByLabelText('SSH user'), { target: { value: 'agent' } });
  fireEvent.change(screen.getByLabelText('Sandbox storage path'), { target: { value: path } });
}
const add = () => fireEvent.click(screen.getByRole('button', { name: 'Add server' }));

describe('adding an existing SSH server', () => {
  it('submits SSH credential references and leaves deployment selection to the server', async () => {
    const next = operation();
    const receive = renderAdd();
    expect(screen.queryByLabelText('Agent deployment')).not.toBeInTheDocument();
    expect(screen.queryByText('Deployment settings')).not.toBeInTheDocument();
    expect(screen.getByLabelText('Sandbox storage path')).toHaveValue('');
    expect(screen.getByLabelText('Sandbox storage path')).toBeRequired();
    expect(screen.getByRole('region', { name: 'Sandbox storage' })).toBeVisible();
    fillSshForm(' /mnt/custom-data/ ');
    add();
    await waitFor(() => expect(receive).toHaveBeenCalledWith(next, true));
    const checked = {
      provider_id: 'existing_ssh',
      connection_id: 'ssh-account',
      configuration: { address: 'host.example', username: 'agent' },
      sandbox_storage_path: '/mnt/custom-data',
    };
    // The machine is checked first, with the values of the server it adds.
    expect(api.checkComputeServer).toHaveBeenCalledWith({
      ...checked,
      deployment_profile: undefined,
    });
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

  it('says it is checking the server while the check runs', async () => {
    let finish: (value: { check: ServerCheck }) => void = () => undefined;
    vi.mocked(api.checkComputeServer).mockReturnValueOnce(
      new Promise((resolve) => {
        finish = resolve;
      }),
    );
    const receive = renderAdd();
    fillSshForm();
    add();
    expect(await screen.findByRole('button', { name: 'Checking server…' })).toBeDisabled();
    expect(api.createComputeServer).not.toHaveBeenCalled();
    finish({ check: passingCheck() });
    await waitFor(() => expect(receive).toHaveBeenCalledWith(operation(), true));
    expect(await screen.findByRole('button', { name: 'Add server' })).toBeEnabled();
  });

  it('says what an existing machine needs before anything is submitted', () => {
    renderAdd();
    expect(
      screen.getByText(/Ubuntu 22\.04, 24\.04 or 26\.04 on x86-64 with KVM, and the SSH user/),
    ).toBeVisible();
    expect(
      screen.getByText(/needs passwordless sudo\. Add server checks the machine/),
    ).toBeVisible();
    expect(screen.getByText(/adds nothing until it passes/)).toBeVisible();
    expect(screen.getByText(/bind a folder onto itself in \/etc\/fstab/)).toBeVisible();
  });

  it('adds nothing when the check fails, shows the fixes, and adds the server once it passes', async () => {
    vi.mocked(api.checkComputeServer).mockResolvedValueOnce({
      check: passingCheck({ ready: false, blocked_reasons: [sudo, storage] }),
    });
    const receive = renderAdd();
    fillSshForm();
    add();
    expect(
      await screen.findByText('host.example is not ready for server setup. Nothing was added.'),
    ).toBeVisible();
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
    expect(api.createComputeServer).not.toHaveBeenCalled();
    expect(receive).not.toHaveBeenCalled();

    // The machine was fixed: the same button checks again, then adds it.
    add();
    await waitFor(() => expect(receive).toHaveBeenCalledWith(operation(), true));
    expect(api.checkComputeServer).toHaveBeenCalledTimes(2);
    expect(api.createComputeServer).toHaveBeenCalledTimes(1);
    expect(screen.queryByText(/is not ready for server setup/)).not.toBeInTheDocument();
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
    fireEvent.change(screen.getByLabelText('Sandbox storage path'), {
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
