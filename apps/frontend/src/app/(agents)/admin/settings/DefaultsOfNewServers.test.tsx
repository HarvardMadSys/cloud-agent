// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import toast from 'react-hot-toast';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { openReview, saveBar, saveIn } from '@/components/features/admin/values/editingTestHelpers';
import { ToastProvider } from '@/components/providers/ToastProvider';
import * as api from '@/lib/api/adminConfiguration';
import { appQueryClient } from '@/lib/query/appQueryClient';
import { autoscalingPool } from '@/test/autoscaling';
import { fakePollTimers } from '@/test/pollTimers';
import { runnerPool } from '@/test/runnerPool';
import { settingsServer } from '@/test/settings';

import { openAbout } from '../aboutTestFixtures';
import { SettingsPages } from './SettingsPages';

vi.mock('next/navigation', async () => (await import('@/test/windowNavigation')).windowNavigation);
vi.mock('@/components/providers/AuthProvider', async (original) => ({
  ...(await original<typeof import('@/components/providers/AuthProvider')>()),
  useSignedInAccount: () => 'admin-a',
}));
vi.mock('@/lib/api/adminConfiguration', async (original) => ({
  ...(await original<typeof import('@/lib/api/adminConfiguration')>()),
  getConfiguration: vi.fn(),
  saveConfiguration: vi.fn(),
  getRecentSaves: vi.fn(async () => ({ changes: [], next_before: null })),
}));
vi.mock('@/lib/api/admin', async (original) => ({
  ...(await original<typeof import('@/lib/api/admin')>()),
  getAgentRunnerHosts: vi.fn(async () => runnerPool({ hosts: [] })),
  listAdminAuditLog: vi.fn(async () => ({ entries: [], next_before_id: null })),
}));
vi.mock('@/lib/api/compute', async (original) => {
  const notHere = vi.fn(async () => Promise.reject(new Error('not part of this test')));
  return {
    ...(await original<typeof import('@/lib/api/compute')>()),
    getCloudLabAutoscaling: vi.fn(async () => autoscalingPool()),
    getCloudLabPreferredNodes: notHere,
    getComputeAutomaticSetup: notHere,
    getComputeConnections: notHere,
    getComputeProviders: notHere,
    getComputeServers: notHere,
    getComputeSetups: notHere,
  };
});

const SERVERS = '/admin/settings/servers';
const POOL = '/admin/settings/auto-scaling';
const LEASE = 'cloudlab.duration';
const PROJECT = 'cloudlab.project';
const save = vi.mocked(api.saveConfiguration);

type Values = Record<string, string | number>;
const saved = (document: string, values: Values) =>
  Object.entries(values).map(([key, value]) => [`${document}/${key}`, { value }]);

/** The pages over a server with these values. Auto-scaling is off. */
async function open(ofNewServers: Values, ofAutoScaling: Values = {}) {
  const server = settingsServer(
    Object.fromEntries([...saved('compute', ofNewServers), ...saved('autoscaling', ofAutoScaling)]),
  );
  vi.mocked(api.getConfiguration).mockImplementation(async () => server.read());
  save.mockImplementation(async (change) => server.save(change));
  window.history.replaceState(null, '', SERVERS);
  render(
    <>
      <SettingsPages />
      <ToastProvider />
    </>,
  );
  await waitFor(() => expect(api.getConfiguration).toHaveBeenCalled());
  await act(() => vi.dynamicImportSettled());
  return server;
}

const go = async (address: string) => {
  act(() => window.history.pushState(null, '', address));
  await act(() => vi.dynamicImportSettled());
};
const ofServers = (key: string) => document.getElementById(`setting-${key}`) as HTMLInputElement;
const ofPool = (key: string) => ofServers(`autoscaling.${key}`);
const row = (key: string) => ofPool(key).closest<HTMLElement>('[data-setting]')!;
/** One letter after the other, each added to what the field shows by then. */
function type(input: HTMLInputElement, text: string) {
  fireEvent.change(input, { target: { value: '' } });
  for (const letter of text)
    fireEvent.change(input, { target: { value: `${input.value}${letter}` } });
}
const sent = () =>
  Object.fromEntries(
    save.mock.lastCall![0].documents.map(({ document: name, changes }) => [name, changes]),
  );
const changesIn = (review: HTMLElement) =>
  within(review)
    .getAllByRole('listitem')
    .map((line) => line.textContent);

