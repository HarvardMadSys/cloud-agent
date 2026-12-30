// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { getAdminOverview } from '@/lib/api/adminOverview';
import { getAdminSandboxes } from '@/lib/api/adminSandboxes';
import { getCloudLabAutoscaling, getComputeServers } from '@/lib/api/compute';
import { APIError } from '@/lib/utils/errors';
import { quietOverview } from '@/test/adminOverview';
import { autoscalingPool } from '@/test/autoscaling';

import { POOL_REFRESH_MS } from '../hosts/useRunnerPool';
import { SERVERS_REFRESH_MS } from '../hosts/useServerInventory';
import AdminServersPage from './page';
import { answerPool, host, mocked, pool, resetCalls } from './poolTestFixtures';

vi.mock('@/components/providers', () => ({
  useAuth: () => ({ state: { user: { id: 'admin' } } }),
}));
vi.mock('next/navigation', async (original) => ({
  ...(await original<typeof import('next/navigation')>()),
  useSearchParams: () => new URLSearchParams(window.location.search),
}));
vi.mock('../AdminNavigation', () => ({ AdminNavigation: () => null }));
vi.mock('@/lib/api/admin', { spy: true });
vi.mock('@/lib/api/compute', { spy: true });
vi.mock('@/lib/api/adminOverview');
vi.mock('@/lib/api/adminSandboxes');

const strip = () => screen.getByLabelText('All servers');
/** The figure and its note, by the figure's name. */
const figure = (name: string) =>
  within(within(strip()).getByText(name).parentElement!)
    .queryAllByRole('definition')
    .map((line) => line.textContent);
const FIGURES = ['Online', 'Turns running', 'Sandboxes', 'Auto-scaling'];

