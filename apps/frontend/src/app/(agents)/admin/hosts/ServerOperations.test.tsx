// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import * as api from '@/lib/api/compute';
import type { ComputeAllocation, ComputeOperation } from '@/lib/api/compute';
import { allocationFields, nodeAddress, operationFields, renewalPolicy } from '@/test/compute';
import { expectReady, expectWaiting, press } from '@/test/heldRequest';
import { inTimeZone } from '@/test/timeZone';

import { ServerActivity, SetupNeedsAttention } from './ServerOperations';

vi.mock('@/lib/api/compute', () => ({ actOnComputeOperation: vi.fn() }));

const dataPresent = {
  code: 'daemon_data_present',
  message: 'Docker or containerd already keeps data in /var/lib/docker or /var/lib/containerd.',
};

const server: ComputeAllocation = {
  ...allocationFields,
  id: 'pot',
  name: 'pot',
  provider_id: 'existing_ssh',
  state: 'ready',
  external_id: 'pot',
  expires_at: null,
  observed_at: null,
  policy: renewalPolicy(),
  revision: 1,
  sandbox_storage_path: '/home/agent/cloud-agent',
  allowed_actions: [],
  blocked_reasons: [],
  nodes: [],
};

function setup(overrides: Partial<ComputeOperation> = {}): ComputeOperation {
  return {
    ...operationFields,
    id: 'setup-1',
    request_id: 'request-1',
    kind: 'acquire',
    allocation_id: 'pot',
    state: 'blocked',
    step: 'deploying',
    message: 'Host deployment needs attention.',
    created_at: '2026-12-09T01:03:28Z',
    updated_at: '2026-12-09T02:32:00Z',
    allowed_actions: ['retry'],
    blocked_reasons: [dataPresent],
    ...overrides,
  };
}

/** A server as it comes with the operation that sets it up. */
function settingUp(
  operation: ComputeOperation,
  overrides: Partial<ComputeAllocation> = {},
): ComputeAllocation {
  const { id, kind, state, message, allowed_actions, blocked_reasons } = operation;
  const can_retry = allowed_actions.includes('retry');
  return {
    ...server,
    creation: { id, kind: kind as 'acquire', state, message, blocked_reasons, can_retry },
    ...overrides,
  };
}

/** The notice of a server, beside the operations that were read, which has its own by default. */
function renderNotice(
  operation: ComputeOperation,
  overrides: Partial<ComputeAllocation> = {},
  operations: ComputeOperation[] = [operation],
  operationsRead: 'waiting' | 'failed' | 'read' = operations.length ? 'read' : 'waiting',
) {
  const onOperation = vi.fn();
  const onShowOperation = vi.fn();
  const element = (shown: ComputeAllocation, current: ComputeOperation[]) => (
    <SetupNeedsAttention
      allocation={shown}
      inventory={{ operations: current, operationsRead }}
      onOperation={onOperation}
      onShowOperation={onShowOperation}
    />
  );
  const { rerender, unmount } = render(element(settingUp(operation, overrides), operations));
  // ComputeResources renders the notice in one place for whichever server is open.
  const openOther = () => {
    const other = setup({ id: 'setup-2', allocation_id: 'other' });
    rerender(element(settingUp(other, { id: 'other', name: 'other' }), [other]));
  };
  return { onOperation, onShowOperation, openOther, unmount };
}

const notice = () => screen.queryByRole('region', { name: 'Setup needs attention' });

