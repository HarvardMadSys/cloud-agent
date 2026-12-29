// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import type { ReactNode } from 'react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import {
  getAgentRunnerHostCapacityHistory,
  getAgentRunnerHosts,
  type AgentRunnerHostPool,
} from '@/lib/api/admin';
import { deferred } from '@/test/deferred';
import { capacity, host } from './capacityTestFixtures';
import AdminHostsPage from './page';

vi.mock('@/components/providers', () => ({
  useAuth: () => ({
    state: { user: { agent_access: { allowed: true, permissions: ['agent.use', 'agent.admin'] } } },
  }),
}));
vi.mock('@/lib/api/admin', async (original) => ({
  ...(await original<typeof import('@/lib/api/admin')>()),
  getAgentRunnerHosts: vi.fn(),
  getAgentRunnerHostCapacityHistory: vi.fn(),
}));

vi.mock('../AdminNavigation', () => ({ AdminNavigation: () => null }));

const drawn = vi.hoisted(() => ({ count: 0 }));
vi.mock('./ComputeResources', () => ({
  default: (props: {
    banners: ReactNode;
    hostsPending: boolean;
    renderHostControls: (hosts: string[]) => ReactNode;
  }) => {
    drawn.count += 1;
    return (
      <>
        {props.banners}
        <p>{props.hostsPending ? 'Reading hosts' : 'Hosts read'}</p>
        {props.renderHostControls(['runner-a'])}
      </>
    );
  },
}));

/** One pinned host, silent for ten minutes, whose capacity was sampled 12 seconds ago. */
const POOL: AgentRunnerHostPool = {
  host_settings_revision: 0,
  hosts: [
    host({
      host: 'runner-a',
      active: true,
      seconds_since_seen: 600,
      capacity: capacity({ sample_age_seconds: 12, freshness: 'fresh' }),
    }),
  ],
  active_host: 'runner-a',
  runtime_versions: {},
  execution_profile: 'trusted-v1',
  observed_at: '2026-09-11T12:34:31Z',
  host_settings: {},
  host_setting_definitions: [],
};

const pass = (ms: number) => act(async () => vi.advanceTimersByTimeAsync(ms));

/** One `act` per tick, as updates inside one are drawn once. */
async function tick(seconds: number) {
  for (let second = 0; second < seconds; second += 1) await pass(1_000);
}

function setHidden(hidden: boolean) {
  vi.spyOn(document, 'hidden', 'get').mockReturnValue(hidden);
  vi.spyOn(document, 'visibilityState', 'get').mockReturnValue(hidden ? 'hidden' : 'visible');
  fireEvent(document, new Event('visibilitychange'));
}

beforeEach(() => {
  vi.useFakeTimers();
  vi.mocked(getAgentRunnerHosts).mockReset();
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

it('offers Retry when the poll that replaced the first load fails', async () => {
  vi.mocked(getAgentRunnerHosts)
    .mockReturnValueOnce(deferred<AgentRunnerHostPool>().promise)
    .mockRejectedValueOnce(new Error('Service unavailable'))
    .mockResolvedValueOnce(POOL);
  render(<AdminHostsPage />);
  expect(screen.getByText('Reading hosts')).toBeVisible();
  setHidden(false);
  await pass(0);
  expect(screen.getByText('Hosts read')).toBeVisible();
  expect(screen.getByText('Service unavailable')).toBeVisible();

  fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
  await pass(0);
  expect(screen.getByRole('rowheader', { name: 'runner-a' })).toBeVisible();
  expect(screen.queryByText('Service unavailable')).not.toBeInTheDocument();
});

it('keeps the error and Retry of a failed first load while the polls after it fail too', async () => {
  vi.mocked(getAgentRunnerHosts).mockRejectedValue(new Error('Service unavailable'));
  render(<AdminHostsPage />);
  await pass(0);
  expect(screen.getByRole('button', { name: 'Retry' })).toBeVisible();

  const slow = deferred<AgentRunnerHostPool>();
  vi.mocked(getAgentRunnerHosts).mockReturnValueOnce(slow.promise);
  await pass(30_000);
  expect(getAgentRunnerHosts).toHaveBeenCalledTimes(2);
  expect(screen.getByRole('button', { name: 'Retry' })).toBeVisible();
  await act(async () => slow.reject(new Error('Still unavailable')));
  expect(screen.getByText('Still unavailable')).toBeVisible();
  expect(screen.getByRole('button', { name: 'Retry' })).toBeVisible();

  vi.mocked(getAgentRunnerHosts).mockResolvedValue(POOL);
  await pass(30_000);
  expect(screen.getByRole('rowheader', { name: 'runner-a' })).toBeVisible();
  expect(screen.queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument();
});

it('draws the page again when a reading expires, not every second', async () => {
  vi.mocked(getAgentRunnerHosts)
    .mockResolvedValueOnce(POOL)
    .mockReturnValue(deferred<AgentRunnerHostPool>().promise);
  render(<AdminHostsPage />);
  await pass(0);
  expect(screen.getByText(/last reported 10m ago/)).toBeVisible();
  const before = drawn.count;

  // The silence it states goes on counting by itself.
  await tick(70);
  expect(screen.getByText(/last reported 11m ago/)).toBeVisible();
  expect(screen.queryByText('Capacity stale')).not.toBeInTheDocument();
  expect(drawn.count).toBe(before);

  await tick(10);
  expect(screen.getByText('Capacity stale')).toBeVisible();
  expect(drawn.count).toBe(before + 1);
});

it('stops its clock while the tab is hidden, and is up to date as soon as it is shown', async () => {
  vi.mocked(getAgentRunnerHosts)
    .mockResolvedValueOnce(POOL)
    .mockReturnValue(deferred<AgentRunnerHostPool>().promise);
  render(<AdminHostsPage />);
  await pass(0);
  setHidden(true);
  const before = drawn.count;
  await tick(120);
  expect(drawn.count).toBe(before);
  expect(screen.getByText(/last reported 10m ago/)).toBeInTheDocument();

  setHidden(false);
  await pass(0);
  expect(screen.getByText('Capacity stale')).toBeVisible();
  expect(screen.getByText(/last reported 12m ago/)).toBeVisible();
});

it('leaves a slow history read to answer, and says that it loads until then', async () => {
  vi.mocked(getAgentRunnerHosts).mockResolvedValue(POOL);
  const slow = deferred<never>();
  vi.mocked(getAgentRunnerHostCapacityHistory).mockReturnValue(slow.promise);
  render(<AdminHostsPage />);
  await pass(0);
  fireEvent.click(screen.getByRole('button', { name: 'Show details for runner-a' }));
  await pass(45_000);
  expect(getAgentRunnerHostCapacityHistory).toHaveBeenCalledTimes(1);
  expect(screen.getByText('Loading history…')).toBeVisible();
  await act(async () => slow.reject(new Error('History unavailable')));
  expect(screen.getByText(/History unavailable/)).toBeVisible();
  expect(screen.queryByText('Loading history…')).not.toBeInTheDocument();
});
