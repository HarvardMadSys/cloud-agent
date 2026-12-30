// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import * as api from '@/lib/api/compute';
import type { ComputeOperation } from '@/lib/api/compute';
import { APIError } from '@/lib/utils/errors';
import { nodeAddress, operationFields, serverHost, typeServerName } from '@/test/compute';

import {
  answerPool,
  host,
  managed,
  mocked,
  OBSERVED_AT,
  pool,
  resetCalls,
  setDocumentHidden,
  snapshot,
} from '../poolTestFixtures';
import { chooseAction, openServer, removalRead, serverShown } from './serverPageTestFixtures';

const router = vi.hoisted(() => ({ push: vi.fn(), replace: vi.fn() }));
const toast = vi.hoisted(() => ({ success: vi.fn(), dismiss: vi.fn(), remove: vi.fn() }));
vi.mock('react-hot-toast', () => ({ default: toast }));
vi.mock('next/navigation', () => ({ useRouter: () => router }));
vi.mock('@/components/providers', () => ({
  useAuth: () => ({ state: { user: { id: 'admin' } } }),
}));
vi.mock('@/lib/api/adminConfiguration', () => ({
  getConfiguration: async () => ({ setup: { required: false, groups: [] } }),
}));
vi.mock('@/lib/api/admin', { spy: true });
vi.mock('@/lib/api/compute', { spy: true });

const NAME = 'CloudLab experiment';
/** Long enough for its machine to be gone. */
const SILENT = { seconds_since_seen: 601 };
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

/** The provider was asked for the machine and does not find it. */
const notFound = (kind = 'inspect', over: Partial<ComputeOperation> = {}): ComputeOperation => ({
  ...operationFields,
  id: `operation-${kind}`,
  request_id: `request-${kind}`,
  kind,
  allocation_id: 'resource-a',
  state: 'blocked',
  step: 'observe',
  message: 'The experiment no longer exists',
  created_at: '2026-12-01T00:00:00Z',
  updated_at: '2026-12-01T00:00:00Z',
  blocked_reasons: [{ code: 'not_found', message: 'The experiment no longer exists' }],
  allowed_actions: [],
  ...over,
});
const answerOperations = (...operations: ComputeOperation[]) =>
  vi.mocked(api.getComputeOperations).mockResolvedValue({ operations });

/** Whether the dialog says it now: what it says in the other case keeps its room, unseen. */
const said = (words: RegExp) =>
  screen.queryAllByText(words).some((item) => !item.closest('[aria-hidden="true"]'));

