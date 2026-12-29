// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import * as api from '@/lib/api/compute';
import { forgetAgentRunnerHost } from '@/lib/api/admin';
import type {
  ComputeAllocation,
  ComputeCatalog,
  ComputeConnection,
  ComputeOperation,
} from '@/lib/api/compute';
import { APIError } from '@/lib/utils/errors';
import { expectReady } from '@/test/heldRequest';
import {
  allocationFields,
  confirmServerRemoval,
  connectionFields,
  nodeAddress,
  operationFields,
  passingCheck,
  providerFields,
  renewalPolicy,
  serverHost,
} from '@/test/compute';

import ComputeResources from './ComputeResources';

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
    revision: 0,
    available: true,
    deployment_sha: 'c'.repeat(40),
    blocked_reasons: [],
  });
});
afterEach(cleanup);

describe('resource dashboard', () => {
  it('shows only the newest periodic inspection for each server', async () => {
    vi.mocked(api.getComputeOperations).mockResolvedValue({
      operations: [
        operation({
          id: 'inspect-newest',
          kind: 'inspect',
          state: 'blocked',
          message: "CloudLab cannot confirm this experiment's existence or visibility",
          updated_at: '2026-10-04T08:05:00Z',
        }),
        operation({
          id: 'inspect-older',
          kind: 'inspect',
          state: 'blocked',
          message: "CloudLab cannot confirm this experiment's existence or visibility",
          updated_at: '2026-10-04T08:03:00Z',
        }),
        operation({ id: 'acquire-original', state: 'succeeded' }),
      ],
    });

    render(<ComputeResources onHostsChanged={vi.fn()} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Activity' }));
    expect(screen.getByText('No active operations.')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Show recent operations' }));
    expect(
      screen.getAllByRole('button', { name: /inspect · CloudLab experiment · blocked/ }),
    ).toHaveLength(1);
    expect(
      screen.getByRole('button', { name: /acquire · CloudLab experiment · succeeded/ }),
    ).toBeInTheDocument();
  });

  it('keeps failed operations with recovery actions in the default Activity view', async () => {
    vi.mocked(api.getComputeOperations).mockResolvedValue({
      operations: [
        operation({
          state: 'failed',
          message: 'CloudLab had no matching capacity',
          allowed_actions: ['retry', 'cancel'],
        }),
      ],
    });

    render(<ComputeResources onHostsChanged={vi.fn()} />);
    fireEvent.click(await screen.findByRole('button', { name: /Activity.*1 active/ }));

    expect(
      screen.getByRole('button', { name: /acquire · CloudLab experiment · failed/ }),
    ).toBeInTheDocument();
  });

  it('keeps settled non-actionable operations in recent Activity only', async () => {
    vi.mocked(api.getComputeOperations).mockResolvedValue({
      operations: [
        operation({
          state: 'unknown',
          allowed_actions: [],
          message: 'External result is being reconciled',
        }),
      ],
    });
    render(<ComputeResources onHostsChanged={vi.fn()} />);
    const oldServer = await screen.findByRole('row', { name: /old-host/ });
    expect(within(oldServer).getByRole('cell', { name: '3' })).toBeInTheDocument();
    // A drain nobody owns on this page reads as paused, never as `draining`.
    expect(within(oldServer).getByText('Paused')).toBeInTheDocument();
    fireEvent.click(await screen.findByRole('button', { name: 'Activity' }));
    expect(screen.getByText('No active operations.')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Show recent operations' }));
    fireEvent.click(
      await screen.findByRole('button', { name: /acquire · CloudLab experiment · unknown/ }),
    );
    const dialog = await screen.findByRole('dialog', { name: 'Resource operation' });
    expect(within(dialog).getByText('External result is being reconciled')).toBeInTheDocument();
    expect(
      within(dialog).queryByRole('button', { name: 'Retry operation' }),
    ).not.toBeInTheDocument();
    expect(
      within(dialog).queryByRole('button', { name: 'Cancel operation' }),
    ).not.toBeInTheDocument();
  });

  it('offers explicit reconciliation for an unknown acquisition without creating a resource', async () => {
    vi.mocked(api.getComputeOperations).mockResolvedValue({
      operations: [operation({ state: 'unknown', allowed_actions: ['resolve'] })],
    });
    vi.mocked(api.resolveComputeOperation).mockResolvedValue({
      operation: operation({ state: 'pending' }),
    });
    render(<ComputeResources onHostsChanged={vi.fn()} />);
    fireEvent.click(await screen.findByRole('button', { name: /Activity.*1 active/ }));
    fireEvent.click(
      await screen.findByRole('button', { name: /acquire · CloudLab experiment · unknown/ }),
    );
    fireEvent.change(await screen.findByLabelText('Existing experiment UUID'), {
      target: { value: 'confirmed-experiment-id' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Adopt this experiment and continue' }));
    await waitFor(() =>
      expect(api.resolveComputeOperation).toHaveBeenCalledWith('op-a', 'confirmed-experiment-id'),
    );
    expect(api.createComputeServer).not.toHaveBeenCalled();
  });

  it('closes an unknown acquisition as never created only once the portal was checked', async () => {
    const lost = operation({
      state: 'unknown',
      allowed_actions: ['retry', 'resolve', 'confirm_absent'],
    });
    const closed = {
      ...lost,
      state: 'cancelled' as const,
      message: 'An administrator confirmed the provider created nothing for this request.',
      allowed_actions: [],
    };
    vi.mocked(api.getComputeOperations).mockResolvedValue({ operations: [lost] });
    vi.mocked(api.confirmComputeOperationAbsent).mockImplementation(async () => {
      vi.mocked(api.getComputeOperations).mockResolvedValue({ operations: [closed] });
      return { operation: closed };
    });
    render(<ComputeResources onHostsChanged={vi.fn()} />);
    fireEvent.click(await screen.findByRole('button', { name: /Activity.*1 active/ }));
    fireEvent.click(
      await screen.findByRole('button', { name: /acquire · CloudLab experiment · unknown/ }),
    );
    const dialog = await screen.findByRole('dialog', { name: 'Resource operation' });
    expect(within(dialog).getByText(/It is never retried/)).toBeInTheDocument();
    const close = within(dialog).getByRole('button', { name: 'Nothing was created' });
    expect(close).toBeDisabled();
    fireEvent.click(close);
    expect(api.confirmComputeOperationAbsent).not.toHaveBeenCalled();

    fireEvent.click(
      within(dialog).getByRole('checkbox', { name: /it has no experiment for this request/ }),
    );
    fireEvent.click(close);
    await waitFor(() => expect(api.confirmComputeOperationAbsent).toHaveBeenCalledWith('op-a'));
    expect(await within(dialog).findByText('acquire: cancelled')).toBeInTheDocument();
    expect(
      within(dialog).queryByRole('button', { name: 'Nothing was created' }),
    ).not.toBeInTheDocument();
    expect(api.resolveComputeOperation).not.toHaveBeenCalled();
    expect(api.actOnComputeOperation).not.toHaveBeenCalled();
  });

  it('names a server whose acquisition created nothing as not created, not disconnected', async () => {
    vi.mocked(api.getComputeServers).mockResolvedValue({
      allocations: [
        allocation({ name: 'Lost request', state: 'absent', external_id: null, nodes: [] }),
      ],
      hosts: [],
      active_host: null,
      observed_at: '2026-10-04T08:00:00Z',
    });
    render(<ComputeResources onHostsChanged={vi.fn()} />);
    fireEvent.click(await screen.findByRole('button', { name: /Show released/ }));
    const row = screen.getByRole('row', { name: 'Lost request' });
    expect(within(row).getByText('Not created')).toBeInTheDocument();
    expect(within(row).queryByText('Disconnected')).not.toBeInTheDocument();
  });

  it('keeps one resource row and its retained count when the global target changes', async () => {
    vi.mocked(api.getComputeServers).mockResolvedValue({
      allocations: [allocation()],
      hosts: [
        serverHost('host-a', 'online', {
          retained_groups: 5,
          allocation_id: 'resource-a',
          compute_node_id: 'node-a',
        }),
        serverHost('old-host', 'online', { retained_groups: 3 }),
      ],
      active_host: 'host-a',
      observed_at: '2026-10-04T08:00:00Z',
    });
    const { rerender } = render(<ComputeResources onHostsChanged={vi.fn()} activeHost="host-a" />);
    const table = await screen.findByRole('table', { name: 'Server inventory' });
    expect(within(table).getAllByRole('rowheader')).toHaveLength(2);
    const cloudRow = screen.getByRole('row', { name: /CloudLab experiment/ });
    const oldRow = screen.getByRole('row', { name: /old-host/ });
    expect(within(cloudRow).getByRole('cell', { name: '5' })).toBeInTheDocument();
    expect(within(cloudRow).getByText('Current target')).toBeInTheDocument();
    expect(within(oldRow).getByRole('cell', { name: '3' })).toBeInTheDocument();
    rerender(<ComputeResources onHostsChanged={vi.fn()} activeHost="old-host" />);
    expect(within(oldRow).getByText('Current target')).toBeInTheDocument();
    expect(within(cloudRow).queryByText('Current target')).not.toBeInTheDocument();
    expect(within(cloudRow).getByRole('cell', { name: '5' })).toBeInTheDocument();
    expect(within(oldRow).getByRole('cell', { name: '3' })).toBeInTheDocument();
  });

  it('hides released resources without letting their old host bindings conceal live inventory', async () => {
    const staleObservation = {
      code: 'observation_stale',
      message: 'Resource observation needs refresh.',
    };
    vi.mocked(api.getComputeServers).mockResolvedValue({
      allocations: [
        allocation({
          id: 'current-resource',
          name: 'Current CloudLab',
          external_id: 'current-experiment',
          expires_at: '2099-10-05T08:00:00Z',
        }),
        allocation({
          id: 'released-resource',
          name: 'Released CloudLab',
          state: 'terminated',
          external_id: 'released-experiment',
          expires_at: '2000-10-05T08:00:00Z',
          blocked_reasons: [staleObservation],
          nodes: [{ ...nodeAddress, id: 'released-node', name: 'old node', hosts: ['old-host'] }],
        }),
        allocation({
          id: 'absent-resource',
          name: 'Absent CloudLab',
          state: 'absent',
          external_id: 'absent-experiment',
          expires_at: '2000-10-05T08:00:00Z',
          blocked_reasons: [staleObservation],
          nodes: [],
        }),
      ],
      hosts: [serverHost('old-host', 'online', { retained_groups: 3 })],
      active_host: null,
      observed_at: '2026-10-04T08:00:00Z',
    });

    render(<ComputeResources onHostsChanged={vi.fn()} />);

    const table = await screen.findByRole('table', { name: 'Server inventory' });
    expect(within(table).getAllByRole('rowheader')).toHaveLength(2);
    expect(screen.getByRole('row', { name: 'Current CloudLab' })).toBeInTheDocument();
    expect(screen.getByRole('row', { name: 'old-host' })).toBeInTheDocument();
    expect(screen.queryByRole('row', { name: 'Released CloudLab' })).not.toBeInTheDocument();
    expect(screen.queryByRole('row', { name: 'Absent CloudLab' })).not.toBeInTheDocument();

    const showReleased = screen.getByRole('button', { name: 'Show released (2)' });
    expect(showReleased).toHaveAttribute('aria-pressed', 'false');
    fireEvent.click(showReleased);

    const released = screen.getByRole('row', { name: 'Released CloudLab' });
    const absent = screen.getByRole('row', { name: 'Absent CloudLab' });
    expect(within(released).getByText('Released')).toBeInTheDocument();
    expect(within(absent).getByText('Disconnected')).toBeInTheDocument();
    expect(screen.queryByText(staleObservation.message)).not.toBeInTheDocument();
    expect(screen.queryByText('Deadline passed')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Hide released' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );

    fireEvent.click(screen.getByRole('button', { name: 'Hide released' }));
    expect(screen.queryByRole('row', { name: 'Released CloudLab' })).not.toBeInTheDocument();
    expect(screen.queryByRole('row', { name: 'Absent CloudLab' })).not.toBeInTheDocument();
  });

  it('opens one management panel for all enrollments of the selected machine', async () => {
    const controls = vi.fn((hosts: string[]) => <div>Controls: {hosts.join(', ')}</div>);
    vi.mocked(api.getComputeServers).mockResolvedValue({
      allocations: [],
      hosts: [
        serverHost('old-host', 'draining', { retained_groups: 3 }),
        serverHost('kata-host', 'online', { retained_groups: 4 }),
      ],
      active_host: 'kata-host',
      observed_at: '2026-10-04T08:00:00Z',
    });
    render(
      <ComputeResources
        onHostsChanged={vi.fn()}
        renderHostControls={controls}
        serverGroups={[
          {
            name: 'Team server',
            host: { host: 'kata-host' },
            members: [{ host: 'old-host' }, { host: 'kata-host' }],
          },
        ]}
      />,
    );
    const table = await screen.findByRole('table', { name: 'Server inventory' });
    expect(within(table).getAllByRole('rowheader')).toHaveLength(1);
    const row = screen.getByRole('row', { name: /Team server/ });
    expect(within(row).getByRole('cell', { name: '7' })).toBeInTheDocument();
    expect(within(row).getByText('Current target')).toBeInTheDocument();
    expect(within(row).getByText('Online')).toBeInTheDocument();
    expect(controls).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Manage Team server' }));
    expect(controls).toHaveBeenCalledWith(['old-host', 'kata-host']);
    const dialog = screen.getByRole('dialog', { name: 'Team server' });
    expect(within(dialog).getByText('Controls: old-host, kata-host')).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Close panel' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('keeps resource actions, renewal drafts and activity under the selected server', async () => {
    vi.mocked(api.getComputeOperations).mockResolvedValue({
      operations: [
        operation(),
        operation({
          id: 'other-op',
          allocation_id: 'other-resource',
          message: 'Other server activity',
        }),
      ],
    });
    const controls = vi.fn((hosts: string[]) => <button>Pause {hosts.join(', ')}</button>);
    const useHost = vi.fn();
    render(
      <ComputeResources
        onHostsChanged={vi.fn()}
        renderHostControls={controls}
        activeHost="old-host"
        eligibleHosts={['host-a']}
        onUseHost={useHost}
        hostNotice="Host command saved."
      />,
    );
    expect(controls).not.toHaveBeenCalled();
    fireEvent.click(await screen.findByRole('button', { name: 'Manage CloudLab experiment' }));
    let dialog = screen.getByRole('dialog', { name: 'CloudLab experiment' });
    expect(controls).toHaveBeenCalledWith(['host-a']);
    expect(within(dialog).getByRole('status')).toHaveTextContent('Host command saved.');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Use for new sandboxes' }));
    expect(useHost).toHaveBeenCalledWith('host-a');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Lease' }));
    expect(within(dialog).queryByRole('button', { name: 'Pause host-a' })).not.toBeInTheDocument();
    fireEvent.change(within(dialog).getByLabelText('Renewal reason'), {
      target: { value: 'Keep this draft' },
    });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Overview' }));
    expect(within(dialog).getByRole('button', { name: 'Pause host-a' })).toBeVisible();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Lease' }));
    expect(within(dialog).getByLabelText('Renewal reason')).toHaveValue('Keep this draft');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Activity' }));
    expect(within(dialog).queryByText('Other server activity')).not.toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole('button', { name: /acquire · running/ }));
    const operationDialog = screen.getByRole('dialog', { name: 'Resource operation' });
    fireEvent.click(within(operationDialog).getByRole('button', { name: 'Back' }));
    dialog = screen.getByRole('dialog', { name: 'CloudLab experiment' });
    expect(within(dialog).getByRole('button', { name: 'Activity' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    fireEvent.click(within(dialog).getByRole('button', { name: /acquire · running/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Close panel' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('retains a working Host management entry when the compute query fails', async () => {
    vi.mocked(api.getComputeServers).mockRejectedValue(new Error('Resource service unavailable'));
    const controls = vi.fn(() => <button>Pause old-host</button>);
    render(
      <ComputeResources
        onHostsChanged={vi.fn()}
        renderHostControls={controls}
        serverGroups={[
          {
            name: 'Original server',
            host: { host: 'old-host' },
            members: [{ host: 'old-host', status: 'online' }],
          },
        ]}
      />,
    );
    await screen.findByText('Resource service unavailable');
    fireEvent.click(screen.getByRole('button', { name: 'Manage Original server' }));
    const dialog = screen.getByRole('dialog', { name: 'Original server' });
    expect(within(dialog).getByRole('button', { name: 'Pause old-host' })).toBeInTheDocument();
    expect(controls).toHaveBeenCalledWith(['old-host']);
  });

  it('does not offer placement or lease controls for an ineligible SSH server', async () => {
    vi.mocked(api.getComputeServers).mockResolvedValue({
      allocations: [
        allocation({ provider_id: 'existing_ssh', allowed_actions: ['retire'], expires_at: null }),
      ],
      hosts: [],
      active_host: null,
      observed_at: '2026-10-04T08:00:00Z',
    });
    render(<ComputeResources onHostsChanged={vi.fn()} eligibleHosts={[]} onUseHost={vi.fn()} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Manage CloudLab experiment' }));
    const dialog = screen.getByRole('dialog', { name: 'CloudLab experiment' });
    expect(within(dialog).queryByRole('button', { name: 'Lease' })).not.toBeInTheDocument();
    expect(
      within(dialog).queryByRole('button', { name: 'Use for new sandboxes' }),
    ).not.toBeInTheDocument();
    fireEvent.click(within(dialog).getByLabelText('Server actions'));
    fireEvent.click(within(dialog).getByRole('menuitem', { name: 'Disconnect server' }));
    expect(
      within(dialog).getByRole('button', { name: 'Preview retirement impact' }),
    ).toBeInTheDocument();
  });

  it('confirms permanent cleanup of a pending server and refreshes both inventories', async () => {
    const pending = allocation({
      name: 'Pending server',
      state: 'unknown',
      external_id: null,
      nodes: [],
      allowed_actions: [],
    });
    const onHostsChanged = vi.fn();
    const onInventory = vi.fn();
    vi.mocked(api.getComputeServers).mockResolvedValue({
      allocations: [pending],
      hosts: [],
      active_host: null,
      observed_at: '2026-10-04T08:00:00Z',
    });
    vi.mocked(api.removeComputeServer).mockImplementation(async () => {
      vi.mocked(api.getComputeServers).mockResolvedValue({
        allocations: [],
        hosts: [],
        active_host: null,
        observed_at: '2026-10-04T08:01:00Z',
      });
      return { removed: true };
    });

    render(<ComputeResources onHostsChanged={onHostsChanged} onInventory={onInventory} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Manage Pending server' }));
    const dialog = screen.getByRole('dialog', { name: 'Pending server' });
    expect(within(dialog).getByText('Pending acquisition')).toBeInTheDocument();
    fireEvent.click(within(dialog).getByLabelText('Server actions'));
    fireEvent.click(within(dialog).getByRole('menuitem', { name: 'Remove server' }));

    expect(within(dialog).getByText(/resource, node and Host records/)).toBeInTheDocument();
    expect(
      within(dialog).getByText('Conversations, run history and shared credentials stay.'),
    ).toBeInTheDocument();
    const remove = within(dialog).getByRole('button', { name: 'Permanently remove server' });
    expect(remove).toBeDisabled();
    expect(api.removeComputeServer).not.toHaveBeenCalled();
    confirmServerRemoval(dialog, 'Pending server');
    fireEvent.click(remove);

    await waitFor(() => expect(api.removeComputeServer).toHaveBeenCalledWith('resource-a', 2));
    expect(await screen.findByRole('status')).toHaveTextContent(
      'Pending server was removed from the server inventory.',
    );
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    await waitFor(() =>
      expect(screen.queryByRole('row', { name: 'Pending server' })).not.toBeInTheDocument(),
    );
    expect(onHostsChanged).toHaveBeenCalledTimes(1);
    expect(onInventory).toHaveBeenLastCalledWith(expect.objectContaining({ allocations: [] }));
    expect(api.retireComputeAllocation).not.toHaveBeenCalled();
  });

  it('keeps a blocked server and displays its removal prerequisite inside confirmation', async () => {
    vi.mocked(api.removeComputeServer).mockRejectedValue(
      new APIError('resource_bound', 'Release this server before removing its records.', 409),
    );
    const onHostsChanged = vi.fn();
    render(<ComputeResources onHostsChanged={onHostsChanged} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Manage CloudLab experiment' }));
    const dialog = screen.getByRole('dialog', { name: 'CloudLab experiment' });
    fireEvent.click(within(dialog).getByLabelText('Server actions'));
    fireEvent.click(within(dialog).getByRole('menuitem', { name: 'Remove server' }));
    expect(within(dialog).getByText(/Release this cloud resource first/)).toBeInTheDocument();
    confirmServerRemoval(dialog, 'CloudLab experiment');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Permanently remove server' }));

    expect(await within(dialog).findByRole('alert')).toHaveTextContent(
      'Release this server before removing its records.',
    );
    expect(screen.getByRole('row', { name: 'CloudLab experiment' })).toBeInTheDocument();
    expect(onHostsChanged).not.toHaveBeenCalled();
    expectReady(within(dialog).getByRole('button', { name: 'Permanently remove server' }));
    fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }));
    expect(within(dialog).getByRole('button', { name: 'Overview' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    expect(api.retireComputeAllocation).not.toHaveBeenCalled();
  });

  it('describes an empty active inventory and offers removal alone once a server is released', async () => {
    vi.mocked(api.getComputeServers).mockResolvedValue({
      allocations: [
        allocation({ name: 'Released server', state: 'terminated', allowed_actions: [] }),
      ],
      hosts: [],
      active_host: null,
      observed_at: '2026-10-04T08:00:00Z',
    });
    render(<ComputeResources onHostsChanged={vi.fn()} />);
    expect(
      await screen.findByText('No active servers. Released servers are hidden.'),
    ).toBeInTheDocument();
    expect(screen.queryByText('Add your first server to run sandboxes.')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Show released (1)' }));
    expect(screen.getByRole('row', { name: 'Released server' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Manage Released server' }));
    const dialog = screen.getByRole('dialog', { name: 'Released server' });
    expect(
      within(dialog).queryByRole('button', { name: 'Release server' }),
    ).not.toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Remove server' }));
    expect(within(dialog).getByRole('heading', { name: 'Remove server' })).toBeInTheDocument();
  });

  it('opens the server activity when an unresolved operation holds a removal', async () => {
    vi.mocked(api.getComputeOperations).mockResolvedValue({
      operations: [
        operation({ state: 'unknown', message: 'Provider result unknown', allowed_actions: [] }),
      ],
    });
    vi.mocked(api.removeComputeServer).mockRejectedValue(
      new APIError(
        'external_operation_unresolved',
        'The external operation is unresolved; reconcile its result before continuing.',
        409,
      ),
    );
    render(<ComputeResources onHostsChanged={vi.fn()} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Manage CloudLab experiment' }));
    const dialog = screen.getByRole('dialog', { name: 'CloudLab experiment' });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Remove server' }));
    expect(within(dialog).queryByRole('button', { name: 'Open activity' })).not.toBeInTheDocument();
    confirmServerRemoval(dialog, 'CloudLab experiment');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Permanently remove server' }));

    expect(await within(dialog).findByRole('alert')).toHaveTextContent(
      'The external operation is unresolved; reconcile its result before continuing.',
    );
    expect(
      within(dialog).queryByRole('button', { name: 'Release server' }),
    ).not.toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Open activity' }));
    expect(within(dialog).getByRole('button', { name: 'Activity' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    expect(within(dialog).getByRole('button', { name: /acquire · unknown/ })).toBeInTheDocument();
  });

  it('leads a removal refused for an unreleased resource to the release step', async () => {
    vi.mocked(api.removeComputeServer).mockRejectedValue(
      new APIError(
        'resource_release_required',
        "Release cloud resources or disable attached hosts before removing this server's records.",
        409,
      ),
    );
    render(<ComputeResources onHostsChanged={vi.fn()} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Manage CloudLab experiment' }));
    const dialog = screen.getByRole('dialog', { name: 'CloudLab experiment' });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Remove server' }));
    confirmServerRemoval(dialog, 'CloudLab experiment');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Permanently remove server' }));

    expect(await within(dialog).findByRole('alert')).toHaveTextContent(
      'Release cloud resources or disable attached hosts',
    );
    expect(within(dialog).queryByRole('button', { name: 'Open activity' })).not.toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Release server' }));
    expect(
      within(dialog).getByRole('button', { name: 'Preview retirement impact' }),
    ).toBeInTheDocument();
    expect(api.retireComputeAllocation).not.toHaveBeenCalled();
  });

  it('removes grouped unmanaged Host records and retries only records that remain', async () => {
    const hosts = ['old-host', 'kata-host'];
    vi.mocked(api.getComputeServers).mockResolvedValue({
      allocations: [],
      hosts: hosts.map((host) => serverHost(host, 'disabled')),
      active_host: null,
      observed_at: '2026-10-04T08:00:00Z',
    });
    vi.mocked(forgetAgentRunnerHost)
      .mockResolvedValueOnce({} as Awaited<ReturnType<typeof forgetAgentRunnerHost>>)
      .mockRejectedValueOnce(
        new APIError('resource_bound', 'Retained sandboxes block removal.', 409),
      )
      .mockResolvedValueOnce({} as Awaited<ReturnType<typeof forgetAgentRunnerHost>>);
    const onHostsChanged = vi.fn();
    render(
      <ComputeResources
        onHostsChanged={onHostsChanged}
        serverGroups={[{ name: 'Team server', members: hosts.map((host) => ({ host })) }]}
      />,
    );
    fireEvent.click(await screen.findByRole('button', { name: 'Manage Team server' }));
    const dialog = screen.getByRole('dialog', { name: 'Team server' });
    fireEvent.click(within(dialog).getByLabelText('Server actions'));
    fireEvent.click(within(dialog).getByRole('menuitem', { name: 'Remove server' }));
    expect(within(dialog).getByText(/Stop the host agent first/)).toBeInTheDocument();
    confirmServerRemoval(dialog, 'Team server');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Permanently remove server' }));

    expect(await within(dialog).findByRole('alert')).toHaveTextContent(
      '1 host record removed. Remaining records: Retained sandboxes block removal.',
    );
    expect(onHostsChanged).toHaveBeenCalledTimes(1);
    fireEvent.click(within(dialog).getByRole('button', { name: 'Permanently remove server' }));
    await waitFor(() => expect(forgetAgentRunnerHost).toHaveBeenCalledTimes(3));
    expect(vi.mocked(forgetAgentRunnerHost).mock.calls.map(([host]) => host)).toEqual([
      'old-host',
      'kata-host',
      'kata-host',
    ]);
    expect(await screen.findByRole('status')).toHaveTextContent(
      'Team server was removed from the server inventory.',
    );
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(onHostsChanged).toHaveBeenCalledTimes(2);
    expect(api.removeComputeServer).not.toHaveBeenCalled();
  });

  it('links the missing-profile CloudLab callout to Server setup in Settings', async () => {
    vi.mocked(api.getComputeProviders).mockResolvedValue({
      ...catalog,
      deployment_profiles: [],
    });
    render(<ComputeResources onHostsChanged={vi.fn()} />);
    const addServer = screen.getByRole('button', { name: 'Add server' });
    await waitFor(() => expect(addServer).toBeEnabled());
    fireEvent.click(addServer);
    const addDialog = screen.getByRole('dialog', { name: 'Add server' });
    fireEvent.click(within(addDialog).getByRole('radio', { name: /CloudLab/ }));
    expect(within(addDialog).getByRole('button', { name: 'Create server' })).toBeDisabled();
    expect(within(addDialog).getByRole('alert')).toHaveTextContent(
      'No server setup is configured. Configure it before this server can run sandboxes.',
    );
    expect(within(addDialog).getByRole('link', { name: 'Configure server setup' })).toHaveAttribute(
      'href',
      '/admin/settings?tab=compute#compute-setting-setup',
    );
    expect(api.createComputeServer).not.toHaveBeenCalled();
  });

  it('adds a server with the saved key alone, and sends the same request again after a failure', async () => {
    vi.mocked(api.createComputeServer)
      .mockRejectedValueOnce(new Error('Try again'))
      .mockResolvedValueOnce({ operation: operation() });
    const local = vi.spyOn(Storage.prototype, 'setItem');
    render(<ComputeResources onHostsChanged={vi.fn()} />);
    await waitFor(() => expect(screen.getByRole('button', { name: 'Add server' })).toBeEnabled());
    fireEvent.click(screen.getByRole('button', { name: 'Add server' }));
    const dialog = screen.getByRole('dialog', { name: 'Add server' });
    fireEvent.change(within(dialog).getByLabelText('Server name'), {
      target: { value: 'Pending new server' },
    });
    fireEvent.change(within(dialog).getByLabelText('Host address'), {
      target: { value: 'host.example' },
    });
    fireEvent.change(within(dialog).getByLabelText('Sandbox storage path'), {
      target: { value: '/mnt/user-data' },
    });
    // The one key Settings names; no key is chosen or typed here.
    expect(within(dialog).getByRole('region', { name: 'SSH key' })).toHaveTextContent('Lab key');
    expect(within(dialog).queryByLabelText('SSH private key')).not.toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Add server' }));
    await within(dialog).findByText('Try again');
    expect(within(dialog).getByLabelText('Server name')).toHaveValue('Pending new server');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Add server' }));
    await waitFor(() => expect(api.createComputeServer).toHaveBeenCalledTimes(2));
    expect(vi.mocked(api.createComputeServer).mock.calls[1][0]).toEqual(
      vi.mocked(api.createComputeServer).mock.calls[0][0],
    );
    expect(vi.mocked(api.createComputeServer).mock.calls[0][0]).not.toHaveProperty('connection_id');
    expect(api.saveComputeConnection).not.toHaveBeenCalled();
    expect(local).not.toHaveBeenCalled();
    local.mockRestore();
  });

  it('edits shared credentials from the selected server and stays in that server', async () => {
    vi.mocked(api.getComputeServers).mockResolvedValue({
      allocations: [allocation(), allocation({ id: 'second', name: 'Another server', nodes: [] })],
      hosts: [],
      active_host: null,
      observed_at: '2026-10-04T08:00:00Z',
    });
    vi.mocked(api.saveComputeConnection).mockResolvedValue({ connection: connections[1] });
    render(<ComputeResources onHostsChanged={vi.fn()} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Manage CloudLab experiment' }));
    const dialog = screen.getByRole('dialog', { name: 'CloudLab experiment' });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Access settings' }));
    fireEvent.click(within(dialog).getByRole('button', { name: 'Edit account' }));
    expect(within(dialog).getByText(/Used by 2 servers; changes apply to all/)).toBeInTheDocument();
    expect(within(dialog).getByLabelText('Portal API token')).toHaveValue('');
    fireEvent.change(within(dialog).getByLabelText('Portal API token'), {
      target: { value: 'rotated-token' },
    });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save changes' }));
    await within(dialog).findByText('Access settings saved.');
    expect(api.saveComputeConnection).toHaveBeenCalledWith(
      expect.objectContaining({ expected_revision: 1, secret: 'rotated-token' }),
      'cloudlab-account',
    );
    expect(within(dialog).queryByLabelText('Portal API token')).not.toBeInTheDocument();
    expect(screen.getAllByRole('dialog')).toHaveLength(1);
    expect(api.createComputeServer).not.toHaveBeenCalled();
  });

  it('treats a key-only SSH credential as valid only in its CloudLab server context', async () => {
    vi.mocked(api.getComputeConnections).mockResolvedValue({
      connections: [cloudLabSshKey, connections[1]],
    });
    vi.mocked(api.getComputeServers).mockResolvedValue({
      allocations: [allocation({ ssh_host_key_policy: 'registration' })],
      hosts: [],
      active_host: null,
      observed_at: '2026-10-04T08:00:00Z',
    });
    vi.mocked(api.saveComputeConnection).mockResolvedValue({
      connection: { ...cloudLabSshKey, name: 'Rotated key', revision: 2 },
    });
    render(<ComputeResources onHostsChanged={vi.fn()} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Manage CloudLab experiment' }));
    const dialog = screen.getByRole('dialog', { name: 'CloudLab experiment' });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Access settings' }));

    expect(
      within(dialog).getByText('This server registers its SSH host key at first boot.'),
    ).toBeInTheDocument();
    expect(
      within(dialog).queryByText('Validate this connection before deployment.'),
    ).not.toBeInTheDocument();
    expect(within(dialog).getAllByRole('button', { name: 'Check' })).toHaveLength(1);

    fireEvent.click(within(dialog).getByRole('button', { name: 'Edit SSH key' }));
    expect(within(dialog).getByLabelText('SSH private key')).toHaveValue('');
    expect(within(dialog).queryByLabelText('Verified host keys')).not.toBeInTheDocument();
    fireEvent.change(within(dialog).getByLabelText('Key name'), {
      target: { value: 'Rotated key' },
    });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save changes' }));
    await within(dialog).findByText('Access settings saved.');

    expect(api.saveComputeConnection).toHaveBeenCalledWith(
      expect.objectContaining({
        name: 'Rotated key',
        expected_revision: 1,
      }),
      'ssh-account',
    );
    expect(vi.mocked(api.saveComputeConnection).mock.calls[0][0]).not.toHaveProperty(
      'configuration',
    );
    expect(api.validateComputeConnection).not.toHaveBeenCalled();
  });

  it('keeps a key-only SSH credential strict when the allocation policy is unavailable', async () => {
    vi.mocked(api.getComputeConnections).mockResolvedValue({
      connections: [cloudLabSshKey, connections[1]],
    });

    render(<ComputeResources onHostsChanged={vi.fn()} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Manage CloudLab experiment' }));
    const dialog = screen.getByRole('dialog', { name: 'CloudLab experiment' });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Access settings' }));

    expect(
      within(dialog).getByText('Validate this connection before deployment.'),
    ).toBeInTheDocument();
    expect(within(dialog).getAllByRole('button', { name: 'Check' })).toHaveLength(2);

    fireEvent.click(within(dialog).getByRole('button', { name: 'Edit SSH key' }));

    expect(within(dialog).getByLabelText('Verified host keys')).toHaveValue('');
  });

  it('keeps old Host management independent when resource management is not configured', async () => {
    vi.mocked(api.getComputeProviders).mockResolvedValue({
      ...catalog,
      secret_store_configured: false,
    });
    render(<ComputeResources onHostsChanged={vi.fn()} />);
    await screen.findByText(/Set the compute credential encryption key/);
    expect(screen.getByRole('button', { name: 'Add server' })).toHaveAttribute('aria-disabled');
    expect(screen.getByRole('button', { name: 'Manage CloudLab experiment' })).toBeEnabled();
  });

  it('removes sensitive management forms when authorization is revoked', async () => {
    vi.mocked(api.getComputeConnections).mockRejectedValue(
      new APIError('FORBIDDEN', 'Forbidden', 403),
    );
    render(<ComputeResources onHostsChanged={vi.fn()} />);
    expect(await screen.findByRole('alert')).toHaveTextContent('access was revoked');
    expect(screen.queryByRole('button', { name: 'Add server' })).not.toBeInTheDocument();
  });
});
