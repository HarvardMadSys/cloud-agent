// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, onTestFinished, vi } from 'vitest';

import type { AgentRunnerHost } from '@/lib/api/admin';
import * as api from '@/lib/api/compute';
import { APIError } from '@/lib/utils/errors';
import { typeServerName } from '@/test/compute';
import { expectReady } from '@/test/heldRequest';

import { catalog, cloudLabSshKey, connections, operation } from '../../hosts/computeTestFixtures';
import { answerPool, host, managed, mocked, pool, resetCalls } from '../poolTestFixtures';
import { chooseAction, openServer, serverShown } from './serverPageTestFixtures';
import { answerSettings } from './serverSettingsTestFixtures';

const router = vi.hoisted(() => ({ push: vi.fn(), replace: vi.fn() }));
const toast = vi.hoisted(() => ({ success: vi.fn(), remove: vi.fn() }));
vi.mock('react-hot-toast', () => ({ default: toast }));
vi.mock('next/navigation', () => ({ useRouter: () => router }));
vi.mock('@/components/providers', async (original) => ({
  ...(await original<typeof import('@/components/providers')>()),
  useAuth: () => ({ state: { user: { id: 'admin' } } }),
}));
vi.mock('@/lib/api/adminSettings', () => ({
  getAgentAdminSettings: async () => ({ setup: { required: false, groups: [] } }),
}));
vi.mock('@/lib/api/admin', { spy: true });
vi.mock('@/lib/api/adminConfiguration', { spy: true });
vi.mock('@/lib/api/compute', { spy: true });

const NAME = 'CloudLab experiment';
const REMOVED = pool([host({ status: 'disabled' })]);

beforeEach(() => {
  resetCalls();
  for (const spy of [router.push, router.replace, toast.success]) spy.mockReset();
  for (const change of [
    api.saveComputeConnection,
    api.validateComputeConnection,
    api.createComputeServer,
    api.removeComputeServer,
    api.retireComputeAllocation,
  ])
    vi.mocked(change).mockReset().mockRejectedValue(new Error('This test answers no such request'));
  vi.mocked(api.getComputeProviders).mockResolvedValue(catalog);
  vi.mocked(api.getComputeConnections).mockResolvedValue({ connections });
  answerSettings({ hosts: [host() as unknown as AgentRunnerHost], allocations: [managed()] });
});
afterEach(cleanup);

/** Opens what removes a server, here one without a host at work. */
async function openRemove(name: string) {
  await chooseAction('Remove server');
  return within(screen.getByRole('dialog', { name: `Remove ${name}?` }));
}

const remove = (dialog: ReturnType<typeof within>) =>
  fireEvent.click(dialog.getByRole('button', { name: 'Remove' }));

