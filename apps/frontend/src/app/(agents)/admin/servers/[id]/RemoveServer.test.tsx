// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import * as api from '@/lib/api/compute';
import { APIError } from '@/lib/utils/errors';
import { nodeAddress, serverHost, typeServerName } from '@/test/compute';

import { answerPool, host, managed, mocked, pool, resetCalls, snapshot } from '../poolTestFixtures';
import { chooseAction, openServer, serverShown } from './serverPageTestFixtures';

const router = vi.hoisted(() => ({ push: vi.fn(), replace: vi.fn() }));
const toast = vi.hoisted(() => ({ success: vi.fn(), dismiss: vi.fn() }));
vi.mock('react-hot-toast', () => ({ default: toast }));
vi.mock('next/navigation', () => ({ useRouter: () => router }));
vi.mock('@/components/providers', () => ({
  useAuth: () => ({ state: { user: { id: 'admin' } } }),
}));
vi.mock('@/lib/api/adminSettings', () => ({
  getAgentAdminSettings: async () => ({ setup: { required: false, groups: [] } }),
}));
vi.mock('@/lib/api/admin', { spy: true });
vi.mock('@/lib/api/compute', { spy: true });

const NAME = 'CloudLab experiment';
const GONE = 'The machine is gone. Lose what is only on it.';
const refused = (code: string, message = `refused: ${code}`) => new APIError(code, message, 409);
const removeServer = vi.mocked(api.removeComputeServer);

beforeEach(() => {
  resetCalls();
  for (const spy of [router.push, router.replace, toast.success]) spy.mockReset();
  removeServer.mockReset().mockRejectedValue(new Error('This test answers no such request'));
});
afterEach(cleanup);

/** Opens the dialog of the server's menu and types its name. */
async function open(name: string, title = `Remove ${name}?`) {
  await chooseAction('Remove server');
  const element = screen.getByRole('dialog', { name: title });
  expect(within(element).getByLabelText(`Type ${name} to confirm`)).toHaveFocus();
  typeServerName(element, name);
  return within(element);
}

/** Whether the dialog says it now: what it says in the other case keeps its room, unseen. */
const said = (words: RegExp) =>
  screen.queryAllByText(words).some((item) => !item.closest('[aria-hidden="true"]'));

const press = (dialog: ReturnType<typeof within>, name: string) =>
  fireEvent.click(dialog.getByRole('button', { name }));

describe('a server that answers', () => {
  it('lists what is on it, asks for its name, and is removed once its turns finish', async () => {
    answerPool(pool([host({ slots_used: 2 })]));
    mocked.remove.mockResolvedValue(
      pool([host({ status: 'draining', removal_pending: true, slots_used: 2 })]),
    );
    openServer();
    await chooseAction('Remove server');
    const element = screen.getByRole('dialog', { name: 'Remove runner-a?' });
    const dialog = within(element);
    expect(dialog.getByText('2, waited for')).toBeInTheDocument();
    expect(dialog.getByText('The machine and its files stay as they are.')).toBeInTheDocument();
    expect(dialog.queryByRole('checkbox')).not.toBeInTheDocument();
    expect(dialog.getByRole('button', { name: 'Remove' })).toBeDisabled();
    typeServerName(element, 'runner-a');
    press(dialog, 'Remove');
    press(dialog, 'Remove');

    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(mocked.remove).toHaveBeenCalledExactlyOnceWith('runner-a', false);
    expect(screen.getByText('Removing')).toBeInTheDocument();
    expect(screen.getByText('2 turns or environment runs left')).toBeInTheDocument();
    expect(mocked.pin).not.toHaveBeenCalled();
    expect(router.replace).not.toHaveBeenCalled();
  });

  it('leaves for the list once a server added by hand is removed', async () => {
    mocked.remove.mockResolvedValue(pool([host({ status: 'disabled' })]));
    openServer();
    press(await open('runner-a'), 'Remove');
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith('/admin/servers'));
    expect(toast.success).toHaveBeenCalledWith('runner-a removed');
    expect(mocked.forget).not.toHaveBeenCalled();
  });

  it('keeps the page of a managed one, whose machine is still to be released', async () => {
    answerPool(pool([host()]), [managed()]);
    mocked.remove.mockResolvedValue(pool([host({ status: 'disabled' })]));
    openServer('resource-a');
    const dialog = await open(NAME);
    expect(dialog.getByText(/Release it to give them back/)).toBeInTheDocument();
    press(dialog, 'Remove');
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith(`${NAME} removed`));
    expect(router.replace).not.toHaveBeenCalled();
    expect(removeServer).not.toHaveBeenCalled();
  });

  it.each([
    ['no_move_target', /No other server can take its sandboxes now/],
    ['cannot_move', /a checkpoint failed. The others still move first/],
  ])('goes on after %s only once leaving the sandboxes is agreed to', async (code, words) => {
    mocked.remove.mockRejectedValueOnce(refused(code));
    openServer();
    const dialog = await open('runner-a');
    press(dialog, 'Remove');
    expect(await dialog.findByRole('alert')).toHaveTextContent(words);
    expect(dialog.getByRole('button', { name: 'Remove anyway' })).toBeDisabled();

    mocked.remove.mockResolvedValueOnce(pool([host({ status: 'disabled' })]));
    fireEvent.click(dialog.getByRole('checkbox', { name: /Leave them on it/ }));
    press(dialog, 'Remove anyway');
    await waitFor(() => expect(mocked.remove).toHaveBeenLastCalledWith('runner-a', false, true));
    expect(mocked.remove).toHaveBeenCalledTimes(2);
  });

  it('can be taken from a deployment that holds it, once that is agreed to', async () => {
    answerPool(pool([host({ status: 'draining', drain_fence_active: true })]));
    mocked.remove.mockRejectedValueOnce(refused('deployment_drain_active'));
    openServer();
    const dialog = await open('runner-a');
    press(dialog, 'Remove');
    expect(await dialog.findByRole('alert')).toHaveTextContent('A deployment is updating it.');
    mocked.remove.mockResolvedValueOnce(pool([host({ status: 'disabled' })]));
    fireEvent.click(dialog.getByRole('checkbox', { name: /Do not wait/ }));
    press(dialog, 'Remove anyway');
    await waitFor(() => expect(mocked.remove).toHaveBeenLastCalledWith('runner-a', true));
  });

  it('says what ends when a removal under way is not waited for', async () => {
    answerPool(
      pool([host({ status: 'draining', removal_pending: true, slots_used: 2, sandboxes_left: 1 })]),
    );
    mocked.remove.mockResolvedValue(pool([host({ status: 'disabled' })]));
    openServer();
    const dialog = await open('runner-a', 'Remove runner-a now?');
    expect(dialog.getByText('2, ended now')).toBeInTheDocument();
    expect(dialog.getByText(/marked lost.*prebuilds fail.*not yet moved stay/)).toBeInTheDocument();
    press(dialog, 'Remove now');
    await waitFor(() => expect(mocked.remove).toHaveBeenCalledWith('runner-a', true));
  });
});

