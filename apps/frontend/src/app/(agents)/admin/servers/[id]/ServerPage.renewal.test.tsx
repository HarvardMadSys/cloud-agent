// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, screen, waitFor, within } from '@testing-library/react';
import toast from 'react-hot-toast';
import { afterEach, beforeEach, describe, expect, it, onTestFinished, vi } from 'vitest';

import { openReview, saveBar, saveIn } from '@/components/features/admin/values/editingTestHelpers';
import { chooseOption } from '@/components/ui/__tests__/select';
import { showActionToast } from '@/components/ui/ActionToast';
import * as settings from '@/lib/api/adminConfiguration';
import * as api from '@/lib/api/compute';
import type { ComputeAllocation, ComputeOperation } from '@/lib/api/compute';
import { APIError } from '@/lib/utils/errors';
import { renewalPolicy } from '@/test/compute';
import { ADA, configurationOf } from '@/test/settings';

import { operation } from '../../hosts/computeTestFixtures';
import { SERVERS_REFRESH_MS } from '../../hosts/useServerInventory';
import { managed, resetCalls } from '../poolTestFixtures';
import { openServer, serverShown } from './serverPageTestFixtures';
import { answerSettings, savesSent, settledHost } from './serverSettingsTestFixtures';

const router = vi.hoisted(() => ({ push: vi.fn(), replace: vi.fn() }));
vi.mock('next/navigation', () => ({ useRouter: () => router }));
vi.mock('@/components/providers', async (original) => ({
  ...(await original<typeof import('@/components/providers')>()),
  useAuth: () => ({ state: { user: { id: 'admin' } } }),
}));
vi.mock('@/components/ui/ActionToast', { spy: true });
vi.mock('@/lib/api/admin', { spy: true });
vi.mock('@/lib/api/adminConfiguration', { spy: true });
vi.mock('@/lib/api/compute', { spy: true });

const NAME = 'CloudLab experiment';
const RENEWED = {
  enabled: true,
  reason: 'Keep the evaluation',
  node_types: ['r6615'],
};
const NEEDS_TOKEN = {
  code: 'credential_address_changed',
  message: 'Edit the account to enter the token again.',
};
const AUTOSCALED = {
  code: 'autoscaling_managed',
  message: 'Lifecycle is managed by CloudLab autoscaling.',
};

const lease = (over: Partial<ComputeAllocation> = {}, policy: Partial<api.RenewalPolicy> = {}) =>
  managed({
    management_mode: 'manage',
    policy_revision: 5,
    ssh_host_key_policy: 'registration',
    policy: renewalPolicy(policy),
    ...over,
  });

const control = (label: string) => screen.getByLabelText<HTMLInputElement>(label);
const row = (label: string) => control(label).closest<HTMLElement>('[data-setting]')!;
const type = (label: string, value: string) =>
  fireEvent.change(control(label), { target: { value } });
const turn = (label: string) => fireEvent.click(screen.getByRole('switch', { name: label }));
const section = (name: string) => within(screen.getByRole('region', { name }));

async function openLease(allocation = lease(), id = 'resource-a') {
  const servers = answerSettings({ allocations: [allocation] });
  const page = openServer(id, 'lease');
  await screen.findByRole('region', { name: 'Renewal' });
  return { ...page, servers };
}

async function saved() {
  const review = await openReview();
  saveIn(review);
  await waitFor(() => expect(savesSent()).toHaveLength(1));
  return savesSent()[0].documents;
}

beforeEach(() => {
  resetCalls();
  router.push.mockReset();
  for (const change of [api.extendComputeAllocation, api.rotateComputeAllocation])
    vi.mocked(change).mockReset().mockRejectedValue(new Error('This test answers no such request'));
});
afterEach(() => {
  act(() => toast.remove());
  cleanup();
});