describe('SetupNeedsAttention', () => {
  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it('shows why setup stopped with the commands, and retries it from the Overview', async () => {
    const retried = setup({ state: 'pending', allowed_actions: [], blocked_reasons: [] });
    vi.mocked(api.actOnComputeOperation).mockResolvedValue({ operation: retried });
    const { onOperation } = renderNotice(setup());
    expect(notice()).toHaveTextContent(dataPresent.message);
    // They stop Docker, so they act only where this server's storage is mounted.
    expect(notice()).toHaveTextContent(
      'if sudo mountpoint -q /home/agent/cloud-agent; then sudo systemctl stop docker.socket docker containerd',
    );
    // A store an earlier setup left mounted is unmounted first; a link is not followed.
    expect(notice()).toHaveTextContent(
      'if [ ! -L "$store" ] && mountpoint -q "$store"; then sudo umount "$store"; fi',
    );
    // Both places the data can be, moved aside for the administrator to remove,
    // never deleted, and skipped when absent so the commands can run again.
    expect(notice()).toHaveTextContent(
      'for store in /var/lib/docker /var/lib/containerd /home/agent/cloud-agent/docker /home/agent/cloud-agent/containerd; do',
    );
    expect(notice()).toHaveTextContent(
      'if sudo test -e "$store"; then sudo mv "$store" "$store.old-$(date +%Y%m%d%H%M%S)"; fi',
    );
    expect(notice()).not.toHaveTextContent(/\brm\b/);
    press(screen.getByRole('button', { name: 'Retry setup' }));
    expectWaiting(
      screen.getByRole('button', { name: 'Retrying setup…' }),
      api.actOnComputeOperation,
    );
    await waitFor(() => expect(onOperation).toHaveBeenCalledWith(retried));
    expect(api.actOnComputeOperation).toHaveBeenCalledWith('setup-1', 'retry');
  });

  it('fills in the storage path of this server for a folder that is not a mount', () => {
    renderNotice(
      setup({
        blocked_reasons: [{ code: 'data_mount_unavailable', message: 'Not a mount.' }],
      }),
    );
    expect(notice()).toHaveTextContent(
      "echo '/home/agent/cloud-agent /home/agent/cloud-agent none bind 0 0' | sudo tee -a /etc/fstab",
    );
  });

  it.each<[string, ComputeAllocation['nodes'], string]>([
    [
      'the address setup signs in to',
      [{ ...nodeAddress, id: 'node-1', name: 'pot', hosts: [], address: '192.0.2.10' }],
      '192.0.2.10',
    ],
    ['the server, before it has a node', [], 'the server'],
  ])('names %s as the machine to run the commands on', (_, nodes, machine) => {
    renderNotice(setup(), { nodes });
    expect(notice()).toHaveTextContent(
      `Run on ${machine}, as an account that can already use sudo. The commands stop Docker and containerd there:`,
    );
    // Pasted into a terminal on any other machine, they change nothing.
    expect(notice()).toHaveTextContent(
      `else echo 'Nothing changed: /home/agent/cloud-agent is not mounted on this machine. Run this on ${machine}.' fi`,
    );
  });

  it('shows a placeholder for a server without a storage path of its own', () => {
    renderNotice(setup(), { sandbox_storage_path: null });
    expect(notice()).toHaveTextContent('/var/lib/containerd <path>/docker <path>/containerd; do');
  });

  it('does not carry a retry still running for one server over to the next', () => {
    vi.mocked(api.actOnComputeOperation).mockReturnValue(new Promise<never>(() => {}));
    const { openOther } = renderNotice(setup());
    press(screen.getByRole('button', { name: 'Retry setup' }));
    expectWaiting(screen.getByRole('button', { name: 'Retrying setup…' }));
    openOther();
    expect(screen.getByRole('button', { name: 'Retry setup' })).toHaveAttribute(
      'aria-disabled',
      'false',
    );
  });

  it.each<[string, ComputeAllocation['nodes'], string]>([
    [
      'the user setup signs in as',
      [{ ...nodeAddress, id: 'node-1', name: 'pot', hosts: [], username: 'agent' }],
      'agent',
    ],
    ['a placeholder before the server has a node', [], '<user>'],
  ])('fills in %s for sudo', (_, nodes, user) => {
    renderNotice(setup({ blocked_reasons: [{ code: 'privileged_deploy', message: 'No sudo.' }] }), {
      nodes,
    });
    expect(notice()).toHaveTextContent(`echo '${user} ALL=(ALL) NOPASSWD:ALL' > "$rule"`);
  });

  it('says nothing once a retry goes on, which the operations tell first', () => {
    const goesOn = setup({ state: 'pending', allowed_actions: [], blocked_reasons: [] });
    renderNotice(setup(), {}, [goesOn]);
    expect(notice()).not.toBeInTheDocument();
  });

  it.each<[string, Partial<ComputeAllocation>]>([
    ['a server that has been set up', { creation: null }],
    ['one that still is', settingUp(setup({ state: 'running' }))],
  ])('says nothing for %s', (_, overrides) => {
    renderNotice(setup(), overrides, []);
    expect(notice()).not.toBeInTheDocument();
  });

  it('says nothing of a retry once a release is asked for', () => {
    const release = setup({ id: 'release-1', kind: 'retire', state: 'pending' });
    renderNotice(setup(), {}, [release, setup()]);
    expect(notice()).not.toBeInTheDocument();
    cleanup();
    // One that stopped has not taken the server away.
    renderNotice(setup(), {}, [{ ...release, state: 'blocked' }, setup()]);
    expect(notice()).toBeInTheDocument();
  });

  it('leads to the list of operations where its own could not be read', () => {
    renderNotice(setup(), {}, [], 'failed');
    expect(screen.queryByRole('button', { name: 'Show the operation' })).toBeNull();
    expect(screen.getByRole('link', { name: 'Show the operations' })).toHaveAttribute(
      'href',
      '/admin/servers/pot/history',
    );
  });

  it('says it all before the operations are read, and only links to its own after that', () => {
    const machine = { nodes: [{ ...nodeAddress, id: 'node-1', name: 'pot', hosts: [] }] };
    const { unmount } = renderNotice(setup(), machine, []);
    const before = notice()!.textContent;
    expect(before).toContain('Setup stopped. Fix the server, then retry the setup.');
    expect(before).toContain(dataPresent.message);
    expect(screen.getByRole('button', { name: 'Show the operation' })).toHaveClass('invisible');
    unmount();
    renderNotice(setup(), machine);
    // The link had its place, so that nothing below the notice moves.
    expect(notice()!.textContent).toBe(before);
    expect(screen.getByRole('button', { name: 'Show the operation' })).not.toHaveClass('invisible');
  });

  it('keeps the notice and says why when the retry is refused, without carrying it over to the next server', async () => {
    vi.mocked(api.actOnComputeOperation).mockRejectedValue(
      new Error('All configured server setups are in use.'),
    );
    const { onOperation, openOther } = renderNotice(setup());
    fireEvent.click(screen.getByRole('button', { name: 'Retry setup' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'All configured server setups are in use.',
    );
    expect(onOperation).not.toHaveBeenCalled();
    expectReady(screen.getByRole('button', { name: 'Retry setup' }));
    openOther();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  const noServer: Partial<ComputeOperation> = { state: 'failed', blocked_reasons: [] };

  it('says why, and what can be done, where there is no server to fix', async () => {
    const retried = setup({ state: 'pending', allowed_actions: [] });
    vi.mocked(api.actOnComputeOperation).mockResolvedValue({ operation: retried });
    const message = 'The provider has no free machine of this kind.';
    const { onOperation } = renderNotice(setup({ ...noServer, message }), {}, []);
    expect(notice()).toHaveTextContent('Setup stopped. Retry the setup, or remove the server.');
    expect(notice()).toHaveTextContent(message);
    fireEvent.click(screen.getByRole('button', { name: 'Retry setup' }));
    await waitFor(() => expect(onOperation).toHaveBeenCalledWith(retried));
    expect(api.actOnComputeOperation).toHaveBeenCalledWith('setup-1', 'retry');
  });

  it('leads to the operation where a machine may be rented already', () => {
    const { onShowOperation } = renderNotice(setup({ ...noServer, state: 'unknown' }));
    expect(notice()).toHaveTextContent(
      'Setup unconfirmed. A machine may exist at the provider: look at the operation before you remove the server.',
    );
    // It looks for that machine before it asks for another.
    expect(screen.getByRole('button', { name: 'Retry setup' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Show the operation' }));
    expect(onShowOperation).toHaveBeenCalledWith('setup-1');
  });

  it('offers no retry where the control plane refuses one', () => {
    renderNotice(setup({ ...noServer, allowed_actions: [] }));
    expect(notice()).toHaveTextContent('Setup stopped. Remove the server.');
    expect(screen.queryByRole('button', { name: 'Retry setup' })).toBeNull();
  });

  it('opens the operation for its details', () => {
    const { onShowOperation } = renderNotice(setup());
    fireEvent.click(screen.getByRole('button', { name: 'Show the operation' }));
    expect(onShowOperation).toHaveBeenCalledWith('setup-1');
  });
});

describe('ServerActivity', () => {
  afterEach(cleanup);
  // The time is local, with the zone named; these tests view it from New York.
  inTimeZone('America/New_York');

  it("lists only this server's operations and opens the one chosen", () => {
    const onOpen = vi.fn();
    render(
      <ServerActivity
        read="read"
        allocation={server}
        operations={[
          setup(),
          setup({ id: 'elsewhere', allocation_id: 'other', message: 'Another server.' }),
        ]}
        onOpen={onOpen}
      />,
    );
    expect(screen.queryByText('Another server.')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /Add pot.*Stopped/ }));
    expect(onOpen).toHaveBeenCalledWith('setup-1');
  });

  it('says when each operation last changed (#1721)', () => {
    render(
      <ServerActivity read="read" allocation={server} operations={[setup()]} onOpen={vi.fn()} />,
    );
    const time = screen.getByRole('button', { name: /Add pot/ }).querySelector('time');
    expect(time).toHaveAttribute('dateTime', '2026-12-09T02:32:00Z');
    expect(time).toHaveTextContent(/^Stopped /);
    expect(time).toHaveAttribute(
      'title',
      'Dec 8, 2026, 9:32:00 PM EST\nDec 9, 2026, 2:32:00 AM UTC',
    );
  });

  it('says when the server has no operations', () => {
    render(<ServerActivity read="read" allocation={server} operations={[]} onOpen={vi.fn()} />);
    expect(screen.getByText('No operations for this server.')).toBeInTheDocument();
  });
});