describe('a server of several hosts', () => {
  const box = { labels: { physical_host: 'gpu-box' } };
  const runc = host({ ...box, host: 'gpu-box', sandbox_runtime: 'runc' });
  const kata = host({ ...box, host: 'gpu-box-kata' });

  it('is removed whole, and goes on with the host that was refused', async () => {
    answerPool(pool([runc, kata]));
    mocked.remove
      .mockResolvedValueOnce(pool([{ ...runc, status: 'disabled' }, kata]))
      .mockRejectedValueOnce(refused('cannot_move'));
    openServer('gpu-box-kata');
    const dialog = await open('gpu-box');
    expect(dialog.getByText('gpu-box, gpu-box-kata')).toBeInTheDocument();
    press(dialog, 'Remove');
    expect(await dialog.findByRole('alert')).toHaveTextContent(
      '1 of 2 hosts are removed. gpu-box-kata: Some of its sandboxes',
    );
    mocked.remove.mockResolvedValueOnce(
      pool([
        { ...runc, status: 'disabled' },
        { ...kata, status: 'disabled' },
      ]),
    );
    fireEvent.click(dialog.getByRole('checkbox'));
    press(dialog, 'Remove anyway');
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('gpu-box removed'));
    expect(mocked.remove.mock.calls).toEqual([
      ['gpu-box', false],
      ['gpu-box-kata', false],
      ['gpu-box-kata', false, true],
    ]);
  });

  it('removes one node of several, and leaves the server', async () => {
    const nodes = ['a', 'b'].map((id) => ({
      ...nodeAddress,
      id: `node-${id}`,
      name: `node ${id}`,
      hosts: [`runner-${id}`],
    }));
    answerPool(pool([host(), host({ host: 'runner-b' })]), [managed({ nodes })]);
    mocked.remove.mockResolvedValue(
      pool([host({ status: 'disabled' }), host({ host: 'runner-b' })]),
    );
    openServer('resource-a');
    fireEvent.click(await screen.findByRole('button', { name: 'Remove node' }));
    const element = screen.getByRole('dialog', { name: 'Remove node runner-a?' });
    expect(element).toHaveTextContent('The server and its other nodes stay.');
    typeServerName(element, 'runner-a');
    press(within(element), 'Remove');
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('runner-a removed'));
    expect(mocked.remove).toHaveBeenCalledExactlyOnceWith('runner-a', false);
    expect(router.replace).not.toHaveBeenCalled();
  });
});

