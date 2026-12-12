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
import { renewalPolicy } from '@/test/compute';

import ComputeResources from './ComputeResources';
import SavedConnections from './SavedConnections';

vi.mock('@/lib/api/compute', () => ({
  getComputeProviders: vi.fn(),
  getComputeOperations: vi.fn(),
  getComputeConnections: vi.fn(),
  getComputeServers: vi.fn(),
  getCloudLabAutoscaling: vi.fn(),
  getComputeAutomaticSetup: vi.fn(),
  removeComputeConnection: vi.fn(),
}));

const IN_USE =
  'A server or CloudLab autoscaling still uses this account; remove the server, or choose another account for autoscaling, first.';

const catalog: ComputeCatalog = {
  secret_store_configured: true,
  deployment_profiles: [],
  providers: [
    {
      id: 'existing_ssh',
      label: 'Existing SSH server',
      modes: ['attach'],
      capabilities: {},
      fields: [],
      connection_fields: [],
    },
    {
      id: 'cloudlab',
      label: 'CloudLab',
      modes: ['provision'],
      capabilities: {},
      fields: [],
      connection_fields: [],
    },
  ],
};

function connection(id: string, name: string, provider_id = 'existing_ssh'): ComputeConnection {
  return {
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
  const policy: Pick<CloudLabAutoscalingPolicy, 'connection_id' | 'ssh_connection_id'> = {
    connection_id: 'lab-account',
    ssh_connection_id: 'control-key',
  };
  vi.mocked(api.getCloudLabAutoscaling).mockResolvedValue({
    policy,
  } as CloudLabAutoscalingSnapshot);
  vi.mocked(api.getComputeAutomaticSetup).mockResolvedValue({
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

async function openList(onRemoved = vi.fn()) {
  render(<SavedConnections catalog={catalog} onRemoved={onRemoved} />);
  fireEvent.click(screen.getByRole('button', { name: 'Accounts & SSH keys' }));
  await screen.findByText('spare key');
  return onRemoved;
}

function confirmRemoval(name: string) {
  fireEvent.click(screen.getByRole('button', { name: `Remove ${name}` }));
  const group = screen.getByRole('group', { name: `Remove ${name}?` });
  const yes = within(group).getByRole('button', { name: 'Yes, remove' });
  yes.focus();
  fireEvent.click(yes);
}

describe('SavedConnections', () => {
  it('lists every saved account and SSH key, with Remove only for one nothing uses', async () => {
    await openList();

    const rows = within(screen.getByRole('list')).getAllByRole('listitem');
    expect(rows.map((row) => within(row).queryByRole('button') !== null)).toEqual([
      true,
      false,
      true,
      false,
      false,
      true,
    ]);
    expect(rows[0]).toHaveTextContent('SSH key');
    expect(rows[1]).toHaveTextContent('Used by web-1 and web-2.');
    expect(rows[3]).toHaveTextContent('CloudLab account');
    expect(rows[3]).toHaveTextContent('Used by web-2 and CloudLab auto-scaling.');
    expect(rows[4]).toHaveTextContent('Used by CloudLab auto-scaling and Server setup.');
  });

  it('asks before removing, and Cancel sends nothing and returns to Remove', async () => {
    await openList();

    const remove = screen.getByRole('button', { name: 'Remove spare key' });
    remove.focus();
    fireEvent.click(remove);
    expect(remove).toHaveAttribute('aria-expanded', 'true');
    const group = screen.getByRole('group', { name: 'Remove spare key?' });
    expect(group).toHaveTextContent(
      'Remove spare key? Its saved credential is deleted. This cannot be undone.',
    );
    const cancel = within(group).getByRole('button', { name: 'Cancel' });
    cancel.focus();
    fireEvent.click(cancel);

    expect(screen.queryByRole('group')).not.toBeInTheDocument();
    await waitFor(() => expect(remove).toHaveFocus());
    expect(api.removeComputeConnection).not.toHaveBeenCalled();
  });

  it('moves focus to the next Remove once one is removed, else the one before, else the heading', async () => {
    vi.mocked(api.removeComputeConnection).mockResolvedValue({ removed: true });
    const onRemoved = await openList();

    confirmRemoval('spare key');
    await waitFor(() => expect(screen.queryByText('spare key')).not.toBeInTheDocument());
    expect(api.removeComputeConnection).toHaveBeenCalledWith('spare-key', 4);
    expect(onRemoved).toHaveBeenCalledOnce();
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
    expect(onRemoved).toHaveBeenCalledTimes(3);
  });

  it('keeps focus on Yes, remove while it is sent, and shows a refusal plainly', async () => {
    let refuse: (error: unknown) => void = () => {};
    vi.mocked(api.removeComputeConnection).mockReturnValueOnce(
      new Promise((_, reject) => {
        refuse = reject;
      }),
    );
    const onRemoved = await openList();

    confirmRemoval('spare key');
    const sending = screen.getByRole('button', { name: 'Removing…' });
    expect(sending).toHaveFocus();
    expect(sending).toHaveAttribute('aria-disabled', 'true');
    fireEvent.click(sending);
    fireEvent.click(screen.getByRole('button', { name: 'Remove old key' }));
    expect(api.removeComputeConnection).toHaveBeenCalledOnce();
    expect(screen.queryByRole('group', { name: 'Remove old key?' })).not.toBeInTheDocument();

    await act(async () => refuse(new APIError('connection_in_use', IN_USE, 409)));

    expect(await screen.findByRole('alert')).toHaveTextContent(IN_USE);
    expect(screen.getByRole('button', { name: 'Remove spare key' })).toBeInTheDocument();
    const again = screen.getByRole('button', { name: 'Yes, remove' });
    expect(again).toHaveFocus();
    expect(again).toHaveAttribute('aria-disabled', 'false');
    expect(onRemoved).not.toHaveBeenCalled();
  });
});

describe('ComputeResources', () => {
  it('lists saved accounts and SSH keys from the toolbar, and reads them again after a removal', async () => {
    vi.mocked(api.removeComputeConnection).mockResolvedValue({ removed: true });
    render(<ComputeResources onHostsChanged={vi.fn()} />);
    await waitFor(() => expect(api.getComputeConnections).toHaveBeenCalledOnce());

    fireEvent.click(
      within(screen.getByRole('region', { name: 'Servers' })).getByRole('button', {
        name: 'Accounts & SSH keys',
      }),
    );
    await screen.findByText('spare key');
    const reads = vi.mocked(api.getComputeConnections).mock.calls.length;
    confirmRemoval('spare key');

    await waitFor(() => expect(api.getComputeConnections).toHaveBeenCalledTimes(reads + 1));
    expect(api.removeComputeConnection).toHaveBeenCalledWith('spare-key', 4);
  });
});
