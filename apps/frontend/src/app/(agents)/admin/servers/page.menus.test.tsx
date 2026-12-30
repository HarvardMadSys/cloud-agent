// @vitest-environment jsdom
// The menu of each server in the list. What its entries ask and do has its tests with the server's
// page (`[id]`).
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import * as api from '@/lib/api/compute';
import { typeServerName } from '@/test/compute';

import { catalog, connections, operation } from '../hosts/computeTestFixtures';
import AdminServersPage from './page';
import { answerPool, host, managed, mocked, pool, resetCalls } from './poolTestFixtures';
import { removalRead } from './[id]/serverPageTestFixtures';

const router = vi.hoisted(() => ({ push: vi.fn(), replace: vi.fn() }));
const toast = vi.hoisted(() => ({ success: vi.fn(), dismiss: vi.fn() }));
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
vi.mock('@/lib/api/adminSettings', () => ({
  getAgentAdminSettings: async () => ({ setup: { required: false, groups: [] } }),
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
  for (const spy of [router.push, router.replace, toast.success, told]) spy.mockReset();
  for (const change of [api.removeComputeServer, api.retireComputeAllocation])
    vi.mocked(change).mockReset().mockRejectedValue(new Error('This test answers no such request'));
  vi.mocked(api.getComputeProviders).mockResolvedValue(catalog);
  vi.mocked(api.getComputeConnections).mockResolvedValue({ connections });
  answerPool(pool([host(), host({ host: 'runner-b' })], 'runner-b'), [managed()]);
});
afterEach(cleanup);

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
      expect(screen.getByRole(role, { name: NAME })).toHaveTextContent('Current target'),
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
    expect(router.replace).not.toHaveBeenCalled();
  });

  it('closes a dialog whose server is gone', async () => {
    render(<AdminServersPage />);
    await button(NAME);
    // The dialog reads the servers again as it opens.
    left();
    await choose(NAME, 'Remove server');
    expect(screen.getByRole('dialog', { name: `Remove ${NAME}?` })).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(screen.queryByRole('row', { name: NAME })).not.toBeInTheDocument();
  });

  it('offers nothing while nobody knows what the hosts do', async () => {
    mocked.list.mockRejectedValue(new Error('Gateway down'));
    render(<AdminServersPage />);
    expect(await screen.findByRole('row', { name: NAME })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Actions for/ })).not.toBeInTheDocument();
  });

  it('says why an action was refused', async () => {
    mocked.pin.mockRejectedValue(new Error('The host is not ready.'));
    render(<AdminServersPage />);
    await choose(NAME, 'Start new sandboxes here');
    expect(await screen.findByRole('alert')).toHaveTextContent('The host is not ready.');
  });
});