/** Leaves the page and returns to it, which reads the pool again. */
const comeBack = () =>
  act(async () => {
    for (const hidden of [true, false]) {
      setDocumentHidden(hidden);
      document.dispatchEvent(new Event('visibilitychange'));
    }
  });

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
    expect(
      dialog.getByText(/its files stay as they are. Once removed it cannot come back/),
    ).toBeInTheDocument();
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
    ['no_move_target', /Add another server first/, /until another server joins/],
    ['checkpoints_off', /Checkpoints are off, .* Turn them on first/, /until checkpoints are on/],
    ['settings_not_applied', /Try again in a minute/, /Leave them on it/],
    ['cannot_move', /fell silent while they ran. The others still move first/, /Leave them on it/],
  ])('goes on after %s only once what follows is agreed to', async (code, words, agreement) => {
    mocked.remove.mockRejectedValueOnce(refused(code));
    openServer();
    const dialog = await open('runner-a');
    press(dialog, 'Remove');
    expect(await dialog.findByRole('alert')).toHaveTextContent(words);
    expect(dialog.getByRole('button', { name: 'Remove anyway' })).toBeDisabled();

    mocked.remove.mockResolvedValueOnce(pool([host({ status: 'disabled' })]));
    fireEvent.click(dialog.getByRole('checkbox', { name: agreement }));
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
    await waitFor(() => expect(mocked.remove).toHaveBeenLastCalledWith('runner-a', 'deployment'));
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
    await waitFor(() => expect(mocked.remove).toHaveBeenCalledWith('runner-a', 'now'));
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
    await removalRead();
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
    ['offline', { ...SILENT, status: 'offline' }],
    [
      'was prepared and never came',
      { status: 'enrolling', enrolled: false, last_heartbeat_at: null },
    ],
    ['went silent while paused', { status: 'draining', seconds_since_seen: 601 }],
  ])('is not waited for: %s', async (_, over) => {
    answerPool(pool([host({ ...over, slots_used: 1 })]));
    mocked.remove.mockResolvedValue(pool([host({ status: 'disabled' })]));
    openServer();
    const dialog = await open('runner-a');
    expect(dialog.getByText(/It does not answer/)).toBeInTheDocument();
    expect(dialog.getByRole('checkbox', { name: GONE })).not.toBeChecked();
    press(dialog, 'Remove anyway');
    await waitFor(() => expect(mocked.remove).toHaveBeenCalledExactlyOnceWith('runner-a', 'gone'));
    expect(mocked.forget).not.toHaveBeenCalled();
  });

  it('ends a managed one on the word that its machine is gone', async () => {
    answerPool(pool([host({ ...SILENT, status: 'offline' })]), [managed()]);
    answerOperations(notFound());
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
    const offline = pool([host({ ...SILENT, status: 'offline' })]);
    answerPool(offline);
    vi.mocked(api.getComputeServers).mockResolvedValue(
      snapshot({ hosts: [serverHost('runner-a', 'offline', { retained_groups: 2 })] }),
    );
    openServer();
    const dialog = await open('runner-a');
    const [waits, stay] = [
      /The others wait until it is set up again/,
      /its files stay as they are/,
    ];
    const lost = /The files of the others are lost.*until you delete those sandboxes/;
    expect([waits, stay, lost].map(said)).toEqual([true, true, false]);
    fireEvent.click(dialog.getByRole('checkbox', { name: GONE }));
    expect([waits, stay, lost].map(said)).toEqual([false, false, true]);
  });

  it('speaks of no sandbox where there is none', async () => {
    answerPool(pool([host({ ...SILENT, status: 'offline' })]));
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
    answerPool(pool([host({ ...SILENT, status: 'offline' })]));
    // Removed, it is as silent as before, and every later read says the same of it.
    const removed = pool([host({ ...SILENT, status: 'disabled' })]);
    mocked.remove.mockImplementation(async () => {
      answerPool(removed);
      return removed;
    });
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
    expect(mocked.remove).toHaveBeenCalledExactlyOnceWith('runner-a', 'gone');
  });

  it('names a host that still reports, and offers the release', async () => {
    answerPool(pool([host({ ...SILENT, status: 'offline' })]), [managed()]);
    answerOperations(notFound());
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
    answerPool(pool([host({ ...SILENT, status: 'offline' })]), [managed()]);
    answerOperations(notFound());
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
    press(dialog, 'Remove');
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith('/admin/servers'));
    expect(removeServer).toHaveBeenLastCalledWith('resource-a', 2);
    expect(mocked.remove).not.toHaveBeenCalled();
  });
});