const counted = (total_count: number): Awaited<ReturnType<typeof getAdminSandboxes>> => ({
  sandboxes: [],
  next_cursor: null,
  observed_at: '2026-09-11T12:34:31Z',
  total_count,
  change_cursor: null,
  mode: 'snapshot',
});

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  resetCalls();
  answerPool(
    pool([
      host({ slots_total: 4, slots_used: 1 }),
      host({ host: 'runner-b', slots_total: 8, status: 'draining' }),
      host({ host: 'runner-c', slots_total: 8, status: 'offline' }),
      host({ host: 'retired', slots_total: 8, status: 'disabled' }),
    ]),
  );
  vi.mocked(getAdminOverview).mockResolvedValue(
    quietOverview({ turns: { running: 3, waiting: 2 } }),
  );
  vi.mocked(getAdminSandboxes).mockImplementation(async (filters) =>
    counted(filters?.state === 'stopped' ? 109 : 1031),
  );
  vi.mocked(getCloudLabAutoscaling).mockResolvedValue(autoscalingPool());
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe('the figures over the servers', () => {
  it('keep free the lines of the note that this browser last had', async () => {
    render(<AdminServersPage />);
    expect(figure('Online').join('')).toBe('');
    await screen.findByText('1 paused, 1 offline');
    cleanup();
    resetCalls();
    mocked.list.mockReturnValue(new Promise(() => {}));
    vi.mocked(getComputeServers).mockReturnValue(new Promise(() => {}));
    render(<AdminServersPage />);
    const note = within(strip()).getByText('1 paused, 1 offline');
    expect(note).toHaveClass('invisible');
  });

  it('are all servers together, each with the list behind it', async () => {
    render(<AdminServersPage />);
    // Their names stand before anything has answered.
    for (const name of FIGURES) expect(within(strip()).getByText(name)).toBeInTheDocument();
    expect(within(strip()).queryAllByRole('link')).toEqual([]);

    await screen.findByRole('link', { name: 'Turns running 3 of 12' });
    expect(figure('Turns running')).toEqual(['3 of 12', '2 waiting']);
    expect(figure('Online')).toEqual(['1 of 3', '1 paused, 1 offline']);
    expect(figure('Sandboxes')).toEqual(['1,031', '109 stopped']);
    expect(figure('Auto-scaling')).toEqual(['On', '0 servers, 6 at most']);
    const links = within(strip()).getAllByRole('link');
    expect(links.map((link) => link.getAttribute('href'))).toEqual([
      '/admin/activity?level=turns&days=90&state=running',
      '/admin/sandboxes',
    ]);
  });

  it('say that there is no reading rather than show an old one', async () => {
    render(<AdminServersPage />);
    await screen.findByRole('button', { name: 'Auto-scaling On' });
    vi.mocked(getCloudLabAutoscaling).mockRejectedValue(new Error('Not now'));
    vi.mocked(getAdminOverview).mockResolvedValue(
      quietOverview({ turns: { running: 5, waiting: 0 } }),
    );
    await act(() => vi.advanceTimersByTimeAsync(POOL_REFRESH_MS));
    expect(figure('Turns running')).toEqual(['5 of 12', 'None waiting']);
    expect(figure('Auto-scaling')).toEqual(['—', 'No reading']);
    vi.mocked(getCloudLabAutoscaling).mockResolvedValue(autoscalingPool({ enabled: false }));
    await act(() => vi.advanceTimersByTimeAsync(POOL_REFRESH_MS));
    expect(figure('Auto-scaling')).toEqual(['Off']);
  });

  it('open what auto-scaling does, also when it could not be read', async () => {
    render(<AdminServersPage />);
    fireEvent.click(await screen.findByRole('button', { name: 'Auto-scaling On' }));
    const drawer = screen.getByRole('dialog', { name: 'Auto-scaling' });
    expect(within(drawer).getByText('2 to 6')).toBeInTheDocument();
    vi.mocked(getCloudLabAutoscaling).mockRejectedValue(new Error('Not now'));
    await act(() => vi.advanceTimersByTimeAsync(POOL_REFRESH_MS));
    // What was read before stays, and is said to be old.
    expect(within(drawer).getByText('2 to 6')).toBeInTheDocument();
    expect(within(drawer).getByRole('alert')).toHaveTextContent('from the previous read');
    fireEvent.click(within(drawer).getByRole('button', { name: 'Close' }));
    expect(screen.getByText('Auto-scaling').parentElement).toHaveTextContent('No reading');
    expect(within(strip()).getByRole('button', { name: 'Auto-scaling —' })).toBeInTheDocument();
  });

  it('come with auto-scaling open when the address asks for it, until it is closed', async () => {
    const at = window.location.href;
    window.history.replaceState(null, '', '/admin/servers?auto-scaling');
    render(<AdminServersPage />);
    const drawer = screen.getByRole('dialog', { name: 'Auto-scaling' });
    expect(await within(drawer).findByText('2 to 6')).toBeInTheDocument();
    fireEvent.click(within(drawer).getByRole('button', { name: 'Close' }));
    expect(drawer).not.toBeInTheDocument();
    expect(window.location.search).toBe('');
    expect(within(strip()).getByRole('button', { name: 'Auto-scaling On' })).toHaveFocus();
    window.history.replaceState(null, '', at);
  });

  it('say when nothing is wrong, waits or is stopped', async () => {
    answerPool(pool([host({ slots_total: null })]));
    vi.mocked(getAdminOverview).mockResolvedValue(quietOverview());
    vi.mocked(getAdminSandboxes).mockResolvedValue(counted(0));
    render(<AdminServersPage />);
    // One server has set no limit, so there is none to the turns.
    await screen.findByRole('link', { name: 'Turns running 0' });
    expect(FIGURES.slice(0, 3).map(figure)).toEqual([
      ['1 of 1', 'None offline'],
      ['0', 'None waiting'],
      ['0', 'None stopped'],
    ]);
  });

  it('say so when the servers were never read, or not again', async () => {
    const serversRead = await getComputeServers();
    vi.mocked(getComputeServers).mockRejectedValue(new Error('Not now'));
    render(<AdminServersPage />);
    await screen.findByRole('link', { name: 'Turns running 3 of 12' });
    expect(figure('Online')).toEqual(['—', 'No reading']);
    vi.mocked(getComputeServers).mockResolvedValue(serversRead);
    await act(() => vi.advanceTimersByTimeAsync(SERVERS_REFRESH_MS));
    expect(figure('Online')).toEqual(['1 of 3', '1 paused, 1 offline']);
    vi.mocked(getComputeServers).mockRejectedValue(new Error('Not now'));
    await act(() => vi.advanceTimersByTimeAsync(SERVERS_REFRESH_MS));
    expect(figure('Online')).toEqual(['—', 'No reading']);
  });

  it('leave out what the hosts said once they cannot be read again', async () => {
    render(<AdminServersPage />);
    await screen.findByRole('link', { name: 'Turns running 3 of 12' });
    mocked.list.mockRejectedValue(new Error('Not now'));
    vi.mocked(getAdminOverview).mockResolvedValue(
      quietOverview({ turns: { running: 20, waiting: 0 } }),
    );
    await act(() => vi.advanceTimersByTimeAsync(POOL_REFRESH_MS));
    expect(figure('Turns running')).toEqual(['20', 'None waiting']);
    expect(figure('Online')).toEqual(['—', 'No reading']);
  });

  it('wait for a read that takes longer than the time between two', async () => {
    const answersAfter = (seconds: number) =>
      vi.mocked(getAdminOverview).mockImplementation(
        (signal) =>
          new Promise((resolve, reject) => {
            signal?.addEventListener('abort', () => reject(signal.reason));
            const answer = quietOverview({ turns: { running: 7, waiting: 0 } });
            setTimeout(() => resolve(answer), seconds * 1000);
          }),
      );
    // Each step is drawn, as a page does by itself: what a poll sends goes out before the next.
    const pass = async (seconds: number) => {
      for (let past = 0; past < seconds; past += 5)
        await act(() => vi.advanceTimersByTimeAsync(5000));
    };
    answersAfter(45);
    render(<AdminServersPage />);
    vi.mocked(getCloudLabAutoscaling).mockClear();
    await pass(50);
    expect(figure('Turns running')).toEqual(['7 of 12', 'None waiting']);
    // The others are read meanwhile.
    expect(getCloudLabAutoscaling).toHaveBeenCalledOnce();

    // One that never answers is given up, and sent again.
    vi.mocked(getAdminOverview).mockReturnValue(new Promise(() => undefined));
    await pass(30);
    vi.mocked(getAdminOverview).mockResolvedValue(quietOverview());
    await pass(90);
    expect(figure('Turns running')).toEqual(['0 of 12', 'None waiting']);
  });

  it('close the page once one of them is refused', async () => {
    vi.mocked(getAdminOverview).mockRejectedValue(new APIError('FORBIDDEN', 'revoked', 403));
    render(<AdminServersPage />);
    expect(await screen.findByText('Admin access required')).toBeInTheDocument();
    expect(mocked.list).toHaveBeenCalled();
  });
});
