// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { Toaster } from 'react-hot-toast';
import { afterEach, beforeEach, describe, expect, it, onTestFinished, vi } from 'vitest';

import { chooseOption } from '@/components/ui/__tests__/select';
import { getComputeServers } from '@/lib/api/compute';
import { nodeAddress, serverHost } from '@/test/compute';
import { answerConfirmations } from '@/test/dialogs';

import {
  answerPool,
  capacity,
  host,
  managed,
  mocked,
  pool,
  resetCalls,
  snapshot,
} from '../poolTestFixtures';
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
  it('pauses a server and lets it take turns again, each at once', async () => {
    mocked.drain.mockResolvedValue(pool([host({ status: 'draining' })]));
    mocked.undrain.mockResolvedValue(pool([host()]));
    const confirm = answerConfirmations();
    openServer();

    fireEvent.click(await screen.findByRole('button', { name: 'Pause' }));
    await waitFor(() => expect(mocked.drain).toHaveBeenCalledWith('runner-a'));
    expect(await screen.findByText('Paused')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Server actions' }));
    expect(screen.getByRole('menuitem', { name: 'Remove server' })).toBeInTheDocument();
    // It is beside the menu already.
    expect(screen.queryByRole('menuitem', { name: 'Resume' })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Server actions' }));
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
    const PAIR = ['box-1', 'box-2'];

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

    it.each([
      ['added by hand', []],
      ['managed', [managed({ nodes: [{ ...nodeAddress, id: 'n', name: 'n', hosts: PAIR }] })]],
    ])('is paused, with the way back in place, while the other updates: %s', async (_, owners) => {
      const UPDATING = { status: 'draining', drain_fence_active: true };
      answerPool(pair(UPDATING), owners);
      mocked.drain.mockResolvedValue(pair(UPDATING, PAUSED));
      openServer('box-2');

      const button = await screen.findByRole('button', { name: 'Pause' });
      button.focus();
      fireEvent.click(button);
      expect(await screen.findByRole('button', { name: 'Resume' })).toHaveFocus();
      expect(screen.getByText('Paused')).toBeInTheDocument();
      expect(screen.queryByText('Updating')).not.toBeInTheDocument();
      expect(mocked.drain.mock.calls).toEqual([['box-2']]);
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

  it('pauses the one machine of a group that has a host under its own name', async () => {
    const [node] = managed().nodes;
    answerPool(pool([host({ labels: { physical_host: 'machine-1' } })]), [
      managed({ nodes: [node, { ...node, id: 'node-b', name: 'node 2', hosts: [] }] }),
    ]);
    openServer('resource-a');
    await serverShown('CloudLab experiment');
    const [pause, ...others] = screen.getAllByRole('button', { name: 'Pause' });
    expect(others).toEqual([]);
    // Under the tabs, beside the name of the machine.
    expect(screen.getByRole('banner')).not.toContainElement(pause);
    expect(screen.getAllByLabelText('Node')[0]).toHaveTextContent('machine-1');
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

  it('names a deployment drain as an update and offers no way to undo it', async () => {
    answerPool(pool([host({ status: 'draining', drain_fence_active: true, slots_used: 1 })]));
    openServer();

    expect(await screen.findByText('Updating')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Resume' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Keep server' })).not.toBeInTheDocument();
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

  it('counts the sandboxes as the Sandboxes page does, beside the containers it reports', async () => {
    const own = host({ capacity: capacity() });
    answerPool(pool([own]));
    vi.mocked(getComputeServers).mockResolvedValue(
      snapshot({
        hosts: [
          // Three never started, so that no page lists them.
          serverHost(own.host, 'online', {
            last_heartbeat_at: own.last_heartbeat_at,
            retained_groups: 8,
            running_sandboxes: 1,
            stopped_sandboxes: 4,
          }),
        ],
      }),
    );
    openServer();
    await serverShown();
    const fact = (name: string) =>
      within(screen.getByLabelText('Work')).getByText(name).nextElementSibling;
    expect(fact('Sandboxes')).toHaveTextContent(/^1 running · 4 stopped$/);
    expect(fact('Containers')).toHaveTextContent(/^3 running · 7 stopped$/);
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

  const twoNodes = () =>
    answerPool(pool([host(), host({ host: 'runner-b' })]), [
      managed({
        nodes: ['runner-a', 'runner-b'].map((id) => ({
          ...nodeAddress,
          id,
          name: id,
          hosts: [id],
        })),
      }),
    ]);

  it('opens on the node whose host the address names', async () => {
    twoNodes();
    openServer('runner-b', 'settings');
    await serverShown('CloudLab experiment');
    expect(
      screen.getByRole('spinbutton', { name: 'Turns at once for runner-b' }),
    ).toBeInTheDocument();
  });

  it('keeps a number typed for one node while another is shown', async () => {
    twoNodes();
    openServer('resource-a', 'settings');
    await serverShown('CloudLab experiment');
    const node = () =>
      screen
        .getAllByRole('combobox', { name: 'Node' })
        .find((item) => !item.closest('[hidden]')) as HTMLElement;
    const turns = (name: string) =>
      screen.getByRole('spinbutton', { name: `Turns at once for ${name}` });
    fireEvent.change(turns('runner-a'), { target: { value: '9' } });
    chooseOption(node(), 'runner-b');
    expect(turns('runner-b')).toHaveValue(4);
    expect(screen.queryByRole('spinbutton', { name: /for runner-a/ })).not.toBeInTheDocument();
    chooseOption(node(), 'runner-a');
    expect(turns('runner-a')).toHaveValue(9);
  });

  it.each(['overview', 'settings'] as const)(
    'says why a host that reports takes no turns: %s',
    async (tab) => {
      answerPool(pool([host({ sandbox_runtime: 'runc' })]));
      openServer('runner-a', tab);
      await serverShown();
      expect(screen.getAllByText(/Its agent reports, but it does not run/)).not.toHaveLength(0);
      expect(screen.queryByText('No agent reports from this server.')).not.toBeInTheDocument();
    },
  );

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
    expect(warning?.getAttribute('title')).toContain('Set Disk above 0');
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

  it('shows only the Kata environment of a server with several', async () => {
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
  });
});