describe('how a lease is renewed', () => {
  it('shows every setting with what is saved, and by what name it is saved', async () => {
    await openLease(lease({}, { ...RENEWED, move_out_before_seconds: 5400 }));
    const renewal = section('Renewal');
    expect(renewal.getByRole('combobox', { name: 'This deployment' })).toHaveTextContent(
      'Manages the lease',
    );
    expect(renewal.getByRole('switch', { name: 'Renew automatically' })).toBeChecked();
    for (const [label, amount, unit] of [
      ['Ask before the end', '1', 'hour'],
      ['Extend by', '4', 'hours'],
      ['Refuse sandboxes before the end', '30', 'minutes'],
      ['Refuse turns before the end', '5', 'minutes'],
      ['Move sandboxes before the end', '90', 'minutes'],
    ]) {
      expect(control(label)).toBeVisible();
      expect(control(label)).toHaveValue(amount);
      expect(screen.getByRole('combobox', { name: `Unit of ${label}` })).toHaveTextContent(unit);
    }
    expect(control('Reason given')).toHaveValue('Keep the evaluation');
    const replacement = section('Replacement');
    expect(replacement.getByRole('switch', { name: 'Replace the node' })).not.toBeChecked();
    expect(replacement.getByLabelText('Node type parameter')).toHaveValue('phystype');
    expect(replacement.getByText('r6615')).toBeVisible();
    expect(screen.queryByLabelText('Replace a node after')).not.toBeInTheDocument();
  });

  it('says that saving moves no end, in the review too where the lease changes', async () => {
    const says = /^Saving asks the provider for nothing\. The end of the lease moves once/;
    const { showTab } = await openLease();
    fireEvent.click(screen.getByRole('button', { name: 'About Renewal' }));
    expect(await screen.findByText(says)).toBeVisible();
    fireEvent.keyDown(document.activeElement!, { key: 'Escape' });

    showTab('settings');
    type('Turns at once', '6');
    const review = await openReview();
    expect(within(review).queryByText(says)).not.toBeInTheDocument();
    fireEvent.click(within(review).getByRole('button', { name: 'Cancel' }));
    showTab('lease');
    type('Reason given', 'Preserve evaluation');
    expect(within(await openReview()).getByText(says)).toBeVisible();
  });

  it('says it of no change that has nothing to do with the end', async () => {
    await openLease();
    type('Node type parameter', 'hardware');
    type('Refuse turns before the end', '10');
    const review = await openReview();
    expect(within(review).queryByText(/^Saving asks the provider/)).not.toBeInTheDocument();
  });

  it('saves the timing in seconds, over the revision it was read at, without asking for more time', async () => {
    await openLease();
    type('Refuse sandboxes before the end', '45');
    type('Refuse turns before the end', '10');
    type('Move sandboxes before the end', '0');
    type('Node type parameter', 'hardware');
    expect(await saved()).toEqual([
      {
        document: 'lease',
        allocation_id: 'resource-a',
        reviewed_revision: 5,
        changes: {
          stop_new_groups_before_seconds: 2700,
          stop_claims_before_seconds: 600,
          move_out_before_seconds: 0,
          node_type_binding: 'hardware',
        },
      },
    ]);
    expect(api.extendComputeAllocation).not.toHaveBeenCalled();
    expect(api.rotateComputeAllocation).not.toHaveBeenCalled();
  });

  it('has what was saved at once, and is saved over that the next time', async () => {
    const { servers } = await openLease();
    type('Reason given', 'Preserve evaluation');
    // The save reads the servers itself, and the page does not wait for its own next read.
    const save = vi.mocked(settings.saveConfiguration).getMockImplementation()!;
    vi.mocked(settings.saveConfiguration).mockImplementation(async (change) => {
      const answer = await save(change);
      const read = await api.getComputeServers();
      vi.mocked(api.getComputeServers)
        .mockReturnValue(new Promise(() => undefined))
        .mockResolvedValueOnce(read);
      expect(read.allocations).toEqual(servers.allocations);
      return answer;
    });
    await saved();
    await waitFor(() => expect(within(row('Reason given')).queryByText(/^Was/)).toBeNull());
    expect(control('Reason given')).toHaveValue('Preserve evaluation');
    type('Reason given', 'Another one');
    vi.mocked(settings.saveConfiguration).mockImplementation(save);
    saveIn(await openReview());
    await waitFor(() => expect(savesSent()).toHaveLength(2));
    expect(savesSent()[1].documents[0]).toMatchObject({
      reviewed_revision: 6,
      changes: { reason: 'Another one' },
    });
  });

  it('is saved together with the turns of its server', async () => {
    const { showTab } = await openLease();
    type('Reason given', 'Preserve evaluation');
    showTab('settings');
    type('Turns at once', '6');
    expect(within(saveBar()).getByText(/2 unsaved changes/)).toBeVisible();
    expect((await saved()).map(({ document, changes }) => [document, changes])).toEqual([
      ['server', { slots: 6 }],
      ['lease', { reason: 'Preserve evaluation' }],
    ]);
  });

  it('is saved from any tab, with the focus on what is shown there then', async () => {
    const { showTab } = await openLease();
    showTab('settings');
    type('Turns at once', '6');
    showTab('lease');
    type('Reason given', 'Preserve evaluation');
    await saved();
    await waitFor(() => expect(control('Reason given')).toHaveFocus());
    type('Reason given', 'Another one');
    showTab('history');
    saveIn(await openReview());
    await waitFor(() => expect(screen.getByRole('link', { name: 'History' })).toHaveFocus());
  });

  it('says what managing a watched lease authorizes, and asks nothing of the provider', async () => {
    await openLease(lease({ management_mode: 'observe' }));
    chooseOption(screen.getByRole('combobox', { name: 'This deployment' }), 'Manages the lease');
    const review = await openReview();
    expect(review).toHaveTextContent(
      'You authorize lifecycle management of this entire allocation and all its nodes',
    );
    saveIn(review);
    await waitFor(() =>
      expect(savesSent()[0].documents[0].changes).toEqual({ management_mode: 'manage' }),
    );
    expect(api.retireComputeAllocation).not.toHaveBeenCalled();
  });

  it('ends renewal and replacement with the management, each as its own change', async () => {
    await openLease(
      lease(
        {},
        {
          ...RENEWED,
          rotation_enabled: true,
          renew_before_seconds: 10_800,
          extend_to_horizon_seconds: 14_400,
        },
      ),
    );
    chooseOption(screen.getByRole('combobox', { name: 'This deployment' }), 'Watches the lease');
    const review = await openReview();
    expect(review).toHaveTextContent('Review 3 changes');
    expect(review).toHaveTextContent('no longer renewed, replaced or released from here');
    expect(review).toHaveTextContent('Requests already sent still complete.');
    saveIn(review);
    await waitFor(() =>
      expect(savesSent()[0].documents[0].changes).toEqual({
        management_mode: 'observe',
        enabled: false,
        rotation_enabled: false,
      }),
    );
  });

  it('is refused without a reason, at the row that lacks it', async () => {
    await openLease();
    turn('Renew automatically');
    fireEvent.click(within(saveBar()).getByRole('button', { name: 'Review' }));
    await waitFor(() =>
      expect(within(row('Reason given')).getByRole('alert')).toHaveTextContent(
        'Enter the reason given to the provider.',
      ),
    );
    type('Reason given', 'Preserve evaluation');
    expect(within(row('Reason given')).queryByRole('alert')).not.toBeInTheDocument();
    expect((await saved())[0].changes).toEqual({ enabled: true, reason: 'Preserve evaluation' });
  });

  it('is shown on its tab where it keeps a review on another from opening', async () => {
    const { showTab } = await openLease();
    turn('Renew automatically');
    showTab('settings');
    fireEvent.click(within(saveBar()).getByRole('button', { name: 'Review' }));
    expect(router.push).toHaveBeenCalledWith('/admin/servers/resource-a/lease');
  });

  it('is not checked while only the server changes, since what is saved was accepted', async () => {
    const { showTab } = await openLease(lease({}, { extend_to_horizon_seconds: 3600 }));
    showTab('settings');
    type('Turns at once', '6');
    expect((await saved())[0].changes).toEqual({ slots: 6 });
  });

  it('asks about a value that somebody else changed meanwhile', async () => {
    const { servers } = await openLease();
    type('Reason given', 'Mine');
    vi.mocked(settings.saveConfiguration).mockImplementationOnce(async () => {
      servers.allocations = [lease({ policy_revision: 6 }, { reason: 'Hers' })];
      vi.mocked(api.getComputeServers).mockResolvedValue({
        ...(await api.getComputeServers()),
        allocations: servers.allocations,
      });
      throw new APIError(settings.CONFIGURATION_CHANGED, 'Changed meanwhile.', 409, {
        settings: [
          {
            document: 'lease',
            allocation_id: 'resource-a',
            key: 'reason',
            value: 'Hers',
            revision: 6,
            by: ADA.actor_label,
            at: '2026-12-29T10:00:00Z',
          },
        ],
      });
    });
    const review = await openReview();
    saveIn(review);
    fireEvent.click(await within(review).findByRole('button', { name: 'Keep mine' }));
    expect(control('Reason given')).toHaveValue('Mine');
    saveIn(review);
    await waitFor(() => expect(savesSent()).toHaveLength(2));
    expect(savesSent()[1].documents[0]).toMatchObject({
      allocation_id: 'resource-a',
      reviewed_revision: 6,
      changes: { reason: 'Mine' },
    });
  });
});