beforeEach(() => {
  appQueryClient.clear();
  save.mockReset();
});
afterEach(() => {
  act(() => toast.remove());
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe('A value of auto-scaling, while the one of new servers is edited and not saved', () => {
  it('stays where it is the one that new servers had, and is saved with the other', async () => {
    await open({ [LEASE]: 24 });
    type(ofServers(LEASE), '3');
    await go(POOL);
    expect(ofPool(LEASE)).toHaveValue('3');
    type(ofPool(LEASE), '1');
    expect(ofPool(LEASE)).toHaveValue('1');

    const review = await openReview();
    expect(changesIn(review)).toEqual([
      expect.stringContaining('From1 dayto3 days'),
      expect.stringContaining('From3 daysto1 day'),
    ]);
    saveIn(review);
    await waitFor(() => expect(save).toHaveBeenCalled());
    expect(sent()).toEqual({ compute: { [LEASE]: 72 }, autoscaling: { [LEASE]: 24 } });
    await waitFor(() => expect(saveBar()).toHaveAttribute('inert'));
    expect(ofPool(LEASE)).toHaveValue('1');
    expect(row(LEASE)).not.toHaveTextContent('Default of new servers');
  });

  it('takes a text letter by letter, also through what new servers had', async () => {
    await open({ [PROJECT]: 'lab' });
    type(ofServers(PROJECT), 'zzz');
    await go(POOL);
    type(ofPool(PROJECT), 'lab-two');
    expect(ofPool(PROJECT)).toHaveValue('lab-two');
    type(ofPool(PROJECT), 'lab');
    expect(ofPool(PROJECT)).toHaveValue('lab');
  });

  it('stays while the other one is typed, which can be the saved one on the way', async () => {
    await open({ [PROJECT]: 'lab' });
    type(ofServers(PROJECT), 'zzz');
    await go(POOL);
    type(ofPool(PROJECT), 'lab');
    await go(SERVERS);
    type(ofServers(PROJECT), 'lab-two');
    await go(POOL);
    expect(ofPool(PROJECT)).toHaveValue('lab');
    expect(changesIn(await openReview())).toEqual([
      expect.stringContaining('Fromlabtolab-two'),
      expect.stringContaining('Fromlab-twotolab'),
    ]);
  });

  it('is a change of its own once the edit it agreed with is undone', async () => {
    await open({ [LEASE]: 24 });
    type(ofServers(LEASE), '3');
    await go(POOL);
    type(ofPool(LEASE), '3');
    // Until then auto-scaling has it from new servers.
    expect(within(saveBar()).getByText('1 unsaved change')).toBeVisible();
    await go(SERVERS);
    fireEvent.keyDown(ofServers(LEASE), { key: 'Escape' });
    expect(ofServers(LEASE)).toHaveValue('1');
    await go(POOL);
    expect(ofPool(LEASE)).toHaveValue('3');
    const review = await openReview();
    expect(changesIn(review)).toEqual([expect.stringContaining('From1 dayto3 days')]);
    saveIn(review);
    await waitFor(() => expect(save).toHaveBeenCalled());
    expect(sent()).toEqual({ autoscaling: { [LEASE]: 72 } });
  });

  it('can be the default that is about to come, also over one that is the default now', async () => {
    await open({ [LEASE]: 24 }, { [LEASE]: 24 });
    type(ofServers(LEASE), '3');
    await go(POOL);
    expect(ofPool(LEASE)).toHaveValue('1');
    const about = await openAbout('Lease length');
    fireEvent.click(within(about).getByRole('button', { name: 'Use default' }));
    expect(ofPool(LEASE)).toHaveValue('3');
    saveIn(await openReview());
    await waitFor(() => expect(saveBar()).toHaveAttribute('inert'));
    expect(sent()).toEqual({ compute: { [LEASE]: 72 }, autoscaling: { [LEASE]: null } });
    expect(row(LEASE)).toHaveTextContent('Default of new servers');
  });

  it('does not come back over what is saved later, once neither edit was one', async () => {
    fakePollTimers();
    const server = await open({ [LEASE]: 24 });
    type(ofServers(LEASE), '3');
    await go(POOL);
    type(ofPool(LEASE), '1');
    await go(SERVERS);
    fireEvent.keyDown(ofServers(LEASE), { key: 'Escape' });
    expect(saveBar()).toHaveAttribute('inert');
    server.save({
      documents: [{ document: 'compute', reviewed_revision: 1, changes: { [LEASE]: 72 } }],
    });
    // The page reads its settings again.
    await act(() => vi.advanceTimersByTimeAsync(30_000));
    expect(ofServers(LEASE)).toHaveValue('3');
    expect(saveBar()).toHaveAttribute('inert');
    await go(POOL);
    expect(ofPool(LEASE)).toHaveValue('3');
  });

  it('leaves nothing behind once the edit it agreed with is saved', async () => {
    await open({ [LEASE]: 24 });
    type(ofServers(LEASE), '3');
    await go(POOL);
    type(ofPool(LEASE), '3');
    saveIn(await openReview());
    await waitFor(() => expect(saveBar()).toHaveAttribute('inert'));
    expect(sent()).toEqual({ compute: { [LEASE]: 72 } });
    expect(row(LEASE)).toHaveTextContent('Default of new servers');
    // It follows the next edit too: no value of its own was kept.
    await go(SERVERS);
    type(ofServers(LEASE), '5');
    await go(POOL);
    expect(ofPool(LEASE)).toHaveValue('5');
    expect(screen.getByText('1 unsaved change')).toBeVisible();
  });
});
