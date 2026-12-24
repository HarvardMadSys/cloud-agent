// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import * as api from '@/lib/api/compute';
import type { ComputeAllocation } from '@/lib/api/compute';
import { APIError } from '@/lib/utils/errors';
import { allocationFields, nodeAddress, renewalPolicy } from '@/test/compute';
import { expectReady } from '@/test/heldRequest';

import RemoveComputeServer from './RemoveComputeServer';

vi.mock('@/lib/api/compute', () => ({ removeComputeServer: vi.fn() }));
vi.mock('@/lib/api/admin', () => ({ forgetAgentRunnerHost: vi.fn() }));

const RELEASE_FIRST = new APIError(
  'resource_release_required',
  "Release cloud resources or disable attached hosts before removing this server's records.",
  409,
);

function server(over: Partial<ComputeAllocation> = {}): ComputeAllocation {
  return {
    ...allocationFields,
    id: 'resource-a',
    name: 'experiment',
    provider_id: 'cloudlab',
    connection_id: 'cloudlab-account',
    state: 'ready',
    external_id: 'experiment-a',
    expires_at: null,
    observed_at: null,
    revision: 3,
    allowed_actions: ['retire', 'remove'],
    blocked_reasons: [],
    nodes: [],
    policy: renewalPolicy(),
    ...over,
  };
}

function renderRemoval(allocation = server()) {
  const callbacks = { onRemoved: vi.fn(), onPartialRemoval: vi.fn(), onCancel: vi.fn() };
  render(<RemoveComputeServer name={allocation.name} allocation={allocation} {...callbacks} />);
  return callbacks;
}

/** Type the server's name where `scope` asks for it. */
function typeName(scope: HTMLElement, name = 'experiment') {
  fireEvent.change(within(scope).getByLabelText('Type the server name to confirm'), {
    target: { value: name },
  });
}

async function removeRefused(error: APIError) {
  vi.mocked(api.removeComputeServer).mockRejectedValueOnce(error);
  fireEvent.click(screen.getByRole('checkbox', { name: /I confirm permanent removal/ }));
  typeName(screen.getByRole('group', { name: 'Remove server' }));
  fireEvent.click(screen.getByRole('button', { name: 'Permanently remove server' }));
  expect(await screen.findByRole('alert')).toHaveTextContent(error.message);
}

function forceRemoval(statement = 'I confirm this server’s machine is gone.') {
  fireEvent.click(screen.getByRole('checkbox', { name: statement }));
  typeName(screen.getByRole('region', { name: 'Force removal' }));
  fireEvent.click(screen.getByRole('button', { name: 'Force remove server' }));
}

beforeEach(() => {
  vi.resetAllMocks();
});

afterEach(cleanup);

describe('permanent removal', () => {
  it('waits for the box and the server name typed out before it sends anything', async () => {
    const callbacks = renderRemoval();
    const removal = screen.getByRole('group', { name: 'Remove server' });
    const remove = within(removal).getByRole('button', { name: 'Permanently remove server' });
    expect(remove).toHaveClass('ui-button-danger');
    expect(removal).toHaveTextContent('The removed records cannot be recovered.');
    typeName(removal);
    // The name alone is not enough: the box stays as it was.
    expect(remove).toBeDisabled();
    fireEvent.click(screen.getByRole('checkbox', { name: /I confirm permanent removal/ }));
    typeName(removal, 'experimen');
    expect(remove).toBeDisabled();
    fireEvent.click(remove);
    expect(api.removeComputeServer).not.toHaveBeenCalled();
    vi.mocked(api.removeComputeServer).mockResolvedValueOnce({ removed: true });
    typeName(removal);
    expectReady(remove);
    fireEvent.click(remove);
    await vi.waitFor(() => expect(callbacks.onRemoved).toHaveBeenCalledOnce());
    expect(api.removeComputeServer).toHaveBeenCalledExactlyOnceWith('resource-a', 3);
  });
});