describe('a managed server', () => {
  it('keeps a half-written lease change, and its own operations, from tab to tab', async () => {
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
    const { showTab } = openServer('resource-a');
    await serverShown(NAME);
    showTab('lease');
    fireEvent.change(await screen.findByLabelText('Reason given'), {
      target: { value: 'Keep this draft' },
    });
    showTab('overview');
    expect(screen.queryByRole('textbox', { name: 'Reason given' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Pause' })).toBeVisible();
    showTab('lease');
    expect(screen.getByRole('textbox', { name: 'Reason given' })).toHaveValue('Keep this draft');

    showTab('history');
    expect(screen.queryByText('Other server activity')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /Create .*Running/ }));
    const dialog = screen.getByRole('dialog', { name: /^Create / });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Close' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Create .*Running/ })).toBeVisible();
  });

  it('offers no placement and no lease for an SSH server without an agent', async () => {
    answerPool(pool([]), [
      managed({ provider_id: 'existing_ssh', allowed_actions: ['retire'], expires_at: null }),
    ]);
    openServer('resource-a');
    await serverShown(NAME);
    expect(screen.queryByRole('link', { name: 'Lease' })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Server actions' }));
    expect(
      screen.queryByRole('menuitem', { name: 'Start new sandboxes here' }),
    ).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('menuitem', { name: 'Release server' }));
    const dialog = within(screen.getByRole('dialog', { name: `Release ${NAME}?` }));
    expect(dialog.getByText('Cloud Agent stops using it.', { exact: false })).toBeInTheDocument();
  });

  it('says at the address of its Lease tab that it has no lease', async () => {
    answerPool(pool([]), [
      managed({ provider_id: 'existing_ssh', allowed_actions: ['retire'], expires_at: null }),
    ]);
    openServer('resource-a', 'lease');
    await serverShown(NAME);
    expect(screen.getByText('This server has no lease.')).toBeVisible();
    expect(screen.queryByLabelText('Lease', { selector: 'dl' })).not.toBeInTheDocument();
  });

  it('says on Settings that no agent reports, where the providers cannot be read either', async () => {
    vi.mocked(api.getComputeProviders).mockRejectedValue(new Error('Gateway down'));
    answerPool(pool([]), [managed()]);
    openServer('resource-a', 'settings');
    await serverShown(NAME);
    const said = screen.getAllByText('No agent reports from this server.');
    expect(said.filter((one) => !one.closest('[hidden]'))).toHaveLength(1);
  });

  it('says why a creation stopped that no list of operations has, and gives no other advice', async () => {
    answerPool(pool([]), [
      managed({
        name: 'Stopped server',
        state: 'unknown',
        external_id: null,
        nodes: [],
        management_mode: 'observe',
        creation: {
          id: 'op-0',
          kind: 'acquire',
          state: 'failed',
          message: 'The provider has no free machine of this kind.',
          blocked_reasons: [],
          can_retry: true,
        },
      }),
    ]);
    openServer('resource-a');
    await serverShown('Stopped server');
    const setup = screen.getByRole('region', { name: 'Setup needs attention' });
    expect(setup).toHaveTextContent('Setup stopped. Retry the setup, or remove the server.');
    expect(setup).toHaveTextContent('The provider has no free machine of this kind.');
    expect(screen.queryByText(/Agent not installed/)).toBeNull();
  });

  it('says so at its head too while the host written down for it has never reported', async () => {
    answerPool(pool([host({ status: 'enrolling', enrolled: false, last_heartbeat_at: null })]), [
      managed({
        creation: {
          id: 'op-0',
          kind: 'acquire',
          state: 'blocked',
          message: 'Host deployment needs attention.',
          blocked_reasons: [{ code: 'kvm', message: 'KVM is required for sandbox isolation.' }],
          can_retry: true,
        },
      }),
    ]);
    openServer('resource-a');
    await serverShown(NAME);
    expect(screen.getByRole('region', { name: 'Setup needs attention' })).toHaveTextContent(
      'Setup stopped. Fix the server, then retry the setup.KVM is required for sandbox isolation.',
    );
    expect(screen.getByText('Setup stopped')).toBeInTheDocument();
    expect(screen.queryByText(/enrolling/i)).toBeNull();
  });

  it.each(['settings', 'lease'] as const)(
    'says over its %s that its creation stopped, and not to install the agent',
    async (tab) => {
      answerPool(pool([]), [
        managed({
          nodes: [],
          management_mode: 'observe',
          creation: {
            id: 'op-0',
            kind: 'acquire',
            state: 'failed',
            message: 'The provider has no free machine of this kind.',
            blocked_reasons: [],
            can_retry: true,
          },
        }),
      ]);
      openServer('resource-a', tab);
      await serverShown(NAME);
      expect(screen.getByText('Setup stopped')).toBeVisible();
      expect(screen.queryByText(/Agent not installed/)).toBeNull();
    },
  );

  it('confirms permanent cleanup of a pending server, then leaves for the list', async () => {
    answerPool(pool([]), [
      managed({
        name: 'Pending server',
        state: 'unknown',
        external_id: null,
        nodes: [],
        allowed_actions: [],
      }),
    ]);
    vi.mocked(api.removeComputeServer).mockResolvedValue({ removed: true });
    openServer('resource-a');
    await serverShown('Pending server');
    expect(screen.getByText('Pending acquisition')).toBeInTheDocument();
    const dialog = await openRemove('Pending server');

    expect(dialog.getByText(/off the list with its settings and history/)).toHaveTextContent(
      'cannot be recovered. Conversations, run history and shared credentials stay.',
    );
    expect(dialog.getByRole('button', { name: 'Remove' })).toBeDisabled();
    expect(api.removeComputeServer).not.toHaveBeenCalled();
    typeServerName(screen.getByRole('dialog'), 'Pending server');
    remove(dialog);

    await waitFor(() => expect(api.removeComputeServer).toHaveBeenCalledWith('resource-a', 2));
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith('/admin/servers'));
    expect(toast.success).toHaveBeenCalledWith('Pending server removed');
    expect(api.retireComputeAllocation).not.toHaveBeenCalled();
  });

  it('keeps a blocked server and says inside the confirmation what comes first', async () => {
    answerPool(REMOVED, [managed()]);
    vi.mocked(api.removeComputeServer).mockRejectedValue(
      new APIError('resource_bound', 'Release this server before removing its records.', 409),
    );
    openServer('resource-a');
    const dialog = await openRemove(NAME);
    expect(dialog.getByText(/Release it to give them back/)).toBeInTheDocument();
    typeServerName(screen.getByRole('dialog'), NAME);
    remove(dialog);

    expect(await dialog.findByRole('alert')).toHaveTextContent(
      'Release this server before removing its records.',
    );
    expectReady(dialog.getByRole('button', { name: 'Remove' }));
    fireEvent.click(dialog.getByRole('button', { name: 'Cancel' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    await serverShown(NAME);
    expect(router.replace).not.toHaveBeenCalled();
    expect(api.retireComputeAllocation).not.toHaveBeenCalled();
  });

  it('offers removal alone once a server is released', async () => {
    answerPool(pool([]), [managed({ state: 'terminated', allowed_actions: [] })]);
    openServer('resource-a');
    await serverShown(NAME);
    expect(screen.getByText('Released')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Server actions' }));
    expect(screen.getAllByRole('menuitem').map((item) => item.textContent)).toEqual([
      'Remove server',
    ]);
  });

  it('offers a release and a removal of a running server', async () => {
    openServer('resource-a');
    await serverShown(NAME);
    fireEvent.click(screen.getByRole('button', { name: 'Server actions' }));
    expect(screen.getAllByRole('menuitem').map((item) => item.textContent)).toEqual([
      'Start new sandboxes here',
      'Release server',
      'Remove server',
    ]);
  });

  it('offers no way to be rid of a server while nobody knows what its hosts do', async () => {
    mocked.list.mockRejectedValue(new Error('Gateway down'));
    openServer('resource-a');
    await serverShown(NAME);
    expect(screen.getByText('Gateway down')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Server actions' })).not.toBeInTheDocument();
  });

  it('opens the history when an unresolved operation holds a removal', async () => {
    answerPool(REMOVED, [managed()]);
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
    const { showTab } = openServer('resource-a');
    const dialog = await openRemove(NAME);
    expect(dialog.queryByRole('button', { name: 'Open history' })).not.toBeInTheDocument();
    typeServerName(screen.getByRole('dialog'), NAME);
    remove(dialog);

    expect(await dialog.findByRole('alert')).toHaveTextContent('Settle it in History first.');
    expect(dialog.queryByRole('button', { name: 'Release server' })).not.toBeInTheDocument();
    fireEvent.click(dialog.getByRole('button', { name: 'Open history' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(router.push).toHaveBeenCalledWith('/admin/servers/resource-a/history');
    showTab('history');
    expect(screen.getByRole('button', { name: /Create .*Unknown/ })).toBeInTheDocument();
  });

  it('leads a removal refused for an unreleased resource to the release step', async () => {
    answerPool(REMOVED, [managed()]);
    vi.mocked(api.removeComputeServer).mockRejectedValue(
      new APIError(
        'resource_release_required',
        'Release this server first. If it is an attached one that cannot be released, use Remove server first.',
        409,
      ),
    );
    openServer('resource-a');
    const dialog = await openRemove(NAME);
    typeServerName(screen.getByRole('dialog'), NAME);
    remove(dialog);

    expect(await dialog.findByRole('alert')).toHaveTextContent('Release it to give it back.');
    expect(dialog.queryByRole('button', { name: 'Open history' })).not.toBeInTheDocument();
    fireEvent.click(dialog.getByRole('button', { name: 'Release server' }));
    const release = within(screen.getByRole('dialog', { name: `Release ${NAME}?` }));
    expect(release.getByRole('button', { name: 'Release' })).toBeDisabled();
    expect(api.retireComputeAllocation).not.toHaveBeenCalled();
  });

  it('removes grouped unmanaged Host records and retries only records that remain', async () => {
    const box = { labels: { physical_host: 'Team server' }, status: 'disabled' };
    answerPool(pool([host({ ...box, host: 'old-host' }), host({ ...box, host: 'other-host' })]));
    mocked.forget
      .mockResolvedValueOnce(pool([]))
      .mockRejectedValueOnce(
        new APIError('resource_bound', 'Retained sandboxes block removal.', 409),
      )
      .mockResolvedValueOnce(pool([]));
    openServer('old-host');
    const dialog = await openRemove('Team server');
    expect(dialog.getByText('old-host, other-host')).toBeInTheDocument();
    typeServerName(screen.getByRole('dialog'), 'Team server');
    const reads = mocked.list.mock.calls.length;
    remove(dialog);

    expect(await dialog.findByRole('alert')).toHaveTextContent(
      '1 host record removed. Remaining records: Retained sandboxes block removal.',
    );
    // One record is gone, so what the page shows is read again.
    await waitFor(() => expect(mocked.list.mock.calls.length).toBeGreaterThan(reads));
    remove(dialog);
    await waitFor(() => expect(mocked.forget).toHaveBeenCalledTimes(3));
    expect(mocked.forget.mock.calls.map(([name]) => name)).toEqual([
      'old-host',
      'other-host',
      'other-host',
    ]);
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith('/admin/servers'));
    expect(toast.success).toHaveBeenCalledWith('Team server removed');
    expect(api.removeComputeServer).not.toHaveBeenCalled();
  });

  it.each(['pool', 'servers'] as const)(
    'stays on the page, with the refusal, once the host its address names is gone: %s read first',
    async (first) => {
      const box = { labels: { physical_host: 'Team server' }, status: 'disabled' };
      const kept = host({ ...box, host: 'other-host' });
      answerPool(pool([host({ ...box, host: 'old-host' }), kept]));
      const other = first === 'pool' ? vi.mocked(api.getComputeServers) : mocked.list;
      let answer = () => {};
      mocked.forget.mockImplementationOnce(async () => {
        answerPool(pool([kept]));
        const late = other.getMockImplementation() as () => Promise<never>;
        const held = new Promise<void>((resolve) => (answer = resolve));
        other.mockImplementation(() => held.then(() => late()));
        return pool([]);
      });
      mocked.forget.mockRejectedValueOnce(
        new APIError('resource_bound', 'Retained sandboxes block removal.', 409),
      );
      window.history.replaceState(null, '', '/admin/servers/old-host/settings');
      onTestFinished(() => window.history.replaceState(null, '', '/'));
      openServer('old-host', 'settings');
      const dialog = await openRemove('Team server');
      typeServerName(screen.getByRole('dialog'), 'Team server');
      remove(dialog);

      const refusal = '1 host record removed. Remaining records: Retained sandboxes block removal.';
      expect(await dialog.findByRole('alert')).toHaveTextContent(refusal);
      const stays = async () => {
        await waitFor(() =>
          expect(window.location.pathname).toBe('/admin/servers/other-host/settings'),
        );
        await serverShown('Team server');
        expect(dialog.getByRole('alert')).toHaveTextContent(refusal);
        expectReady(dialog.getByRole('button', { name: 'Remove' }));
      };
      await stays();
      await act(async () => answer());
      await stays();
      fireEvent.click(dialog.getByRole('button', { name: 'Cancel' }));
      expect(screen.getByRole('link', { name: 'Overview' })).toHaveAttribute(
        'href',
        '/admin/servers/other-host',
      );
    },
  );
});

describe('a server whose release is held by a blocked move', () => {
  const WAITS = /cannot be released while its move to a replacement is blocked/;
  const rotation = {
    enabled: true,
    decide_at: null,
    replace_after: null,
    last: {
      id: 'move-a',
      state: 'blocked',
      step: 'preparing_candidate',
      message: 'The replacement node could not be prepared.',
      updated_at: '2026-10-04T08:00:00Z',
      completed_at: null,
    },
  };

  it('names the move and the steps before a release', async () => {
    answerPool(pool([host()]), [managed({ allowed_actions: ['remove'], rotation })]);
    openServer('resource-a');
    await chooseAction('Release server');
    expect(screen.getByText(WAITS)).toHaveTextContent('resolve that before you cancel');
    expect(screen.queryByRole('button', { name: 'Release' })).not.toBeInTheDocument();
  });

  it('names no move when the release is offered', async () => {
    answerPool(pool([host()]), [managed({ allowed_actions: ['retire'], rotation })]);
    openServer('resource-a');
    await chooseAction('Release server');
    expect(screen.queryByText(WAITS)).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Release' })).toBeInTheDocument();
  });

  it.each([
    ['its release has begun', { desired_state: 'absent' as const }],
    ['the server has ended', { state: 'terminated' }],
    ['nothing moved', { rotation: { ...rotation, last: null } }],
  ])('offers no release when %s', async (_when, change) => {
    answerPool(pool([host()]), [managed({ allowed_actions: ['remove'], rotation, ...change })]);
    openServer('resource-a');
    await serverShown(NAME);
    fireEvent.click(screen.getByRole('button', { name: 'Server actions' }));
    expect(screen.queryByRole('menuitem', { name: 'Release server' })).not.toBeInTheDocument();
  });
});

describe('a server read once, while every later read fails', () => {
  const MINUTE = 60_000;
  const fromNow = (minutes: number) => new Date(Date.now() + minutes * MINUTE).toISOString();
  const pass = (ms: number) => act(async () => vi.advanceTimersByTimeAsync(ms));

  async function openThenFail(over: Parameters<typeof managed>[0], tab?: 'lease') {
    vi.useFakeTimers();
    onTestFinished(() => void vi.useRealTimers());
    answerPool(pool([]), [managed({ nodes: [], ...over })]);
    openServer('resource-a', tab);
    await serverShown(NAME);
    const refused = new Error('Service unavailable');
    vi.mocked(api.getComputeServers).mockRejectedValue(refused);
    vi.mocked(api.getComputeOperations).mockRejectedValue(refused);
    mocked.list.mockRejectedValue(refused);
  }

  it('goes on counting how long it has been starting', async () => {
    await openThenFail({ state: 'pending', created_at: fromNow(-6) });
    expect(screen.getByText('Creating · started 6 min ago')).toBeVisible();
    await pass(2 * MINUTE);
    expect(screen.getByText('Creating · started 8 min ago')).toBeVisible();
  });

  it('goes on counting its lease down', async () => {
    await openThenFail({ expires_at: fromNow(61) }, 'lease');
    await pass(2 * MINUTE);
    expect(screen.getByText('58 minutes')).toBeVisible();
    await pass(60 * MINUTE);
    expect(screen.getByText('Time left').nextElementSibling).toHaveTextContent('None');
  });
});

describe('signing in to a managed server', () => {
  it('edits shared credentials from the server and stays on it', async () => {
    answerPool(pool([host()]), [
      managed(),
      managed({ id: 'second', name: 'Another server', nodes: [] }),
    ]);
    vi.mocked(api.saveComputeConnection).mockResolvedValue({ connection: connections[1] });
    openServer('resource-a', 'settings');
    fireEvent.click(await screen.findByRole('button', { name: 'Edit account' }));
    const dialog = screen.getByRole('dialog', { name: 'Edit FAST25' });
    expect(dialog).toHaveTextContent('Used by 2 servers. Changes apply to all of them.');
    expect(screen.getByLabelText('Portal API token')).toHaveValue('');
    fireEvent.change(screen.getByLabelText('Portal API token'), {
      target: { value: 'rotated-token' },
    });
    vi.mocked(api.validateComputeConnection).mockResolvedValue({ connection: connections[1] });
    fireEvent.click(screen.getByRole('button', { name: 'Save and check' }));
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('FAST25 works'));
    expect(api.validateComputeConnection).toHaveBeenCalledWith('cloudlab-account');
    expect(api.saveComputeConnection).toHaveBeenCalledWith(
      expect.objectContaining({ expected_revision: 1, secret: 'rotated-token' }),
      'cloudlab-account',
    );
    expect(screen.queryByLabelText('Portal API token')).not.toBeInTheDocument();
    await serverShown(NAME);
    expect(api.createComputeServer).not.toHaveBeenCalled();
  });

  it('treats a key-only SSH credential as valid only in its CloudLab server context', async () => {
    vi.mocked(api.getComputeConnections).mockResolvedValue({
      connections: [cloudLabSshKey, connections[1]],
    });
    answerPool(pool([host()]), [managed({ ssh_host_key_policy: 'registration' })]);
    vi.mocked(api.saveComputeConnection).mockResolvedValue({
      connection: { ...cloudLabSshKey, name: 'Rotated key', revision: 2 },
    });
    openServer('resource-a', 'settings');

    expect(
      await screen.findByText('This server registers its SSH host key at first boot.'),
    ).toBeInTheDocument();
    expect(screen.queryByText('Not checked')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Check SSH key' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Check account' })).toBeVisible();

    fireEvent.click(screen.getByRole('button', { name: 'Edit SSH key' }));
    expect(screen.getByLabelText('SSH private key')).toHaveValue('');
    expect(screen.queryByLabelText('Verified host keys')).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Key name'), { target: { value: 'Rotated key' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('Rotated key saved'));

    expect(api.saveComputeConnection).toHaveBeenCalledWith(
      expect.objectContaining({ name: 'Rotated key', expected_revision: 1 }),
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
    openServer('resource-a', 'settings');

    expect(await screen.findByText('Not checked')).toBeInTheDocument();
    expect(screen.getAllByRole('button', { name: /^Check / })).toHaveLength(2);
    fireEvent.click(screen.getByRole('button', { name: 'Edit SSH key' }));
    expect(screen.getByLabelText('Verified host keys')).toHaveValue('');
  });
});