describe('a server without a host at work', () => {
  it.each([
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

describe('a server that changes while its dialog is open', () => {
  const again = async (over: Record<string, unknown>) => {
    answerPool(pool([host(over)]));
    await comeBack();
  };
  /** Its name was dropped, its button waits for it, and what was pressed went nowhere. */
  const asksAgain = async (dialog: ReturnType<typeof within>, words: string, button: string) => {
    await waitFor(() => expect(dialog.getByRole('alert')).toHaveTextContent(words));
    const name = dialog.getByLabelText('Type runner-a to confirm');
    expect(name).toHaveValue('');
    expect(name).toHaveFocus();
    expect(dialog.getByRole('button', { name: button })).toBeDisabled();
    press(dialog, button);
    expect(mocked.remove).not.toHaveBeenCalled();
  };

  it('drops the word that its machine is gone once it reports again, and then waits', async () => {
    answerPool(pool([host({ ...SILENT, status: 'offline' })]));
    openServer();
    const dialog = await open('runner-a');
    fireEvent.click(dialog.getByRole('checkbox', { name: GONE }));
    await again({ status: 'online', slots_used: 3 });
    await asksAgain(dialog, 'It reports again.', 'Remove');
    expect(dialog.queryByRole('checkbox')).not.toBeInTheDocument();
    expect(dialog.queryByText(/does not answer/)).not.toBeInTheDocument();
    expect(dialog.getByText('3, waited for')).toBeInTheDocument();

    mocked.remove.mockResolvedValue(pool([host({ status: 'draining', removal_pending: true })]));
    typeServerName(screen.getByRole('dialog'), 'runner-a');
    press(dialog, 'Remove');
    await waitFor(() => expect(mocked.remove).toHaveBeenCalledExactlyOnceWith('runner-a', false));
    expect(mocked.forget).not.toHaveBeenCalled();
  });

  it('does not force it out unasked either', async () => {
    answerPool(pool([host({ ...SILENT, status: 'offline' })]));
    openServer();
    const dialog = await open('runner-a');
    await again({ status: 'online', slots_used: 3 });
    await asksAgain(dialog, 'It reports again.', 'Remove');
  });

  it('no longer ends its turns once somebody else keeps it', async () => {
    answerPool(pool([host({ status: 'draining', removal_pending: true, slots_used: 2 })]));
    openServer();
    const dialog = await open('runner-a', 'Remove runner-a now?');
    await again({ status: 'online', slots_used: 2 });
    await asksAgain(dialog, 'It is no longer being removed.', 'Remove');
    expect(screen.getByRole('dialog', { name: 'Remove runner-a?' })).toBeInTheDocument();
  });

  it('never turns a yes to stopping it into one to forgetting it', async () => {
    openServer();
    const dialog = await open('runner-a');
    await again({ status: 'disabled' });
    await asksAgain(dialog, 'It changed while this was open.', 'Remove');
    expect(mocked.forget).not.toHaveBeenCalled();
    mocked.forget.mockResolvedValue(pool([]));
    typeServerName(screen.getByRole('dialog'), 'runner-a');
    press(dialog, 'Remove');
    await waitFor(() => expect(mocked.forget).toHaveBeenCalledExactlyOnceWith('runner-a'));
    expect(mocked.remove).not.toHaveBeenCalled();
  });

  it('is asked about as it is now, however old the page is', async () => {
    answerPool(pool([host({ ...SILENT, status: 'offline' })]));
    openServer();
    await serverShown();
    answerPool(pool([host({ slots_used: 3 })]));
    const dialog = await open('runner-a');
    expect(dialog.queryByRole('alert')).not.toBeInTheDocument();
    expect(dialog.getByText('3, waited for')).toBeInTheDocument();
    expect(dialog.queryByRole('checkbox')).not.toBeInTheDocument();
  });

  it('holds its button until the sandboxes were counted', async () => {
    let count = () => {};
    vi.mocked(api.getComputeServers).mockImplementation(
      () =>
        new Promise((resolve) => {
          count = () =>
            resolve(
              snapshot({ hosts: [serverHost('runner-a', 'online', { retained_groups: 4 })] }),
            );
        }),
    );
    openServer();
    await act(async () => count());
    await serverShown();
    fireEvent.click(screen.getByRole('button', { name: 'Server actions' }));
    fireEvent.click(screen.getByRole('menuitem', { name: 'Remove server' }));
    const element = screen.getByRole('dialog');
    typeServerName(element, 'runner-a');
    press(within(element), 'Remove');
    expect(mocked.remove).not.toHaveBeenCalled();
    await act(async () => count());
    await removalRead();
    expect(within(element).getByText('4, moved first')).toBeInTheDocument();
  });
});

it('waits for one that has only missed reports, and says when it last reported', async () => {
  const late = { status: 'offline', seconds_since_seen: 240, slots_used: 1 };
  answerPool(pool([host(late)]));
  mocked.remove.mockResolvedValue(pool([host({ ...late, removal_pending: true })]));
  openServer();
  const dialog = await open('runner-a');
  expect(dialog.getByText(/It last reported 4m ago/)).toBeInTheDocument();
  expect(dialog.queryByRole('checkbox')).not.toBeInTheDocument();
  press(dialog, 'Remove');
  await waitFor(() => expect(mocked.remove).toHaveBeenCalledExactlyOnceWith('runner-a', false));
});

it('waits for one that reported between the reads of the pool and of the servers', async () => {
  const heard = (seconds: number) => new Date(Date.parse(OBSERVED_AT) + seconds * 1000);
  answerPool(pool([host({ ...SILENT, status: 'offline', slots_used: 1 })]));
  vi.mocked(api.getComputeServers).mockResolvedValue(
    snapshot({
      observed_at: heard(30).toISOString(),
      hosts: [serverHost('runner-a', 'draining', { last_heartbeat_at: heard(28).toISOString() })],
    }),
  );
  openServer();
  const dialog = await open('runner-a');
  expect(dialog.getByText('1, waited for')).toBeInTheDocument();
  expect(dialog.queryByText(/does not answer|last reported/)).not.toBeInTheDocument();
  expect(dialog.queryByRole('checkbox')).not.toBeInTheDocument();
});

it('waits for one that registered again and has not reported since', async () => {
  const again = { status: 'enrolling', last_heartbeat_at: null, slots_used: 1 };
  answerPool(pool([host({ ...again, seconds_since_seen: 120 })]));
  openServer();
  const dialog = await open('runner-a');
  expect(dialog.getByText(/It registered 2m ago/)).toBeInTheDocument();
  expect(dialog.getByText('1, waited for')).toBeInTheDocument();
  expect(dialog.queryByRole('checkbox')).not.toBeInTheDocument();
});

describe('the machine of a managed server', () => {
  const REMOVED = pool([host({ ...SILENT, status: 'disabled' })]);

  it('leads to its release while the provider still has it', async () => {
    answerPool(REMOVED, [managed()]);
    openServer('resource-a');
    const dialog = await open(NAME);
    expect(dialog.queryByRole('checkbox')).not.toBeInTheDocument();
    expect(dialog.getByText(/still at cloudlab, and is billed until you/)).toBeInTheDocument();
    press(dialog, 'Release server');
    expect(screen.getByRole('dialog', { name: `Release ${NAME}?` })).toBeInTheDocument();
  });

  const hoursAgo = (hours: number) => new Date(Date.now() - hours * 3_600_000).toISOString();
  it.each<[string, ComputeOperation[], Record<string, unknown>, boolean]>([
    ['the provider does not find it', [notFound()], {}, true],
    [
      'a later look found it',
      [notFound('inspect', { blocked_reasons: [] }), notFound()],
      {},
      false,
    ],
    ['its release was refused', [notFound('retire', { blocked_reasons: [] })], {}, true],
    ['its release is under way', [notFound('retire', { state: 'running' })], {}, false],
    [
      'its release failed a moment ago and is tried again',
      [notFound('retire', { state: 'waiting', created_at: hoursAgo(0.1) })],
      {},
      false,
    ],
    [
      'its release has been tried for hours',
      [notFound('retire', { state: 'waiting', created_at: hoursAgo(3) })],
      {},
      true,
    ],
    [
      'its release is not confirmed yet',
      [
        notFound('retire', {
          state: 'waiting',
          step: 'confirming_release',
          blocked_reasons: [],
          created_at: hoursAgo(0.5),
        }),
      ],
      {},
      false,
    ],
    [
      'its release was accepted and never confirmed',
      [
        notFound('retire', {
          state: 'waiting',
          step: 'confirming_release',
          blocked_reasons: [],
          created_at: hoursAgo(3),
        }),
      ],
      {},
      true,
    ],
    [
      'its release has waited for hours for its turns',
      [
        notFound('retire', {
          state: 'waiting',
          step: 'waiting_for_idle',
          blocked_reasons: [],
          created_at: hoursAgo(3),
        }),
      ],
      {},
      false,
    ],
    [
      'its provider is not set up here any more',
      [],
      {
        allowed_actions: ['remove'],
        blocked_reasons: [{ code: 'provider_unavailable', message: '' }],
      },
      true,
    ],
  ])('may be said to be gone, or not: %s', async (_, operations, over, offered) => {
    answerPool(REMOVED, [managed(over)]);
    answerOperations(...operations);
    openServer('resource-a');
    const dialog = await open(NAME);
    expect(dialog.queryAllByRole('checkbox', { name: GONE })).toHaveLength(offered ? 1 : 0);
  });

  it('is not said to be gone within ten minutes of its last report', async () => {
    answerPool(pool([host({ status: 'disabled' })]), [managed()]);
    answerOperations(notFound());
    openServer('resource-a');
    expect((await open(NAME)).queryByRole('checkbox')).not.toBeInTheDocument();
  });
});

it('says of a host that only drains that it is not removed yet', async () => {
  const box = { labels: { physical_host: 'gpu-box' } };
  const [one, two] = [
    host({ ...box, host: 'gpu-1', slots_used: 1 }),
    host({ ...box, host: 'gpu-2' }),
  ];
  answerPool(pool([one, two]));
  mocked.remove
    .mockImplementationOnce(async () => {
      const after = pool([{ ...one, status: 'draining', removal_pending: true }, two]);
      answerPool(after);
      return after;
    })
    .mockRejectedValueOnce(refused('cannot_move'));
  openServer('gpu-1');
  const dialog = await open('gpu-box');
  press(dialog, 'Remove');
  expect(await dialog.findByRole('alert')).toHaveTextContent(
    '1 of 2 hosts will be removed once their work has ended. gpu-2: Some of its sandboxes',
  );
});

it('goes on after a refusal that an older control plane gives no code', async () => {
  const words = 'runner-a cannot move its sandboxes.';
  mocked.remove
    .mockRejectedValueOnce(refused('UNKNOWN_ERROR', words))
    .mockRejectedValueOnce(refused('UNKNOWN_ERROR', words))
    .mockResolvedValueOnce(pool([host({ status: 'disabled' })]));
  openServer();
  const dialog = await open('runner-a');
  press(dialog, 'Remove');
  expect(await dialog.findByRole('alert')).toHaveTextContent(words);
  fireEvent.click(dialog.getByRole('checkbox', { name: /Leave them on it/ }));
  press(dialog, 'Remove anyway');
  fireEvent.click(await dialog.findByRole('checkbox', { name: /Do not wait/ }));
  press(dialog, 'Remove anyway');
  await waitFor(() => expect(mocked.remove).toHaveBeenCalledTimes(3));
  expect(mocked.remove.mock.calls).toEqual([
    ['runner-a', false],
    ['runner-a', false, true],
    ['runner-a', 'deployment'],
  ]);
});
