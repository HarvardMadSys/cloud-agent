// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import * as api from '@/lib/api/compute';
import type { ComputeAllocation } from '@/lib/api/compute';
import { APIError } from '@/lib/utils/errors';
import {
  allocationFields,
  nodeAddress,
  passingCheck,
  renewalPolicy,
  serverHost,
} from '@/test/compute';

import ComputeResources from './ComputeResources';
import { catalog, connections, operation } from './computeTestFixtures';

// These read the table; ServerDials.test.tsx reads the dials.
vi.mock('./serversView', () => ({ useServersAsTable: () => [true, () => undefined] }));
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

vi.mock('@/components/providers', () => ({
  useAuth: () => ({ state: { user: { id: 'admin' } } }),
}));
vi.mock('@/lib/api/admin', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/admin')>()),
  listAdminAuditLog: async () => ({ entries: [], next_before: null }),
}));
vi.mock('./CloudLabAutoscaling', () => ({
  default: () => <p>CloudLab auto-scaling controls</p>,
}));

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
    fireEvent.click(await screen.findByRole('button', { name: 'Operations' }));
    expect(screen.getByText('Nothing is under way.')).toBeInTheDocument();
    expect(screen.getAllByText('Check the server, CloudLab experiment')).toHaveLength(1);
    expect(screen.getByText('Create CloudLab experiment')).toBeInTheDocument();
    expect(screen.getByText('Done')).toBeInTheDocument();
  });

  it('keeps failed operations with recovery actions among those under way', async () => {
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
    fireEvent.click(await screen.findByRole('button', { name: /Operations.*1 open/ }));

    const open = within(screen.getByRole('region', { name: 'Under way' }));
    expect(open.getByText('CloudLab had no matching capacity')).toBeInTheDocument();
    expect(open.getByRole('button', { name: 'Try again' })).toHaveAccessibleDescription(
      'Create CloudLab experiment',
    );
  });

  it('keeps settled operations with nothing to do among the finished', async () => {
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
    fireEvent.click(await screen.findByRole('button', { name: 'Operations' }));
    expect(screen.getByText('Nothing is under way.')).toBeInTheDocument();
    const dialog = await screen.findByRole('region', { name: 'Finished' });
    expect(within(dialog).getByText('Unknown')).toBeInTheDocument();
    expect(within(dialog).getByText('External result is being reconciled')).toBeInTheDocument();
    expect(within(dialog).queryByRole('button', { name: 'Try again' })).not.toBeInTheDocument();
    expect(within(dialog).queryByRole('button', { name: 'Cancel' })).not.toBeInTheDocument();
  });

  it('offers explicit reconciliation for an unknown acquisition without creating a resource', async () => {
    vi.mocked(api.getComputeOperations).mockResolvedValue({
      operations: [operation({ state: 'unknown', allowed_actions: ['resolve'] })],
    });
    vi.mocked(api.resolveComputeOperation).mockResolvedValue({
      operation: operation({ state: 'pending' }),
    });
    render(<ComputeResources onHostsChanged={vi.fn()} />);
    fireEvent.click(await screen.findByRole('button', { name: /Operations.*1 open/ }));
    fireEvent.click(
      await screen.findByText('Use this experiment', { selector: 'summary, summary *' }),
    );
    fireEvent.change(await screen.findByLabelText('Experiment UUID'), {
      target: { value: 'confirmed-experiment-id' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Use this experiment' }));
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
    fireEvent.click(await screen.findByRole('button', { name: /Operations.*1 open/ }));
    const dialog = await screen.findByRole('dialog', { name: 'Operations' });
    fireEvent.click(within(dialog).getByText('Nothing was created'));
    expect(within(dialog).getByText(/It is never tried again/)).toBeInTheDocument();
    const close = within(dialog).getByRole('button', { name: 'Close the request' });
    expect(close).toBeDisabled();
    fireEvent.click(close);
    expect(api.confirmComputeOperationAbsent).not.toHaveBeenCalled();

    fireEvent.click(
      within(dialog).getByRole('checkbox', { name: /it has no experiment for this request/ }),
    );
    fireEvent.click(close);
    await waitFor(() => expect(api.confirmComputeOperationAbsent).toHaveBeenCalledWith('op-a'));
    expect(await within(dialog).findByText('Cancelled')).toBeInTheDocument();
    expect(
      within(dialog).queryByRole('button', { name: 'Close the request' }),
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
    fireEvent.click(await screen.findByRole('button', { name: /^Removed/ }));
    const row = screen.getByRole('listitem');
    expect(row).toHaveTextContent('Lost request CloudLabNever started');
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

    fireEvent.click(screen.getByRole('button', { name: 'Removed 2' }));
    const [released, absent] = within(
      screen.getByRole('dialog', { name: 'Removed servers' }),
    ).getAllByRole('listitem');
    expect(released).toHaveTextContent('Released CloudLab CloudLabLease ended');
    expect(absent).toHaveTextContent('Absent CloudLab CloudLabDisconnected');
    expect(screen.queryByText(staleObservation.message)).not.toBeInTheDocument();
    expect(screen.queryByText('Deadline passed')).not.toBeInTheDocument();
  });

  it('describes an empty active inventory and lists released servers on request', async () => {
    vi.mocked(api.getComputeServers).mockResolvedValue({
      allocations: [
        allocation({
          name: 'Released server',
          state: 'terminated',
          revision: 6,
          allowed_actions: [],
        }),
      ],
      hosts: [],
      active_host: null,
      observed_at: '2026-10-04T08:00:00Z',
    });
    render(<ComputeResources onHostsChanged={vi.fn()} />);
    expect(await screen.findByText('No servers in use.')).toBeInTheDocument();
    expect(screen.queryByText('Add your first server to run sandboxes.')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Removed 1' }));
    expect(screen.getByRole('link', { name: 'Released server' })).toHaveAttribute(
      'href',
      '/admin/servers/resource-a',
    );
    // Forgetting names the record as it was read, so that one changed since is left alone.
    vi.mocked(api.removeComputeServer).mockResolvedValue({ removed: true });
    fireEvent.click(screen.getByRole('button', { name: 'Forget' }));
    const question = screen.getByRole('dialog', { name: 'Forget Released server?' });
    fireEvent.click(within(question).getByRole('button', { name: 'Forget' }));
    await waitFor(() =>
      expect(api.removeComputeServer).toHaveBeenCalledExactlyOnceWith('resource-a', 6),
    );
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

  it('lists all enrollments of one machine as one server, by the one its page acts on', async () => {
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
    expect(within(row).getByRole('link', { name: 'Team server' })).toHaveAttribute(
      'href',
      '/admin/servers/kata-host',
    );
  });

  it('lists the servers the pool names when the compute query fails', async () => {
    vi.mocked(api.getComputeServers).mockRejectedValue(new Error('Resource service unavailable'));
    render(
      <ComputeResources
        onHostsChanged={vi.fn()}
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
    expect(screen.getByRole('link', { name: 'Original server' })).toHaveAttribute(
      'href',
      '/admin/servers/old-host',
    );
  });

  it('keeps old Host management independent when resource management is not configured', async () => {
    vi.mocked(api.getComputeProviders).mockResolvedValue({
      ...catalog,
      secret_store_configured: false,
    });
    render(<ComputeResources onHostsChanged={vi.fn()} />);
    await screen.findByText(/Set the server credential key/);
    expect(screen.getByRole('button', { name: 'Add server' })).toHaveAttribute('aria-disabled');
    expect(screen.getByRole('link', { name: 'CloudLab experiment' })).toBeInTheDocument();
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