describe('the replacement of a node', () => {
  it('starts early enough, shows its own settings and hides the move of sandboxes', async () => {
    await openLease(lease({}, { enabled: true, reason: 'Keep evaluation sessions' }));
    expect(control('Move sandboxes before the end')).toHaveValue('2');
    turn('Replace the node');
    expect(screen.queryByLabelText('Move sandboxes before the end')).not.toBeInTheDocument();
    expect(control('Refuse sandboxes before the end')).toBeVisible();
    expect(control('Ask before the end')).toHaveValue('3');
    expect(control('Replace a node after')).toHaveValue('7');

    const types = section('Replacement').getByRole('textbox', { name: 'Node types, in order' });
    for (const name of ['r6615', 'c6620', 'd6515']) {
      fireEvent.change(types, { target: { value: name } });
      fireEvent.keyDown(types, { key: 'Enter' });
    }
    expect(await saved()).toMatchObject([
      {
        changes: {
          rotation_enabled: true,
          renew_before_seconds: 10_800,
          node_types: 'r6615,c6620,d6515',
        },
      },
    ]);
    expect(api.rotateComputeAllocation).not.toHaveBeenCalled();
  });

  it('is turned off with the renewal', async () => {
    await openLease(
      lease({}, { ...RENEWED, rotation_enabled: true, renew_before_seconds: 10_800 }),
    );
    turn('Renew automatically');
    expect(screen.getByRole('switch', { name: 'Replace the node' })).not.toBeChecked();
    expect((await saved())[0].changes).toEqual({ enabled: false, rotation_enabled: false });
  });

  it('by hand names the types it tries, and finds the operation of an answer that was lost', async () => {
    vi.mocked(api.rotateComputeAllocation).mockRejectedValue(new Error('Connection lost'));
    let started: ComputeOperation[] = [];
    await openLease(
      lease(
        { allowed_actions: ['policy', 'retire', 'rotate'] },
        { node_types: ['r6615', 'd6515'] },
      ),
    );
    vi.mocked(api.getComputeOperations).mockImplementation(async (requestId) => {
      if (requestId)
        started = [operation({ kind: 'rotate', state: 'waiting', request_id: requestId })];
      return { operations: started };
    });
    expect(screen.queryByRole('button', { name: 'Extend now' })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Replace server' }));
    const dialog = screen.getByRole('dialog', { name: `Replace ${NAME}` });
    expect(dialog).toHaveTextContent('Moves every task and sandbox to a new node');
    expect(dialog).toHaveTextContent('Node types, in orderr6615, d6515');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Start replacement' }));

    // The operation it found is shown in its own dialog.
    await waitFor(() => expect(dialog).not.toBeInTheDocument());
    expect(screen.getByRole('dialog')).toHaveTextContent('Waiting for nodes');
    expect(api.rotateComputeAllocation).toHaveBeenCalledTimes(1);
    const [id, request] = vi.mocked(api.rotateComputeAllocation).mock.calls[0];
    expect([id, request.expected_revision]).toEqual(['resource-a', 2]);
    expect(api.getComputeOperations).toHaveBeenCalledWith(request.request_id);
  });

  it('by hand says that unsaved changes of the lease are not used', async () => {
    const says = /^The unsaved changes to this lease are not used/;
    const { showTab } = await openLease(
      lease({ allowed_actions: ['policy', 'retire', 'rotate'] }, { node_types: ['r6615'] }),
    );
    showTab('settings');
    type('Turns at once', '6');
    showTab('lease');
    const open = () => fireEvent.click(screen.getByRole('button', { name: 'Replace server' }));
    open();
    expect(screen.queryByText(says)).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    type('Reason given', 'Preserve evaluation');
    open();
    expect(screen.getByText(says)).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Start replacement' }));
    expect(api.rotateComputeAllocation).toHaveBeenCalledOnce();
  });

  it('by hand is asked for once, and stays open while it is', async () => {
    let refuse = (_: Error) => {};
    vi.mocked(api.rotateComputeAllocation).mockReturnValue(
      new Promise((_, reject) => (refuse = reject)),
    );
    await openLease(
      lease({ allowed_actions: ['policy', 'retire', 'rotate'] }, { node_types: ['r6615'] }),
    );
    fireEvent.click(screen.getByRole('button', { name: 'Replace server' }));
    const dialog = within(screen.getByRole('dialog', { name: `Replace ${NAME}` }));
    const start = dialog.getByRole('button', { name: 'Start replacement' });
    fireEvent.click(start);
    fireEvent.click(start);
    fireEvent.click(dialog.getByRole('button', { name: 'Cancel' }));
    fireEvent.click(dialog.getByRole('button', { name: 'Close' }));
    fireEvent.keyDown(document.activeElement!, { key: 'Escape' });
    expect(screen.getByRole('dialog', { name: `Replace ${NAME}` })).toBeVisible();
    await act(async () => refuse(new Error('Connection lost')));
    expect(await dialog.findByRole('alert')).toHaveTextContent('Connection lost');
    expect(api.rotateComputeAllocation).toHaveBeenCalledOnce();
    fireEvent.click(dialog.getByRole('button', { name: 'Cancel' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('by hand asks under the same request while the answer is not known', async () => {
    vi.mocked(api.rotateComputeAllocation).mockRejectedValue(new Error('Connection lost'));
    await openLease(
      lease({ allowed_actions: ['policy', 'retire', 'rotate'] }, { node_types: ['r6615'] }),
    );
    const start = async (times: number) => {
      fireEvent.click(screen.getByRole('button', { name: 'Start replacement' }));
      await waitFor(() => expect(api.rotateComputeAllocation).toHaveBeenCalledTimes(times));
      expect(await screen.findByRole('alert')).toHaveTextContent('Connection lost');
    };
    fireEvent.click(screen.getByRole('button', { name: 'Replace server' }));
    await start(1);
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    fireEvent.click(screen.getByRole('button', { name: 'Replace server' }));
    await start(2);
    const [first, second] = vi.mocked(api.rotateComputeAllocation).mock.calls;
    expect(second[1].request_id).toBe(first[1].request_id);
  });

  it('by hand asks anew once a replacement has started', async () => {
    vi.mocked(api.rotateComputeAllocation).mockImplementation(async (_id, request) => {
      const started = operation({ kind: 'rotate', request_id: request.request_id });
      vi.mocked(api.getComputeOperations).mockResolvedValue({ operations: [started] });
      return { operation: started };
    });
    await openLease(
      lease({ allowed_actions: ['policy', 'retire', 'rotate'] }, { node_types: ['r6615'] }),
    );
    for (const times of [1, 2]) {
      fireEvent.click(screen.getByRole('button', { name: 'Replace server' }));
      const dialog = screen.getByRole('dialog', { name: `Replace ${NAME}` });
      fireEvent.click(within(dialog).getByRole('button', { name: 'Start replacement' }));
      await waitFor(() => expect(api.rotateComputeAllocation).toHaveBeenCalledTimes(times));
      await waitFor(() => expect(dialog).not.toBeInTheDocument());
      const started = screen.getByRole('dialog');
      fireEvent.click(within(started).getByRole('button', { name: 'Close' }));
    }
    const [first, second] = vi.mocked(api.rotateComputeAllocation).mock.calls;
    expect(second[1].request_id).not.toBe(first[1].request_id);
  });

  it('by hand says that it needs a node type, where nothing else keeps it away', async () => {
    const waits = 'To replace this server by hand, enter one node type or more.';
    await openLease();
    expect(screen.queryByRole('button', { name: 'Replace server' })).not.toBeInTheDocument();
    expect(section('Replacement').getByText(waits)).toBeVisible();
    cleanup();
    await openLease(lease({ ssh_host_key_policy: null }));
    expect(screen.queryByText(waits)).not.toBeInTheDocument();
    cleanup();
    await openLease(lease({}, { node_types: ['r6615'] }));
    expect(screen.queryByText(waits)).not.toBeInTheDocument();
    cleanup();
    await openLease(lease({ blocked_reasons: [NEEDS_TOKEN] }));
    expect(screen.queryByText(waits)).not.toBeInTheDocument();
  });
});

describe('what a change of the lease brings along', () => {
  const SAVED = { enabled: true, reason: 'Keep the evaluation', node_types: ['r6615'] };
  const REPLACED = { ...SAVED, rotation_enabled: true, renew_before_seconds: 10_800 };
  const manage = (choice: 'Watches the lease' | 'Manages the lease') =>
    chooseOption(screen.getByRole('combobox', { name: 'This deployment' }), choice);
  const isOn = (label: string) =>
    screen.getByRole('switch', { name: label }).getAttribute('aria-checked') === 'true';
  const nothingUnsaved = () => expect(saveBar()).toHaveClass('invisible');

  it('goes back with it: renewal and replacement with the management', async () => {
    await openLease(lease({}, REPLACED));
    manage('Watches the lease');
    expect(within(saveBar()).getByText('3 unsaved changes')).toBeVisible();
    manage('Manages the lease');
    nothingUnsaved();
    expect([isOn('Renew automatically'), isOn('Replace the node')]).toEqual([true, true]);
  });

  it('goes back to what was entered before', async () => {
    await openLease(lease({}, SAVED));
    type('Ask before the end', '2');
    turn('Replace the node');
    expect(control('Ask before the end')).toHaveValue('3');
    turn('Replace the node');
    expect(control('Ask before the end')).toHaveValue('2');
    type('Ask before the end', '1');
    turn('Replace the node');
    turn('Replace the node');
    expect(control('Ask before the end')).toHaveValue('1');
    nothingUnsaved();
  });

  it('stays where it was set by hand since', async () => {
    await openLease(lease({}, SAVED));
    turn('Replace the node');
    type('Extend by', '9');
    type('Ask before the end', '5');
    turn('Replace the node');
    expect(control('Ask before the end')).toHaveValue('5');
    expect(control('Extend by')).toHaveValue('9');
  });

  it('goes back through what it brought along itself', async () => {
    await openLease(lease({}, SAVED));
    turn('Replace the node');
    turn('Renew automatically');
    expect(isOn('Replace the node')).toBe(false);
    expect(control('Ask before the end')).toHaveValue('1');
    turn('Renew automatically');
    expect(isOn('Replace the node')).toBe(true);
    expect(control('Ask before the end')).toHaveValue('3');
    turn('Replace the node');
    nothingUnsaved();
  });

  it('leaves the review with it', async () => {
    await openLease(lease({}, SAVED));
    type('Refuse turns before the end', '4');
    turn('Replace the node');
    const review = await openReview();
    expect(review).toHaveTextContent('Review 3 changes');
    fireEvent.click(within(review).getByRole('button', { name: 'Leave out Replace the node' }));
    expect(review).toHaveTextContent('Review 1 change');
    expect(review).toHaveTextContent('Refuse turns before the end');
  });

  it('is saved with it, and does not come back when that is changed again', async () => {
    await openLease(lease({}, REPLACED));
    turn('Renew automatically');
    await saved();
    await waitFor(nothingUnsaved);
    turn('Renew automatically');
    expect(isOn('Renew automatically')).toBe(true);
    expect(isOn('Replace the node')).toBe(false);
  });

  it('is nothing where it goes back to what is saved, by Undo or by hand', async () => {
    await openLease(lease({}, { ...REPLACED, renew_before_seconds: 3600 }));
    turn('Replace the node');
    fireEvent.click(screen.getByRole('button', { name: 'Undo Replace the node' }));
    expect(control('Ask before the end')).toHaveValue('1');
    nothingUnsaved();
    turn('Replace the node');
    turn('Replace the node');
    expect(control('Ask before the end')).toHaveValue('1');
    nothingUnsaved();
  });

  it('leaves what was entered by hand to Undo', async () => {
    await openLease(lease({}, { ...REPLACED, renew_before_seconds: 3600 }));
    turn('Renew automatically');
    type('Ask before the end', '2');
    fireEvent.click(screen.getByRole('button', { name: 'Undo Renew automatically' }));
    expect(isOn('Replace the node')).toBe(true);
    expect(control('Ask before the end')).toHaveValue('2');
  });

  it('goes back to what somebody else has saved meanwhile', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    onTestFinished(() => void vi.useRealTimers());
    const { servers } = await openLease(lease({}, SAVED));
    turn('Replace the node');
    expect(control('Ask before the end')).toHaveValue('3');
    const [before] = servers.allocations;
    const policy = renewalPolicy({ ...SAVED, renew_before_seconds: 7200 });
    answerSettings({ allocations: [{ ...before, policy, policy_revision: 6 }] });
    await act(() => vi.advanceTimersByTimeAsync(SERVERS_REFRESH_MS));
    expect(await within(row('Ask before the end')).findByText('Was 2 hours')).toBeVisible();
    turn('Replace the node');
    expect(control('Ask before the end')).toHaveValue('2');
    nothingUnsaved();
  });

  it('goes back with it after Discard was undone too', async () => {
    await openLease(lease({}, SAVED));
    turn('Replace the node');
    fireEvent.click(within(saveBar()).getByRole('button', { name: 'Discard' }));
    nothingUnsaved();
    act(() => vi.mocked(showActionToast).mock.lastCall![0].action.run(false));
    expect(control('Ask before the end')).toHaveValue('3');
    turn('Replace the node');
    nothingUnsaved();
  });
});

describe('a lease that cannot be changed', () => {
  it('says that auto-scaling sets it, with the way to its settings', async () => {
    await openLease(
      lease({ allowed_actions: ['extend', 'retire'], blocked_reasons: [AUTOSCALED] }),
    );
    const renewal = section('Renewal');
    expect(renewal.getAllByText('Set by auto-scaling')).toHaveLength(8);
    expect(renewal.queryByRole('switch')).not.toBeInTheDocument();
    expect(renewal.getByRole('link', { name: 'Change in Auto-scaling' })).toHaveAttribute(
      'href',
      '/admin/settings/auto-scaling',
    );
    expect(screen.getByRole('button', { name: 'Extend now' })).toBeVisible();
  });

  it('gives no other reason where auto-scaling keeps it from being extended too', async () => {
    await openLease(lease({ allowed_actions: ['retire'], blocked_reasons: [AUTOSCALED] }));
    expect(screen.getByRole('link', { name: 'Change in Auto-scaling' })).toBeVisible();
    expect(screen.queryByText('This lease cannot be changed from here.')).not.toBeInTheDocument();
  });

  it.each([
    [
      'the account is refused',
      {
        blocked_reasons: [
          { code: 'credential_rejected', message: 'The provider refused the account.' },
        ],
      },
      'The provider refused the account.',
    ],
    ['it is being released', { desired_state: 'absent' }, 'This server is being released.'],
    ['nothing says why', {}, 'This lease cannot be changed from here.'],
  ])('has its tab and says why: %s', async (_when, over, why) => {
    await openLease(lease({ allowed_actions: [], ...(over as Partial<ComputeAllocation>) }));
    expect(screen.getByRole('link', { name: 'Lease' })).toBeInTheDocument();
    expect(screen.getAllByText(why).filter((one) => !one.closest('[hidden]'))).toHaveLength(1);
    expect(screen.queryByRole('switch')).not.toBeInTheDocument();
    expect(screen.getAllByText('Cannot be changed now')).not.toHaveLength(0);
  });

  it.each([
    ['nothing renews it', {}],
    ['it would be renewed', RENEWED],
  ])('says once where to enter the token that its account needs: %s', async (_when, policy) => {
    await openLease(
      lease({ allowed_actions: ['policy', 'retire'], blocked_reasons: [NEEDS_TOKEN] }, policy),
    );
    expect(screen.queryByRole('button', { name: 'Extend now' })).not.toBeInTheDocument();
    const said = screen.getAllByText(NEEDS_TOKEN.message).filter((one) => !one.closest('[hidden]'));
    expect(said).toHaveLength(1);
    expect(screen.getByRole('link', { name: 'Open the account' })).toHaveAttribute(
      'href',
      '/admin/settings/servers/cloud-accounts?edit=cloudlab-account',
    );
  });

  it('has its tab where the provider names no end, for how it is renewed', async () => {
    await openLease(lease({ expires_at: null, allowed_actions: ['policy'] }));
    expect(screen.getByRole('link', { name: 'Lease' })).toBeInTheDocument();
    expect(screen.getByRole('switch', { name: 'Renew automatically' })).toBeVisible();
  });

  const { lease: _, ...before } = configurationOf();
  const { policy_revision: _revision, ...unrevised } = lease();
  it.each([
    ['their names', before, lease()],
    ['their revision', configurationOf(), unrevised],
  ])('is said to be unread by a control plane without %s', async (_what, known, allocation) => {
    answerSettings({ allocations: [allocation as ComputeAllocation] });
    vi.mocked(settings.getConfiguration).mockResolvedValue(known as settings.Configuration);
    openServer('resource-a', 'lease');
    await serverShown(NAME);
    expect(await screen.findByText('Could not read how this lease is renewed.')).toBeVisible();
    expect(screen.queryByRole('region', { name: 'Renewal' })).not.toBeInTheDocument();
  });
});

describe('leaving with changes that are not saved', () => {
  it('asks before another page, and not before another tab of the server', async () => {
    window.history.replaceState(null, '', '/admin/servers/resource-a/lease');
    await openLease();
    type('Reason given', 'Mine');
    const follow = (name: string) => {
      const link = screen.getByRole('link', { name });
      link.addEventListener('click', (event) => event.preventDefault(), { once: true });
      fireEvent.click(link);
    };
    follow('Overview');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    follow('Servers');
    const question = await screen.findByRole('dialog');
    expect(question).toHaveTextContent('Reason given');
    fireEvent.click(within(question).getByRole('button', { name: /Stay|Keep editing/ }));
    expect(control('Reason given')).toHaveValue('Mine');
    window.history.replaceState(null, '', '/');
  });
});

describe('changes that are not saved when their lease is gone', () => {
  beforeEach(() => vi.useFakeTimers({ shouldAdvanceTime: true }));
  afterEach(() => vi.useRealTimers());

  /** What the page finds when it reads the servers the next time. */
  async function readNext(allocations: ComputeAllocation[], hosts = [settledHost()]) {
    answerSettings({ allocations, hosts });
    await act(() => vi.advanceTimersByTimeAsync(SERVERS_REFRESH_MS));
  }
  /** Whether a reload asks before it takes them. */
  const asksFirst = () => !fireEvent(window, new Event('beforeunload', { cancelable: true }));

  it('stay in the bar where the server has another lease, and are not sent for that', async () => {
    const { showTab } = await openLease(lease(), 'runner-a');
    type('Reason given', 'Mine');
    showTab('settings');
    type('Turns at once', '6');
    await readNext([lease({ id: 'resource-b' }, { reason: 'Of the new lease' })]);
    const left = 'Reason given will not be saved. The server has another lease now.';
    expect(await screen.findByText(left)).toBeVisible();
    expect(within(saveBar()).getByText('1 unsaved change')).toBeVisible();
    showTab('lease');
    expect(control('Reason given')).toHaveValue('Of the new lease');
    expect((await saved()).map(({ document }) => document)).toEqual(['server']);
    expect(await screen.findByText(left)).toBeVisible();
    expect(asksFirst()).toBe(true);
    fireEvent.click(screen.getByRole('button', { name: 'Discard Reason given' }));
    expect(asksFirst()).toBe(false);
  });

  it('stay in the bar where the server has no lease any more', async () => {
    await openLease(lease(), 'runner-a');
    type('Reason given', 'Mine');
    await readNext([]);
    expect(
      await screen.findByText('Reason given will not be saved. The server has no lease any more.'),
    ).toBeVisible();
  });

  it('are named as lost where the server is not found any more', async () => {
    const { showTab } = await openLease(lease(), 'runner-a');
    type('Reason given', 'Mine');
    await readNext([lease({ id: 'resource-b' })]);
    showTab('settings');
    type('Turns at once', '6');
    await readNext([], []);
    expect(await screen.findByRole('heading', { name: 'Server not found' })).toBeVisible();
    expect(
      screen.getByText('Your unsaved changes were lost: Turns at once, Reason given.'),
    ).toBeVisible();
  });

  it('are not spoken of where there were none', async () => {
    await openLease();
    type('Reason given', 'Mine');
    type('Reason given', '');
    await readNext([], []);
    expect(await screen.findByRole('heading', { name: 'Server not found' })).toBeVisible();
    expect(screen.queryByText(/unsaved changes/)).not.toBeInTheDocument();
  });
});
