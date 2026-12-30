// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { getAgentRunnerHosts, listAdminAuditLog } from '@/lib/api/admin';
import { getConfiguration } from '@/lib/api/adminConfiguration';
import { appQueryClient } from '@/lib/query/appQueryClient';
import { configurationOf } from '@/test/settings';

import { followAddressBar, search } from '../searchParamsTestFixtures';
import AdminAuditLogPage from './page';

vi.mock('next/navigation', async () =>
  (await import('../searchParamsTestFixtures')).navigationMock(),
);
vi.mock('@/components/providers', () => ({
  useAuth: () => ({ state: { user: { id: 'u-me' } } }),
}));
vi.mock('@/lib/api/adminSettings', () => ({
  getAgentAdminSettings: async () => ({ revision: 1, definitions: [], settings: {} }),
}));
vi.mock('@/lib/api/admin', () => ({ listAdminAuditLog: vi.fn(), getAgentRunnerHosts: vi.fn() }));
vi.mock('@/lib/api/compute', () => ({
  getComputeServers: async () => ({
    allocations: [{ id: 'allocation-1', name: 'hazel' }],
    hosts: [{ host: 'compute-1', allocation_id: 'allocation-1' }],
  }),
  getComputeConnections: async () => ({ connections: [] }),
}));
vi.mock('@/lib/api/adminConfiguration', () => ({ getConfiguration: vi.fn() }));

const TURNS = { document: 'application', key: 'turns.max_running_per_user' };
const LINK = 'document=application&setting=turns.max_running_per_user&actors=all';

const cross = () => screen.getByRole('button', { name: 'Remove the filter Setting' });
/** What the log was asked for last. */
const asked = () => vi.mocked(listAdminAuditLog).mock.lastCall?.[0];

beforeEach(() => {
  appQueryClient.clear();
  followAddressBar();
  window.history.replaceState(null, '', '/admin/audit');
  vi.mocked(getAgentRunnerHosts).mockResolvedValue({ host_setting_definitions: [] } as never);
  vi.mocked(getConfiguration).mockReset().mockResolvedValue(configurationOf());
  vi.mocked(listAdminAuditLog)
    .mockReset()
    .mockResolvedValue({
      entries: [],
      next_before: null,
      write_failures: { count: 0, latest_at: null },
    });
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe('the Audit log of one setting', () => {
  it.each([
    ['of the deployment', TURNS, 'Running turns'],
    [
      'on one server',
      { document: 'server', key: 'sandbox_cpu_millicores', host: 'compute-1' },
      'CPU on hazel',
    ],
  ])('names a setting %s, and its cross ends it', async (_which, setting, name) => {
    const { key, ...place } = setting;
    search.value = new URLSearchParams({ ...place, setting: key, actors: 'all' }).toString();
    render(<AdminAuditLogPage />);
    expect(await screen.findByText(name)).toBeVisible();
    expect(asked()).toMatchObject({ actors: 'all', setting });

    fireEvent.click(cross());
    await waitFor(() => expect(asked()).toMatchObject({ actors: 'all', setting: null }));
    expect(window.location.search).toBe('?actors=all');
  });

  it('has an outline for the name until it is read, and the key of one it cannot read', async () => {
    let fail = () => {};
    vi.mocked(getConfiguration).mockReturnValue(
      new Promise((_, reject) => (fail = () => reject(new Error('Connection lost')))),
    );
    search.value = LINK;
    render(<AdminAuditLogPage />);
    const chip = screen.getByText('Setting').parentElement!;
    expect(chip.querySelector('[class*="animate-pulse"]')).not.toBeNull();
    expect(chip).toHaveTextContent(/^Setting$/);
    await act(async () => fail());
    expect(chip).toHaveTextContent(/^Settingturns\.max_running_per_user$/);
    expect(cross()).toBeVisible();
  });

  it('stays with Clear filters, which goes once nothing else narrows it', async () => {
    search.value = `${LINK}&q=runner&period=7d`;
    window.history.replaceState(null, '', `/admin/audit?${search.value}`);
    render(<AdminAuditLogPage />);
    expect(await screen.findByText('Running turns')).toBeVisible();
    await screen.findByText('No entries match');

    fireEvent.click(screen.getAllByRole('button', { name: 'Clear filters' })[0]);
    await waitFor(() =>
      expect(asked()).toMatchObject({ actors: 'all', setting: TURNS, q: null, since: null }),
    );
    expect(window.location.search).toBe(`?${LINK}`);
    expect(cross()).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Clear filters' })).not.toBeInTheDocument();
  });
});