describe('a server that does not answer', () => {
  it.each([
    ['offline', { status: 'offline' }],
    ['never reported', { status: 'enrolling' }],
    ['went silent while paused', { status: 'draining', seconds_since_seen: 601 }],
  ])('is not waited for: %s', async (_, over) => {
    answerPool(pool([host({ ...over, slots_used: 1 })]));
    mocked.remove.mockResolvedValue(pool([host({ status: 'disabled' })]));
    openServer();
    const dialog = await open('runner-a');
    expect(dialog.getByText(/It does not answer/)).toBeInTheDocument();
    expect(dialog.getByRole('checkbox', { name: GONE })).not.toBeChecked();
    press(dialog, 'Remove anyway');
    await waitFor(() => expect(mocked.remove).toHaveBeenCalledExactlyOnceWith('runner-a', true));
    expect(mocked.forget).not.toHaveBeenCalled();
  });

  it('ends a managed one on the word that its machine is gone', async () => {
    answerPool(pool([host({ status: 'offline' })]), [managed()]);
    removeServer.mockResolvedValue({ removed: true });
    openServer('resource-a');
    const dialog = await open(NAME);
    expect(said(/Nothing is released at cloudlab/)).toBe(false);
    expect(said(/lease stay at cloudlab/)).toBe(true);
    fireEvent.click(dialog.getByRole('checkbox', { name: GONE }));
    expect(said(/Nothing is released at cloudlab/)).toBe(true);
    expect(said(/lease stay at cloudlab/)).toBe(false);
    press(dialog, 'Remove anyway');
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith('/admin/servers'));
    expect(removeServer).toHaveBeenCalledExactlyOnceWith('resource-a', 2, { force: true });
    expect(mocked.remove).not.toHaveBeenCalled();
  });

  it('says what is lost, in the place of what waits, once its machine is said to be gone', async () => {
    const offline = pool([host({ status: 'offline' })]);
    answerPool(offline);
    vi.mocked(api.getComputeServers).mockResolvedValue(
      snapshot({ hosts: [serverHost('runner-a', 'offline', { retained_groups: 2 })] }),
    );
    openServer();
    const dialog = await open('runner-a');
    const [waits, stay] = [/The others wait until it returns/, /its files stay as they are/];
    const lost = /The files of the others are lost.*until you delete those sandboxes/;
    expect([waits, stay, lost].map(said)).toEqual([true, true, false]);
    fireEvent.click(dialog.getByRole('checkbox', { name: GONE }));
    expect([waits, stay, lost].map(said)).toEqual([false, false, true]);
  });

  it('speaks of no sandbox where there is none', async () => {
    answerPool(pool([host({ status: 'offline' })]));
    vi.mocked(api.getComputeServers).mockResolvedValue(
      snapshot({ hosts: [serverHost('runner-a', 'offline', { retained_groups: 0 })] }),
    );
    openServer();
    const dialog = await open('runner-a');
    fireEvent.click(dialog.getByRole('checkbox', { name: GONE }));
    expect(dialog.queryByText(/checkpoint|those sandboxes/)).not.toBeInTheDocument();
    expect(said(/goes off the list/)).toBe(true);
  });

  it('forgets one added by hand whose machine is gone, or says what keeps its record', async () => {
    answerPool(pool([host({ status: 'offline' })]));
    mocked.remove.mockResolvedValue(pool([host({ status: 'disabled' })]));
    mocked.forget.mockRejectedValueOnce(refused('retained_groups_present'));
    openServer();
    const dialog = await open('runner-a');
    fireEvent.click(dialog.getByRole('checkbox', { name: GONE }));
    press(dialog, 'Remove anyway');
    expect(await dialog.findByRole('alert')).toHaveTextContent(
      'The server is removed, and its record is kept. Sandboxes are still kept on it.',
    );
    expect(dialog.getByRole('link', { name: 'Open sandboxes' })).toHaveAttribute(
      'href',
      '/admin/sandboxes?state=all&host=runner-a',
    );
    mocked.forget.mockResolvedValueOnce(pool([]));
    press(dialog, 'Remove anyway');
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith('/admin/servers'));
    expect(mocked.remove).toHaveBeenCalledExactlyOnceWith('runner-a', true);
  });

  it('names a host that still reports, and offers the release', async () => {
    answerPool(pool([host({ status: 'offline' })]), [managed()]);
    removeServer.mockRejectedValue(refused('host_still_reporting'));
    openServer('resource-a');
    const dialog = await open(NAME);
    fireEvent.click(dialog.getByRole('checkbox', { name: GONE }));
    press(dialog, 'Remove anyway');
    expect(await dialog.findByRole('alert')).toHaveTextContent('within the last 10 minutes');
    press(dialog, 'Release server');
    expect(screen.getByRole('dialog', { name: `Release ${NAME}?` })).toBeInTheDocument();
  });

  it('goes on with an ordinary removal once the server is recorded as gone', async () => {
    answerPool(pool([host({ status: 'offline' })]), [managed()]);
    removeServer.mockRejectedValueOnce(
      refused('server_ended_records_kept', 'The server is now recorded as gone.'),
    );
    openServer('resource-a');
    const dialog = await open(NAME);
    fireEvent.click(dialog.getByRole('checkbox', { name: GONE }));
    press(dialog, 'Remove anyway');
    expect(await dialog.findByRole('alert')).toHaveTextContent('now recorded as gone');
    expect(dialog.queryByRole('checkbox')).not.toBeInTheDocument();
    removeServer.mockResolvedValueOnce({ removed: true });
    press(dialog, 'Remove anyway');
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith('/admin/servers'));
    expect(removeServer).toHaveBeenLastCalledWith('resource-a', 2);
    expect(mocked.remove).not.toHaveBeenCalled();
  });
});

