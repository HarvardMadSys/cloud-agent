// @vitest-environment jsdom
// The state of a server where the two reads that tell of it differ, or it no longer reports: one
// for its place in the list, the figure over it and its own page.
import '@testing-library/jest-dom/vitest';

import { act, cleanup, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { getComputeServers } from '@/lib/api/compute';
import { serverHost } from '@/test/compute';

import {
  answerPool,
  before,
  host,
  managed,
  mocked,
  OBSERVED_AT,
  pool,
  resetCalls,
  snapshot,
} from './poolTestFixtures';
import { openServer, serverShown } from './[id]/serverPageTestFixtures';
import AdminServersPage from './page';

const view = vi.hoisted(() => ({ table: true }));
vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock('@/components/providers', () => ({
  useAuth: () => ({ state: { user: { id: 'admin' } } }),
}));
vi.mock('@/lib/api/adminConfiguration', () => ({
  getConfiguration: async () => ({ setup: { required: false, groups: [] } }),
}));
vi.mock('../hosts/ServersFigures', async () => {
  const { serversOnline } = await import('../Figure');
  return {
    ServersFigures: ({ servers }: { servers: { data: Parameters<typeof serversOnline>[0] } }) => (
      <output>{servers.data && JSON.stringify(serversOnline(servers.data))}</output>
    ),
  };
});
vi.mock('../hosts/serversView', () => ({
  useServersAsTable: () => [view.table, () => undefined],
}));
vi.mock('@/lib/api/admin', { spy: true });
vi.mock('@/lib/api/compute', { spy: true });

const NAME = 'CloudLab experiment';

const pass = (ms: number) => act(async () => vi.advanceTimersByTimeAsync(ms));

/** Later than `OBSERVED_AT`. */
const after = (seconds: number) => before(-seconds);

/** What the inventory answers from now on, read so long after the pool was. */
const inventorySays = (seconds: number, over: Parameters<typeof serverHost>[2] & object) =>
  vi.mocked(getComputeServers).mockResolvedValue(
    snapshot({
      allocations: [managed()],
      hosts: [
        serverHost('runner-a', over.status ?? 'online', { allocation_id: 'resource-a', ...over }),
      ],
      observed_at: after(seconds),
    }),
  );

beforeEach(() => {
  vi.useFakeTimers();
  resetCalls();
  view.table = true;
  answerPool(pool([host()]), [managed()]);
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe.each([['row'], ['listitem']])('a server as a %s of the list', (role) => {
  beforeEach(() => {
    view.table = role === 'row';
  });
  const shown = () => screen.getByRole(role, { name: NAME });

  it('goes by the inventory once that is the newer read, as when the pool fails', async () => {
    render(<AdminServersPage />);
    await pass(0);
    expect(shown()).toHaveTextContent('Online');
    mocked.list.mockRejectedValue(new Error('Gateway down'));
    inventorySays(120, { status: 'offline', last_heartbeat_at: before(12) });
    await pass(60_000);
    expect(shown()).toHaveTextContent('Offline');
    expect(shown()).not.toHaveTextContent('Online');
    expect(screen.getByRole('status')).toHaveTextContent('"value":"0"');
  });

  it('is offline once it has gone silent, also while both reads call it online', async () => {
    answerPool(pool([host({ seconds_since_seen: 600 })]), [managed()]);
    render(<AdminServersPage />);
    await pass(0);
    expect(shown()).toHaveTextContent('Offline');
    expect(screen.getByRole('status')).toHaveTextContent('1 offline');
  });

  it('says that it takes no new sandboxes while its host refuses them', async () => {
    const full = host({ new_sandbox_error: 'no memory left in /dev/shm' });
    answerPool(pool([full]), [managed()]);
    render(<AdminServersPage />);
    await pass(0);
    expect(shown()).toHaveTextContent('Not accepting new sandboxes');
    expect(shown()).not.toHaveTextContent('Online');
    expect(screen.getByRole('status')).toHaveTextContent('1 not accepting new sandboxes');
  });

  it('is still paused, and says that it is silent', async () => {
    answerPool(pool([host({ status: 'draining', seconds_since_seen: 3 * 3600 })]), [managed()]);
    render(<AdminServersPage />);
    await pass(0);
    expect(shown()).toHaveTextContent('Paused · silent 3h');
    expect(screen.getByRole('status')).toHaveTextContent('1 paused"');
  });
});

describe('the page of a server', () => {
  it('goes by the newer read too', async () => {
    openServer('resource-a');
    await serverShown(NAME);
    expect(screen.getByText('Online')).toBeInTheDocument();
    mocked.list.mockRejectedValue(new Error('Gateway down'));
    inventorySays(120, { status: 'offline', last_heartbeat_at: before(12) });
    await pass(60_000);
    expect(screen.getByText('Offline')).toBeInTheDocument();
    expect(screen.queryByText('Online')).not.toBeInTheDocument();
    // What can be done to it goes by the same.
    expect(screen.queryByRole('button', { name: 'Pause' })).not.toBeInTheDocument();
  });

  it('says of a silent server that it is offline, and since when', async () => {
    answerPool(pool([host({ seconds_since_seen: 600 })], null), [managed()]);
    openServer('resource-a');
    await serverShown(NAME);
    const head = screen.getByRole('heading', { level: 1 }).closest('header')!;
    expect(within(head).getByText('Offline')).toBeInTheDocument();
    expect(within(head).getByText(/Last reported 10m ago/)).toBeInTheDocument();
  });

  it('keeps the answer to an action over an inventory read before it', async () => {
    openServer('resource-a');
    await serverShown(NAME);
    inventorySays(1, { status: 'online', last_heartbeat_at: OBSERVED_AT });
    mocked.drain.mockResolvedValue({
      ...pool([host({ status: 'draining' })]),
      observed_at: after(5),
    });
    act(() => screen.getByRole('button', { name: 'Pause' }).click());
    await pass(0);
    expect(screen.getByText('Paused')).toBeInTheDocument();
  });
});
