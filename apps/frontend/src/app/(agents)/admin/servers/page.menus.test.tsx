// @vitest-environment jsdom
// The menu of each server in the list. What its entries ask and do has its tests with the server's
// page (`[id]`).
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, onTestFinished, vi } from 'vitest';

import * as api from '@/lib/api/compute';
import { typeServerName } from '@/test/compute';

import { catalog, connections, operation } from '../hosts/computeTestFixtures';
import AdminServersPage from './page';
import { answerPool, host, managed, mocked, pool, resetCalls } from './poolTestFixtures';
import { removalRead } from './[id]/serverPageTestFixtures';

const router = vi.hoisted(() => ({ push: vi.fn(), replace: vi.fn() }));
const toast = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn(), dismiss: vi.fn() }));
const told = vi.hoisted(() => vi.fn());
const view = vi.hoisted(() => ({ table: true }));
vi.mock('react-hot-toast', () => ({ default: toast }));
vi.mock('@/components/ui/ActionToast', () => ({ showActionToast: told }));
vi.mock('next/navigation', () => ({
  useRouter: () => router,
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock('@/components/providers', () => ({
  useAuth: () => ({ state: { user: { id: 'admin' } } }),
}));
vi.mock('@/lib/api/adminConfiguration', () => ({
  getConfiguration: async () => ({ setup: { required: false, groups: [] } }),
}));
vi.mock('../hosts/ServersFigures', () => ({ ServersFigures: () => null }));
vi.mock('../hosts/serversView', () => ({
  useServersAsTable: () => [view.table, () => undefined],
}));
vi.mock('@/lib/api/admin', { spy: true });
vi.mock('@/lib/api/compute', { spy: true });

const NAME = 'CloudLab experiment';

beforeEach(() => {
  resetCalls();
  view.table = true;
  for (const spy of [router.push, router.replace, toast.success, toast.error, told])
    spy.mockReset();
  for (const change of [api.removeComputeServer, api.retireComputeAllocation])
    vi.mocked(change).mockReset().mockRejectedValue(new Error('This test answers no such request'));
  vi.mocked(api.getComputeProviders).mockResolvedValue(catalog);
  vi.mocked(api.getComputeConnections).mockResolvedValue({ connections });
  answerPool(pool([host(), host({ host: 'runner-b' })], 'runner-b'), [managed()]);
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

const button = (name: string) => screen.findByRole('button', { name: `Actions for ${name}` });

async function offered(name: string) {
  fireEvent.click(await button(name));
  const items = screen.getAllByRole('menuitem').map((item) => item.textContent);
  fireEvent.click(await button(name));
  return items;
}

async function choose(name: string, item: string) {
  fireEvent.click(await button(name));
  fireEvent.click(screen.getByRole('menuitem', { name: item }));
}

/** Reads all again, as the page does every half minute. */
const readAgain = () => act(async () => vi.advanceTimersByTimeAsync(30_000));

/** The server is read no more. */
const left = () => answerPool(pool([host({ host: 'runner-b' })], 'runner-b'), []);

describe.each([['table'], ['dials']])('the menu of a server among the %s', (shown) => {
  beforeEach(() => {
    view.table = shown === 'table';
  });

  it('has what can be done to that server now', async () => {
    render(<AdminServersPage />);
    expect(await offered(NAME)).toEqual([
      'Pause',
      'Start new sandboxes here',
      'Release server',
      'Remove server',
    ]);
    // It is where they start already, and nothing was rented for it.
    expect(await offered('runner-b')).toEqual(['Pause', 'Remove server']);
  });

  it('pauses it and puts it back to work', async () => {
    const paused = host({ status: 'draining' });
    mocked.drain.mockResolvedValue(pool([paused, host({ host: 'runner-b' })], 'runner-b'));
    mocked.undrain.mockResolvedValue(pool([host(), host({ host: 'runner-b' })], 'runner-b'));
    render(<AdminServersPage />);
    const shownState = (state: string) =>
      waitFor(() =>
        expect(
          screen.getByRole(shown === 'table' ? 'row' : 'listitem', { name: NAME }),
        ).toHaveTextContent(state),
      );
    await choose(NAME, 'Pause');
    expect(mocked.drain).toHaveBeenCalledExactlyOnceWith('runner-a');
    await shownState('Paused');
    expect(await button(NAME)).toHaveFocus();
    await choose(NAME, 'Resume');
    expect(mocked.undrain).toHaveBeenCalledExactlyOnceWith('runner-a');
    await shownState('Online');
  });

  it('sends new sandboxes to it', async () => {
    mocked.pin.mockResolvedValue(pool([host(), host({ host: 'runner-b' })], 'runner-a'));
    render(<AdminServersPage />);
    await choose(NAME, 'Start new sandboxes here');
    await waitFor(() => expect(mocked.pin).toHaveBeenCalledWith('runner-a'));
    const role = shown === 'table' ? 'row' : 'listitem';
    await waitFor(() =>
      expect(screen.getByRole(role, { name: NAME })).toHaveTextContent('New sandboxes start here'),
    );
    expect(told.mock.lastCall![0]).toMatchObject({
      message: `New sandboxes start on ${NAME}`,
      action: { label: 'Undo' },
    });
  });
});

describe('the menu of a server in the list', () => {
  it('keeps a server whose removal is under way', async () => {
    const leaving = host({ status: 'draining', removal_pending: true, slots_used: 1 });
    answerPool(pool([leaving]), [managed()]);
    mocked.undrain.mockResolvedValue(pool([host()]));
    render(<AdminServersPage />);
    expect((await offered(NAME))[0]).toBe('Keep server');
    await choose(NAME, 'Keep server');
    await waitFor(() => expect(mocked.undrain).toHaveBeenCalledExactlyOnceWith('runner-a'));
  });

  it('leaves a server to the deployment that updates it', async () => {
    answerPool(pool([host({ status: 'draining', drain_fence_active: true })]), [managed()]);
    render(<AdminServersPage />);
    expect(await offered(NAME)).toEqual(['Release server', 'Remove server']);
  });

  it('pauses no group of machines, each of which is paused by itself', async () => {
    const [node] = managed().nodes;
    const group = managed({
      nodes: [node, { ...node, id: 'node-b', name: 'node 2', hosts: ['runner-b'] }],
    });
    answerPool(pool([host(), host({ host: 'runner-b' })], 'runner-b'), [group]);
    render(<AdminServersPage />);
    expect(await offered(NAME)).toEqual(['Release server', 'Remove server']);
  });

  it('pauses no group under its name of which only one machine has a host', async () => {
    const [node] = managed().nodes;
    const group = managed({
      nodes: [node, { ...node, id: 'node-b', name: 'node 2', hosts: [] }],
    });
    answerPool(pool([host()], 'runner-a'), [group]);
    render(<AdminServersPage />);
    expect(await offered(NAME)).toEqual(['Release server', 'Remove server']);
  });

  it('asks about the server whose menu it was chosen from', async () => {
    const other = managed({ id: 'resource-b', name: 'Second experiment', nodes: [] });
    answerPool(pool([host(), host({ host: 'runner-b' }), host({ host: 'runner-c' })], 'runner-b'), [
      managed(),
      other,
    ]);
    render(<AdminServersPage />);
    for (const [name, item, question] of [
      ['runner-c', 'Remove server', 'Remove runner-c?'],
      [NAME, 'Remove server', `Remove ${NAME}?`],
      ['Second experiment', 'Release server', 'Release Second experiment?'],
    ]) {
      await choose(name, item);
      const dialog = screen.getByRole('dialog', { name: question });
      fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }));
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    }
    mocked.remove.mockResolvedValue(pool([host(), host({ host: 'runner-b' })], 'runner-b'));
    await choose('runner-c', 'Remove server');
    await removalRead();
    typeServerName(screen.getByRole('dialog'), 'runner-c');
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Remove' }));
    await waitFor(() => expect(mocked.remove).toHaveBeenCalledOnce());
    expect(mocked.remove.mock.calls[0][0]).toBe('runner-c');
  });

  it('releases the server and shows the operation over the list', async () => {
    const release = operation({ kind: 'release', state: 'pending', allowed_actions: [] });
    vi.mocked(api.retireComputeAllocation).mockImplementation(async () => {
      vi.mocked(api.getComputeOperations).mockResolvedValue({ operations: [release] });
      return { operation: release };
    });
    render(<AdminServersPage />);
    await choose(NAME, 'Release server');
    const dialog = screen.getByRole('dialog', { name: `Release ${NAME}?` });
    typeServerName(dialog, NAME);
    fireEvent.click(await within(dialog).findByRole('button', { name: 'Release' }));
    await waitFor(() => expect(dialog).not.toBeInTheDocument());
    expect(api.retireComputeAllocation).toHaveBeenCalledOnce();
    expect(screen.getByRole('dialog')).toHaveTextContent(/Release/);
  });

  it('removes the server, which leaves the list, and keeps the focus on the page', async () => {
    answerPool(pool([host({ status: 'disabled' })]), [
      managed({ state: 'failed', external_id: null, allowed_actions: [] }),
    ]);
    vi.mocked(api.removeComputeServer).mockImplementation(async () => {
      left();
      return { removed: true };
    });
    const focus = vi.spyOn(HTMLElement.prototype, 'focus');
    onTestFinished(() => focus.mockRestore());
    render(<AdminServersPage />);
    (await button(NAME)).focus();
    await choose(NAME, 'Remove server');
    await removalRead();
    typeServerName(screen.getByRole('dialog'), NAME);
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Remove' }));
    await waitFor(() => expect(screen.queryByRole('row', { name: NAME })).not.toBeInTheDocument());
    expect(toast.success).toHaveBeenCalledExactlyOnceWith(`${NAME} removed`);
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(screen.getByRole('heading', { level: 1, name: 'Servers' })).toHaveFocus();
    // Where the list is long, the page stays where it was.
    expect(focus).toHaveBeenLastCalledWith({ preventScroll: true });
    expect(router.replace).not.toHaveBeenCalled();
  });

  it('keeps the focus on the page when the server goes behind the operation of its release', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const release = operation({ kind: 'release', state: 'pending', allowed_actions: [] });
    vi.mocked(api.retireComputeAllocation).mockImplementation(async () => {
      vi.mocked(api.getComputeOperations).mockResolvedValue({ operations: [release] });
      return { operation: release };
    });
    render(<AdminServersPage />);
    (await button(NAME)).focus();
    await choose(NAME, 'Release server');
    const dialog = screen.getByRole('dialog', { name: `Release ${NAME}?` });
    typeServerName(dialog, NAME);
    fireEvent.click(await within(dialog).findByRole('button', { name: 'Release' }));
    await waitFor(() => expect(dialog).not.toBeInTheDocument());
    // Its lease has ended, and is still on record.
    answerPool(pool([host({ host: 'runner-b' })], 'runner-b'), [
      managed({ state: 'terminated', allowed_actions: [] }),
    ]);
    await readAgain();
    await waitFor(() => expect(screen.queryByRole('row', { name: NAME })).not.toBeInTheDocument());
    const drawer = screen.getByRole('dialog');
    expect(drawer).toContainElement(document.activeElement as HTMLElement);
    fireEvent.click(within(drawer).getByRole('button', { name: 'Close' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    await waitFor(() =>
      expect(screen.getByRole('heading', { level: 1, name: 'Servers' })).toHaveFocus(),
    );
  });

  it('keeps the focus on the page when a removal that waited for turns ends', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const waits = pool([
      host({ status: 'draining', removal_pending: true, slots_used: 1 }),
      host({ host: 'runner-b' }),
    ]);
    answerPool(pool([host({ slots_used: 1 }), host({ host: 'runner-b' })]));
    mocked.remove.mockImplementation(async () => {
      answerPool(waits);
      return waits;
    });
    render(<AdminServersPage />);
    (await button('runner-a')).focus();
    await choose('runner-a', 'Remove server');
    await removalRead();
    typeServerName(screen.getByRole('dialog'), 'runner-a');
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Remove' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    await readAgain();
    // It is still in the list, and nothing has moved.
    expect(await button('runner-a')).toHaveFocus();
    left();
    await readAgain();
    await waitFor(() =>
      expect(screen.queryByRole('row', { name: 'runner-a' })).not.toBeInTheDocument(),
    );
    expect(screen.getByRole('heading', { level: 1, name: 'Servers' })).toHaveFocus();
  });

  it('leaves the focus alone when a server leaves long after its dialog was closed', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    render(<AdminServersPage />);
    await choose(NAME, 'Remove server');
    await removalRead();
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Cancel' }));
    expect(await button(NAME)).toHaveFocus();
    act(() => (document.activeElement as HTMLElement).blur());
    left();
    await readAgain();
    await waitFor(() => expect(screen.queryByRole('row', { name: NAME })).not.toBeInTheDocument());
    expect(document.body).toHaveFocus();
  });

  it('closes a dialog whose server is gone, which stays closed if the server is back', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    render(<AdminServersPage />);
    await button(NAME);
    // The dialog reads the servers again as it opens.
    left();
    await choose(NAME, 'Remove server');
    expect(screen.getByRole('dialog', { name: `Remove ${NAME}?` })).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(screen.queryByRole('row', { name: NAME })).not.toBeInTheDocument();
    answerPool(pool([host(), host({ host: 'runner-b' })], 'runner-b'), [managed()]);
    await readAgain();
    expect(await button(NAME)).toBeInTheDocument();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('offers nothing while nobody knows what the hosts do', async () => {
    mocked.list.mockRejectedValue(new Error('Gateway down'));
    render(<AdminServersPage />);
    expect(await screen.findByRole('row', { name: NAME })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Actions for/ })).not.toBeInTheDocument();
  });

  it('says why an action was refused, and where the row is out of sight of the notice too', async () => {
    mocked.pin.mockRejectedValue(new Error('The host is not ready.'));
    render(<AdminServersPage />);
    await choose(NAME, 'Start new sandboxes here');
    expect(await screen.findByRole('alert')).toHaveTextContent('The host is not ready.');
    expect(toast.error).toHaveBeenCalledExactlyOnceWith('The host is not ready.', {
      // The notice is read out, and not the same words in the toast after it.
      ariaProps: { role: 'status', 'aria-live': 'off' },
    });
  });
});
