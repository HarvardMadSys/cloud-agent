// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { Toaster } from 'react-hot-toast';
import { afterEach, beforeEach, describe, expect, it, onTestFinished, vi } from 'vitest';

import { answerConfirmations } from '@/test/dialogs';
import { APIError } from '@/lib/utils/errors';

import { answerPool, capacity, host, managed, mocked, pool, resetCalls } from '../poolTestFixtures';
import { chooseAction, openServer, serverShown } from './serverPageTestFixtures';

const router = vi.hoisted(() => ({ push: vi.fn(), replace: vi.fn() }));
vi.mock('next/navigation', () => ({ useRouter: () => router }));
vi.mock('@/components/providers', () => ({
  useAuth: () => ({ state: { user: { id: 'admin' } } }),
}));
vi.mock('@/lib/api/adminSettings', () => ({
  getAgentAdminSettings: async () => ({ setup: { required: false, groups: [] } }),
}));
vi.mock('@/lib/api/admin', { spy: true });
vi.mock('@/lib/api/compute', { spy: true });

beforeEach(resetCalls);
afterEach(cleanup);

describe('what can be done with a server', () => {
  it('removes a busy host once its turns finish, without asking or touching the pin', async () => {
    answerPool(pool([host({ slots_used: 2 })]));
    mocked.remove.mockResolvedValue(
      pool([host({ status: 'draining', removal_pending: true, slots_used: 2 })]),
    );
    const confirm = answerConfirmations();
    openServer();

    await chooseAction('Remove server');

    await waitFor(() => expect(mocked.remove).toHaveBeenCalledWith('runner-a', false));
    expect(confirm).not.toHaveBeenCalled();
    expect(mocked.pin).not.toHaveBeenCalled();
    expect(await screen.findByText('Removing')).toBeInTheDocument();
    expect(screen.getByText('2 turns or environment runs left')).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('when its 2 turns or environment runs');
    expect(screen.queryByText(/draining/i)).not.toBeInTheDocument();
  });

  it('pauses a server and lets it take turns again, each at once', async () => {
    mocked.drain.mockResolvedValue(pool([host({ status: 'draining' })]));
    mocked.undrain.mockResolvedValue(pool([host()]));
    const confirm = answerConfirmations();
    openServer();

    fireEvent.click(await screen.findByRole('button', { name: 'Pause' }));
    await waitFor(() => expect(mocked.drain).toHaveBeenCalledWith('runner-a'));
    expect(await screen.findByText('Paused')).toBeInTheDocument();
    expect(screen.getByText('Takes no new turns')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Resume' }));
    await waitFor(() => expect(mocked.undrain).toHaveBeenCalledWith('runner-a'));
    expect(await screen.findByText('Online')).toBeInTheDocument();
    expect(confirm).not.toHaveBeenCalled();
  });

  describe('with two hosts at work on its machine', () => {
    const pair = (first: Record<string, unknown> = {}, second: Record<string, unknown> = {}) =>
      pool([
        host({ host: 'box-1', labels: { physical_host: 'box' }, ...first }),
        host({ host: 'box-2', labels: { physical_host: 'box' }, ...second }),
      ]);
    const PAUSED = { status: 'draining' };

    it('pauses both, and lets both take turns again', async () => {
      answerPool(pair());
      mocked.drain.mockResolvedValueOnce(pair(PAUSED)).mockResolvedValueOnce(pair(PAUSED, PAUSED));
      mocked.undrain.mockResolvedValueOnce(pair({}, PAUSED)).mockResolvedValueOnce(pair());
      openServer('box');

      fireEvent.click(await screen.findByRole('button', { name: 'Pause' }));
      const resume = await screen.findByRole('button', { name: 'Resume' });
      expect(mocked.drain.mock.calls).toEqual([['box-1'], ['box-2']]);
      expect(screen.getByText('Takes no new turns')).toBeInTheDocument();

      fireEvent.click(resume);
      await screen.findByRole('button', { name: 'Pause' });
      expect(mocked.undrain.mock.calls).toEqual([['box-1'], ['box-2']]);
    });

    it('shows what was done when the second one is refused', async () => {
      answerPool(pair());
      mocked.drain.mockImplementationOnce(async () => {
        answerPool(pair(PAUSED));
        return pair(PAUSED);
      });
      mocked.drain.mockRejectedValueOnce(new Error('Host is being updated'));
      openServer('box');

      fireEvent.click(await screen.findByRole('button', { name: 'Pause' }));
      expect(await screen.findByText('Host is being updated')).toBeInTheDocument();
      fireEvent.click(await screen.findByRole('button', { name: 'Server actions' }));
      expect(await screen.findByRole('menuitem', { name: 'Resume box-1' })).toBeInTheDocument();
    });

    it.each([
      ['Resume box-1', PAUSED],
      ['Keep box-1', { ...PAUSED, removal_pending: true, slots_used: 1 }],
    ])('offers "%s" while the other one takes turns', async (item, state) => {
      answerPool(pair(state));
      mocked.undrain.mockResolvedValue(pair());
      openServer('box');

      await screen.findByRole('button', { name: 'Pause' });
      await chooseAction(item);
      await waitFor(() => expect(mocked.undrain.mock.calls).toEqual([['box-1']]));
    });
  });

  it('starts new sandboxes on a server, and puts back what was chosen before', async () => {
    const rows = [host(), host({ host: 'runner-b' })];
    answerPool(pool(rows, 'runner-b'));
    mocked.pin.mockResolvedValueOnce(pool(rows, 'runner-a'));
    mocked.pin.mockResolvedValueOnce(pool(rows, 'runner-b'));
    vi.stubGlobal('matchMedia', () => ({ matches: true }));
    onTestFinished(() => void vi.unstubAllGlobals());
    render(<Toaster />);
    openServer();

    await chooseAction('Start new sandboxes here');
    await waitFor(() => expect(mocked.pin).toHaveBeenLastCalledWith('runner-a'));
    expect(await screen.findByText('New sandboxes start here')).toBeInTheDocument();

    fireEvent.click(await screen.findByRole('button', { name: /Undo/ }));
    await waitFor(() => expect(mocked.pin).toHaveBeenLastCalledWith('runner-b'));
    await waitFor(() =>
      expect(screen.queryByText('New sandboxes start here')).not.toBeInTheDocument(),
    );
  });

  it('takes the offer to undo that away with the page, which would say why it failed', async () => {
    const rows = [host(), host({ host: 'runner-b' })];
    answerPool(pool(rows, 'runner-b'));
    mocked.pin.mockResolvedValueOnce(pool(rows, 'runner-a'));
    vi.stubGlobal('matchMedia', () => ({ matches: true }));
    onTestFinished(() => void vi.unstubAllGlobals());
    render(<Toaster />);
    const { leave } = openServer();

    await chooseAction('Start new sandboxes here');
    const undo = await screen.findByRole('button', { name: /Undo/ });
    await act(async () => leave());
    fireEvent.click(undo);
    expect(mocked.pin).toHaveBeenCalledTimes(1);
  });

  it('cancels a pending removal by putting the host back to work', async () => {
    answerPool(pool([host({ status: 'draining', removal_pending: true, slots_used: 1 })]));
    mocked.undrain.mockResolvedValue(pool([host()]));
    openServer();

    fireEvent.click(await screen.findByRole('button', { name: 'Keep server' }));

    await waitFor(() => expect(mocked.undrain).toHaveBeenCalledWith('runner-a'));
    expect(await screen.findByRole('button', { name: 'Pause' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Keep server' })).not.toBeInTheDocument();
  });

  it.each([
    ['whose agent never reported', { status: 'enrolling', sandbox_runtime: null }],
    ['whose agent cannot run its sandboxes', { sandbox_runtime: null }],
  ])('can forget a server %s, as nothing here can stop it first', async (_, over) => {
    answerPool(pool([host(over)]));
    openServer();
    await chooseAction('Forget server');
    expect(screen.getByRole('button', { name: 'Forget server' })).toBeInTheDocument();
  });

  it('names a deployment drain as an update and offers no way to undo it', async () => {
    answerPool(pool([host({ status: 'draining', drain_fence_active: true, slots_used: 1 })]));
    openServer();

    expect(await screen.findByText('Updating')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Resume' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Keep server' })).not.toBeInTheDocument();
  });

  it('makes the operator confirm before forcing a removing host out, and says why', async () => {
    answerPool(pool([host({ status: 'draining', removal_pending: true, slots_used: 2 })]));
    const confirm = answerConfirmations(false);
    openServer();

    await chooseAction('Remove now');

    await waitFor(() => expect(confirm).toHaveBeenCalledTimes(1));
    // The consequence has to be in the prompt: force ends the host's running
    // turns now, requeueing them or marking a chat lost, and its environment runs fail.
    expect(confirm.mock.calls[0][0]).toMatch(/Removing it now ends the turns.*prebuilds fail/);
    expect(mocked.remove).not.toHaveBeenCalled();

    confirm.mockReturnValue(true);
    mocked.remove.mockResolvedValue(pool([]));
    await chooseAction('Remove now');
    await waitFor(() => expect(mocked.remove).toHaveBeenCalledWith('runner-a', true));
  });

  it('asks before removing a host whose sandboxes cannot move, and removes it only on yes', async () => {
    mocked.remove.mockRejectedValueOnce(
      new APIError('no_move_target', 'No other server can take the sandboxes', 409),
    );
    const confirm = answerConfirmations(false);
    openServer();

    await chooseAction('Remove server');

    await waitFor(() => expect(confirm).toHaveBeenCalledTimes(1));
    expect(confirm.mock.calls[0][0]).toMatch(/cannot continue until it returns/);
    expect(mocked.remove).toHaveBeenCalledTimes(1);

    mocked.remove.mockRejectedValueOnce(
      new APIError('no_move_target', 'No other server can take the sandboxes', 409),
    );
    mocked.remove.mockResolvedValueOnce(pool([]));
    confirm.mockReturnValue(true);
    await chooseAction('Remove server');

    await waitFor(() => expect(mocked.remove).toHaveBeenCalledWith('runner-a', false, true));
  });

  it('says why sandboxes that never move would stay, and removes only on yes', async () => {
    mocked.remove.mockRejectedValueOnce(
      new APIError('cannot_move', 'Some sandboxes have no checkpoint', 409),
    );
    mocked.remove.mockResolvedValueOnce(pool([]));
    const confirm = answerConfirmations();
    openServer();

    await chooseAction('Remove server');

    await waitFor(() => expect(mocked.remove).toHaveBeenCalledWith('runner-a', false, true));
    expect(confirm.mock.calls[0][0]).toMatch(/a checkpoint failed, so they cannot move/);
  });

  it('shows the sandboxes a moving removal cannot move', async () => {
    answerPool(
      pool([
        host({
          status: 'draining',
          removal_pending: true,
          removal_moves_out: true,
          sandboxes_left: 0,
          sandboxes_unmovable: 2,
          slots_used: 0,
        }),
      ]),
    );
    openServer();

    expect(
      await screen.findByText(
        'Moving out: 0 sandboxes, 0 turns or environment runs left; 2 cannot move, remove again to leave them',
      ),
    ).toBeInTheDocument();
  });
});

describe('what a server runs and how full it is', () => {
  it('reports load, quota and retained sandboxes beside the status', async () => {
    answerPool(
      pool([
        host({
          slots_used: 2,
          slots_total: 3,
          capacity: capacity(),
        }),
      ]),
    );
    openServer();

    await serverShown();
    expect(screen.getByText('2 / 3 in use')).toBeInTheDocument();
    expect(screen.getByText('1 free')).toBeInTheDocument();
    expect(screen.getByText('37%')).toBeInTheDocument();
    expect(screen.getByText('32 logical CPUs')).toBeInTheDocument();
    expect(screen.getByText('33% · 42 / 128 GiB')).toBeInTheDocument();
    expect(screen.getByText('86 GiB available')).toBeInTheDocument();
    // Storage sits between memory and the sandbox count, on the same
    // observation: 335 / (335 + 650) is 34.01%, and the table rounds it up
    // where the two figures beside it round to nearest.
    expect(screen.getByText('35% · 335 / 1000 GiB')).toBeInTheDocument();
    expect(screen.getByText('650 GiB available')).toBeInTheDocument();
    expect(within(screen.getByLabelText('Work')).getByText('3 running · 7 stopped')).toBeVisible();
    // Sampling age and heartbeat age are both implementation details, not
    // fleet facts that need a permanent column.
    expect(screen.queryByText('12s ago')).not.toBeInTheDocument();
    expect(screen.queryByText('Observed')).not.toBeInTheDocument();
    expect(screen.queryByRole('columnheader', { name: /heartbeat|reported|seen/i })).toBeNull();
    // Each load figure carries a bar on the chart's own 0-100 scale, so the
    // fleet is read down the column without reading the numbers. The bar is
    // the unrounded reading, which is why it is not 37.
    expect(
      screen.getByText('37%').closest('div')!.querySelector('span[aria-hidden] > span'),
    ).toHaveStyle({ width: '37.24%' });
    expect(
      screen
        .getByText('35% · 335 / 1000 GiB')
        .closest('div')!
        .querySelector('span[aria-hidden] > span'),
    ).toHaveStyle({ width: `${100 * (335 / 985)}%` });
  });

  it('asks a host for a number of turns and shows it as applying until the host confirms', async () => {
    answerPool(pool([host({ slots_total: 4, slots_used: 1 })]));
    mocked.slots.mockResolvedValue(
      pool([host({ slots_total: 4, slots_used: 1, slots_desired: 6 })]),
    );
    const { showTab } = openServer('runner-a', 'settings');

    const input = await screen.findByLabelText('Turns at once for runner-a');
    // Pre-filled with what the host runs, so Apply without typing asks for
    // what is already true rather than for a surprise.
    expect(input).toHaveValue(4);
    fireEvent.change(input, { target: { value: '6' } });
    fireEvent.click(screen.getByRole('button', { name: 'Apply' }));

    await waitFor(() => expect(mocked.slots).toHaveBeenCalledWith('runner-a', 6));
    // The host's own number still bounds the ceiling until it confirms, and
    // the page says the saved one is on its way rather than in force.
    expect(await screen.findByText('1 / 4 in use · 3 free · applying 6')).toBeInTheDocument();
    // That is the whole confirmation: no banner restates it.
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
    showTab('overview');
    expect(screen.getByText('1 / 4 in use')).toBeVisible();
    expect(screen.getByText('3 free · applying 6')).toBeVisible();
    // The mechanics (heartbeats, when raising applies) stay on hover, not
    // on the page.
    expect(screen.queryByText(/next heartbeat/)).not.toBeInTheDocument();
    expect(screen.getByText('1 / 4 in use').closest('div')).toHaveAttribute(
      'title',
      expect.stringContaining('next heartbeat'),
    );
  });

  it('keeps autoscaler-managed slot capacity visible without a manual editor', async () => {
    answerPool(pool([host({ slots_total: 4, slots_used: 1 })]), [
      managed({
        name: 'Autoscaled CloudLab',
        blocked_reasons: [
          {
            code: 'autoscaling_managed',
            message: 'Lifecycle is managed by CloudLab autoscaling.',
          },
        ],
      }),
    ]);
    openServer('resource-a', 'settings');

    const explanation = await screen.findByText('Set by auto-scaling');
    expect(screen.getByText('1 / 4 in use · 3 free')).toBeVisible();
    expect(explanation).toBeVisible();
    expect(screen.queryByLabelText('Turns at once for runner-a')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Apply' })).not.toBeInTheDocument();
    expect(mocked.slots).not.toHaveBeenCalled();
  });

  it('refuses a number outside the protocol bounds without asking the control plane', async () => {
    openServer('runner-a', 'settings');

    const input = await screen.findByLabelText('Turns at once for runner-a');
    fireEvent.change(input, { target: { value: '1' } });
    fireEvent.click(screen.getByRole('button', { name: 'Apply' }));
    fireEvent.change(input, { target: { value: '129' } });
    fireEvent.click(screen.getByRole('button', { name: 'Apply' }));

    expect(mocked.slots).not.toHaveBeenCalled();
  });

  it('counts turns finishing above a limit that came down', async () => {
    answerPool(pool([host({ slots_total: 5, slots_used: 5, slots_desired: 2 })]));
    const { showTab } = openServer();

    await serverShown();
    expect(screen.getByText('5 / 2 in use')).toBeInTheDocument();
    expect(screen.getByText('0 free · applying 2 · 3 finishing')).toBeInTheDocument();
    // No reset: the saved number is simply the number the host is asked for.
    showTab('settings');
    expect(screen.getByLabelText('Turns at once for runner-a')).toHaveValue(2);
    expect(screen.queryByRole('button', { name: 'Host default' })).not.toBeInTheDocument();
  });

  it.each([
    ['not claiming', { launch_error: '3 turns in a row could not be started (image is broken)' }],
    ['no new chats', { new_sandbox_error: 'sandbox storage has 900 MiB available' }],
  ])('shows why a host with room is %s', async (note, reported) => {
    answerPool(pool([host({ slots_total: 3, slots_used: 0, ...reported })]));
    openServer();

    await serverShown();
    expect(screen.getByText(`3 free · ${note}`)).toBeInTheDocument();
    const [reason] = Object.values(reported);
    expect(await screen.findByRole('alert')).toHaveTextContent(reason);
  });

  it.each([
    ['warns about', true],
    ['says nothing of', false],
  ])('%s a server where one sandbox can fill the disk: %s', async (_what, unbounded) => {
    answerPool(pool([host({ untrusted_without_disk_quota: unbounded })]));
    openServer();

    await serverShown();
    const warning = screen.queryByText('No container disk quota');
    if (!unbounded) {
      expect(warning).not.toBeInTheDocument();
      return;
    }
    expect(warning).toHaveAttribute('role', 'status');
    expect(warning?.getAttribute('title')).toContain('Set Container disk above 0');
  });

  it('draws a host whose optional pool fields are all null or empty', async () => {
    answerPool(
      pool([host({ enrolled: false, capabilities: [], slots_total: null, runner_version: null })]),
    );
    openServer();

    await serverShown();
    // No ceiling declared: the quota says so instead of inventing a free count.
    expect(screen.getByText('Limit not set')).toBeInTheDocument();
    expect(screen.queryByText(/free/)).not.toBeInTheDocument();
  });

  it('shows only the Kata environment of a server with several, and acts on that one', async () => {
    const gpuBox = (over: Record<string, unknown>) =>
      host({ labels: { physical_host: 'gpu-box' }, slots_total: 3, ...over });
    answerPool(
      pool(
        [
          gpuBox({ host: 'gpu-box', sandbox_runtime: 'runc' }),
          gpuBox({ host: 'gpu-box-kata', active: true }),
        ],
        'gpu-box-kata',
      ),
    );
    openServer('gpu-box-kata');

    await serverShown('gpu-box');
    expect(screen.getByText('0 / 3 in use')).toBeInTheDocument();
    expect(screen.getByText('3 free')).toBeInTheDocument();
    expect(screen.queryByText('Execution environment')).not.toBeInTheDocument();
    expect(screen.queryByText('Standard (runc)')).not.toBeInTheDocument();
    mocked.remove.mockResolvedValue(pool([]));
    await chooseAction('Remove server');
    await waitFor(() => expect(mocked.remove).toHaveBeenCalledWith('gpu-box-kata', false));
  });
});
