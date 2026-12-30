// @vitest-environment jsdom
// Which server an address names, and what its page says when it names none.
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import * as api from '@/lib/api/compute';
import { deferred } from '@/test/deferred';
import { APIError } from '@/lib/utils/errors';

import { serverId } from '../../serverName';
import { answerPool, host, managed, mocked, pool, resetCalls } from '../poolTestFixtures';
import { openServer, serverShown } from './serverPageTestFixtures';
import { serverTab } from './tabs';

const router = vi.hoisted(() => ({ push: vi.fn(), replace: vi.fn() }));
vi.mock('next/navigation', () => ({ useRouter: () => router }));
vi.mock('@/components/providers', () => ({
  useAuth: () => ({ state: { user: { id: 'admin' } } }),
}));
vi.mock('@/lib/api/adminSettings', () => ({
  getAgentAdminSettings: async () => ({ setup: { required: false, groups: [] } }),
}));
vi.mock('@/lib/api/admin', { spy: true });
vi.mock('@/lib/api/adminConfiguration', async (original) => ({
  ...(await original<typeof import('@/lib/api/adminConfiguration')>()),
  getConfiguration: async () => (await import('@/test/settings')).configurationOf(),
}));
vi.mock('@/lib/api/compute', { spy: true });

beforeEach(resetCalls);
afterEach(cleanup);

describe("the server a page's address names", () => {
  const boxed = (name: string) => host({ host: name, labels: { physical_host: 'gpu-box' } });

  it.each([
    ['its own id', 'resource-a', 'CloudLab experiment'],
    ['a host it runs', 'runner-a', 'CloudLab experiment'],
    ['a host of one added by hand', 'gpu-box-runc', 'gpu-box'],
    ['the name of one added by hand', 'gpu-box', 'gpu-box'],
  ])('is found by %s', async (_by, address, name) => {
    answerPool(pool([host(), boxed('gpu-box-kata'), boxed('gpu-box-runc')]), [managed()]);
    openServer(address);
    await serverShown(name);
  });

  it('is read as it stands when it is typed wrong', () => {
    expect(serverId('runner%20b')).toBe('runner b');
    expect(serverId('50%')).toBe('50%');
  });

  it('is the current server of a host that an ended one ran before', async () => {
    answerPool(pool([host()]), [
      managed({ id: 'ended', name: 'Released server', state: 'terminated' }),
      managed(),
    ]);
    openServer('runner-a');
    await serverShown('CloudLab experiment');
  });

  it('keeps its address on every tab, and offers a lease only where there is one', async () => {
    answerPool(pool([host({ host: 'runner b' })]));
    openServer('runner b', 'settings');
    await serverShown('runner b');
    const tabs = within(screen.getByRole('navigation', { name: 'Server sections' }));
    expect(tabs.getAllByRole('link').map((tab) => tab.getAttribute('href'))).toEqual([
      '/admin/servers/runner%20b',
      '/admin/servers/runner%20b/settings',
      '/admin/servers/runner%20b/history',
    ]);
    expect(tabs.getByRole('link', { name: 'Settings' })).toHaveAttribute('aria-current', 'page');
  });

  it.each(['pool', 'servers'] as const)(
    'may be the name of a managed machine: %s read first',
    async (first) => {
      answerPool(pool([host({ labels: { physical_host: 'box' } })]), [managed()]);
      const other = first === 'pool' ? vi.mocked(api.getComputeServers) : mocked.list;
      const late = other.getMockImplementation() as () => Promise<never>;
      const held = deferred<void>();
      other.mockImplementation(() => held.promise.then(late));
      openServer('box');
      await act(async () => {});
      await act(async () => held.resolve());
      await serverShown('CloudLab experiment');
    },
  );

  it('is not found when no server has it, and may still be in the audit log', async () => {
    openServer('gone');
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Server not found' }),
    ).toBeInTheDocument();
    const log = screen.getByRole('link', { name: 'Look for it in the audit log' });
    expect(log.getAttribute('href')).toMatch(/^\/admin\/audit\?.*gone/);
    expect(screen.getByRole('link', { name: 'Servers' })).toHaveAttribute('href', '/admin/servers');
  });

  it('is not called missing when the servers could not be read', async () => {
    vi.mocked(api.getComputeServers).mockRejectedValue(new Error('Resource service unavailable'));
    openServer('gone');
    expect(await screen.findByText('Resource service unavailable')).toBeInTheDocument();
    expect(screen.queryByText('Server not found')).not.toBeInTheDocument();
  });

  it('is still found by the pool while the servers cannot be read', async () => {
    vi.mocked(api.getComputeServers).mockRejectedValue(new Error('Resource service unavailable'));
    openServer();
    await serverShown();
    expect(screen.getByText('Resource service unavailable')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Pause' })).toBeInTheDocument();
  });

  it('is shown once a read that failed is asked for again', async () => {
    mocked.list.mockRejectedValueOnce(new Error('Gateway down'));
    openServer();
    expect(await screen.findByText('Gateway down')).toBeInTheDocument();
    fireEvent.click(screen.getAllByRole('button', { name: 'Retry' })[0]);
    await waitFor(() => expect(screen.queryByText('Gateway down')).not.toBeInTheDocument());
    await serverShown();
  });

  it('is gone from the page as soon as access is revoked', async () => {
    mocked.list.mockRejectedValue(new APIError('FORBIDDEN', 'revoked', 403));
    openServer();
    expect(await screen.findByText('Admin access required')).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'runner-a' })).not.toBeInTheDocument();
  });
});

describe('the tab an address names', () => {
  it.each([
    [undefined, 'overview'],
    [[], 'overview'],
    [['settings'], 'settings'],
    [['lease'], 'lease'],
    [['history'], 'history'],
    [['overview'], null],
    [['settings', 'more'], null],
    [['elsewhere'], null],
  ])('%j is %s', (rest, tab) => {
    expect(serverTab(rest)).toBe(tab);
  });
});