describe('force removal', () => {
  it('is offered once a release a gone machine never finishes holds the removal', async () => {
    const callbacks = renderRemoval();
    expect(screen.queryByRole('region', { name: 'Force removal' })).not.toBeInTheDocument();

    await removeRefused(RELEASE_FIRST);

    expect(screen.getByRole('region', { name: 'Force removal' })).toHaveTextContent(
      'removes its records without asking the provider. Nothing is released there',
    );
    expect(screen.getByRole('button', { name: 'Force remove server' })).toBeDisabled();
    // Its loss is said, and the box alone does not enable it.
    expect(screen.getByRole('region', { name: 'Force removal' })).toHaveTextContent(
      'Sandboxes kept only on this machine are lost and cannot be recovered.',
    );
    fireEvent.click(
      screen.getByRole('checkbox', { name: 'I confirm this server’s machine is gone.' }),
    );
    expect(screen.getByRole('button', { name: 'Force remove server' })).toBeDisabled();
    fireEvent.click(
      screen.getByRole('checkbox', { name: 'I confirm this server’s machine is gone.' }),
    );
    vi.mocked(api.removeComputeServer).mockResolvedValueOnce({ removed: true });
    forceRemoval();

    await vi.waitFor(() => expect(callbacks.onRemoved).toHaveBeenCalledOnce());
    expect(api.removeComputeServer).toHaveBeenLastCalledWith('resource-a', 3, { force: true });
    expect(callbacks.onPartialRemoval).not.toHaveBeenCalled();
  });

  it('is not offered for a refusal it cannot settle, or for a server that already ended', async () => {
    renderRemoval();
    await removeRefused(
      new APIError('placement_pinned', 'Choose another default location for new sandboxes first.'),
    );
    expect(screen.queryByRole('region', { name: 'Force removal' })).not.toBeInTheDocument();
    cleanup();

    renderRemoval(server({ state: 'terminated' }));
    await removeRefused(
      new APIError(
        'retained_groups_present',
        "Delete the server's retained sandboxes and wait for cleanup before removal.",
      ),
    );
    expect(screen.queryByRole('region', { name: 'Force removal' })).not.toBeInTheDocument();
  });

  // Any state but `absent` leaves open whether the provider made a machine and its answer was lost.
  it.each([
    [
      'never created',
      'absent',
      /No machine was created.*A public IP address or a lease may stay allocated/,
      'I will check the provider for a public IP address or a lease left there.',
    ],
    [
      'without an answer to its creation',
      'unknown',
      /may have created one, which runs and is billed.*A machine, a public IP address or a lease may stay/,
      'I will look for this machine at the provider and delete what I find there.',
    ],
  ])(
    'says what may stay at the provider of a server %s',
    async (_, state, consequence, confirmation) => {
      const unresolved = new APIError(
        'external_operation_unresolved',
        'The external operation is unresolved; reconcile its result before continuing.',
        409,
      );
      const callbacks = renderRemoval(server({ state, external_id: null }));
      await removeRefused(unresolved);

      const region = screen.getByRole('region', { name: 'Force removal' });
      expect(region).toHaveTextContent(consequence);
      // It has no Host, so nothing on a machine can be lost.
      expect(region).not.toHaveTextContent('Sandboxes');
      vi.mocked(api.removeComputeServer).mockResolvedValueOnce({ removed: true });
      forceRemoval(confirmation);

      await vi.waitFor(() => expect(callbacks.onRemoved).toHaveBeenCalledOnce());
      expect(api.removeComputeServer).toHaveBeenLastCalledWith('resource-a', 3, { force: true });
    },
  );

  it.each([
    [
      'its Host ran',
      { nodes: [{ ...nodeAddress, id: 'node-a', name: 'node-a', hosts: ['host-a'] }] },
    ],
    ['it was attached', { provider_id: 'existing_ssh' }],
  ])('speaks of the machine without a provider resource when %s', async (_, over) => {
    renderRemoval(server({ state: 'unknown', external_id: null, ...over }));
    await removeRefused(RELEASE_FIRST);
    expect(screen.getByRole('region', { name: 'Force removal' })).toHaveTextContent(
      'Sandboxes kept only on this machine are lost and cannot be recovered.',
    );
  });

  it('is not offered for a server never created when something else holds its records', async () => {
    renderRemoval(server({ state: 'absent', external_id: null }));
    await removeRefused(new APIError('placement_pinned', 'Choose another default first.', 409));
    expect(screen.queryByRole('region', { name: 'Force removal' })).not.toBeInTheDocument();
  });

  it('refreshes the server it ended when its records were kept', async () => {
    const callbacks = renderRemoval();
    await removeRefused(RELEASE_FIRST);
    const kept =
      "The server is now recorded as gone, but its records were kept. Delete the server's retained sandboxes and wait for cleanup before removal.";
    vi.mocked(api.removeComputeServer).mockRejectedValueOnce(
      new APIError('server_ended_records_kept', kept, 409),
    );

    forceRemoval();

    expect(await screen.findByRole('alert')).toHaveTextContent(kept);
    expect(callbacks.onPartialRemoval).toHaveBeenCalledOnce();
    expect(callbacks.onRemoved).not.toHaveBeenCalled();
    expect(screen.queryByRole('region', { name: 'Force removal' })).not.toBeInTheDocument();
  });

  it('stays on offer when the machine still reports, and says so', async () => {
    const callbacks = renderRemoval();
    await removeRefused(RELEASE_FIRST);
    const reporting =
      'A Host on this server reported in the last 10 minutes, so its machine is not gone. Release the server instead, or stop its host agent and try again later.';
    vi.mocked(api.removeComputeServer).mockRejectedValueOnce(
      new APIError('host_still_reporting', reporting, 409),
    );

    forceRemoval();

    expect(await screen.findByRole('alert')).toHaveTextContent(reporting);
    expect(callbacks.onPartialRemoval).not.toHaveBeenCalled();
    expect(screen.getByRole('region', { name: 'Force removal' })).toBeInTheDocument();
  });
});