describe('a server without a host at work', () => {
  it.each([
    [
      'whose agent never came up',
      { nodes: [{ ...nodeAddress, id: 'node-a', name: 'node 1', hosts: [] }] },
      GONE,
    ],
    [
      'without an answer to its creation',
      { state: 'unknown', external_id: null, nodes: [] },
      'I will look for its machine at cloudlab and delete it there.',
    ],
  ])('can be ended from the start: %s', async (_, over, statement) => {
    answerPool(pool([]), [managed(over)]);
    removeServer.mockResolvedValue({ removed: true });
    openServer('resource-a');
    const dialog = await open(NAME);
    fireEvent.click(dialog.getByRole('checkbox', { name: statement }));
    press(dialog, 'Remove');
    await waitFor(() =>
      expect(removeServer).toHaveBeenCalledExactlyOnceWith('resource-a', 2, { force: true }),
    );
  });

  it('stops freeing what a server never created had set aside, only once that holds it', async () => {
    answerPool(pool([]), [managed({ state: 'absent', external_id: null, nodes: [] })]);
    removeServer.mockRejectedValueOnce(refused('external_operation_unresolved'));
    openServer('resource-a');
    const dialog = await open(NAME);
    expect(dialog.queryByRole('checkbox')).not.toBeInTheDocument();
    press(dialog, 'Remove');
    fireEvent.click(await dialog.findByRole('checkbox', { name: /Stop freeing it/ }));
    expect(dialog.getByText(/public IP address or a lease may stay/)).toBeInTheDocument();
    removeServer.mockResolvedValueOnce({ removed: true });
    press(dialog, 'Remove');
    await waitFor(() =>
      expect(removeServer).toHaveBeenLastCalledWith('resource-a', 2, { force: true }),
    );
  });

  it('takes an attached one off the list, which has no release', async () => {
    answerPool(pool([host({ status: 'disabled' })]), [
      managed({ provider_id: 'existing_ssh', allowed_actions: ['remove'], expires_at: null }),
    ]);
    removeServer.mockResolvedValue({ removed: true });
    openServer('resource-a');
    const dialog = await open(NAME);
    expect(dialog.getByText('The machine and its files stay as they are.')).toBeInTheDocument();
    press(dialog, 'Remove');
    await waitFor(() => expect(removeServer).toHaveBeenCalledExactlyOnceWith('resource-a', 2));
  });

  it('starts new sandboxes elsewhere when they start on it, then goes on', async () => {
    const gone = host({ status: 'disabled' });
    answerPool(pool([gone], 'runner-a'));
    mocked.forget.mockRejectedValueOnce(refused('placement_pinned'));
    mocked.pin.mockResolvedValue(pool([gone]));
    openServer();
    const dialog = await open('runner-a');
    press(dialog, 'Remove');
    fireEvent.click(
      await dialog.findByRole('button', { name: 'Start new sandboxes on any server' }),
    );
    await waitFor(() => expect(dialog.queryByRole('alert')).not.toBeInTheDocument());
    expect(mocked.pin).toHaveBeenCalledWith(null);
    // Gone already: the answer to an earlier try was lost.
    mocked.forget.mockRejectedValueOnce(new APIError('UNKNOWN_ERROR', 'Unknown host', 404));
    press(dialog, 'Remove');
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith('/admin/servers'));
  });
});

it('never turns a yes to stopping a server into one to forgetting it', async () => {
  openServer();
  const dialog = await open('runner-a');
  answerPool(pool([host({ status: 'disabled' })]));
  await act(async () => void window.dispatchEvent(new Event('focus')));
  await serverShown('runner-a');
  mocked.remove.mockResolvedValue(pool([host({ status: 'disabled' })]));
  press(dialog, 'Remove');
  await waitFor(() => expect(mocked.remove).toHaveBeenCalledWith('runner-a', false));
  expect(mocked.forget).not.toHaveBeenCalled();
});
