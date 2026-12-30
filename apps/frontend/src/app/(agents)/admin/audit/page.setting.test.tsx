// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { listAdminAuditLog, type AdminAuditLogEntry } from '@/lib/api/admin';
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
vi.mock('@/lib/api/admin', () => ({ listAdminAuditLog: vi.fn() }));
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
    [
      'that only one server has',
      { document: 'server', key: 'slots', host: 'compute-1' },
      'Turns at once on hazel',
    ],
    [
      'of its lease',
      { document: 'lease', key: 'enabled', allocation_id: 'allocation-1' },
      'Renew automatically on hazel',
    ],
    [
      'that two providers have',
      { document: 'compute', key: 'cloudlab.duration' },
      'CloudLab lease length',
    ],
    [
      'that auto-scaling has a value of its own for',
      { document: 'autoscaling', key: 'cloudlab.duration' },
      'CloudLab lease length of auto-scaling',
    ],
    [
      'whose name others have in another document',
      { document: 'sandbox-archive', key: 'region' },
      'Archive region',
    ],
    [
      'of a lease that is gone',
      { document: 'lease', key: 'enabled', allocation_id: 'allocation-9' },
      'Renew automatically on allocation-9',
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

it('has a chip for each where an address names an account and a thing', async () => {
  search.value = 'user=acct-7&target_type=host&target_id=runner-a';
  window.history.replaceState(null, '', `/admin/audit?${search.value}`);
  render(<AdminAuditLogPage />);
  await screen.findByText('No entries match');
  expect(asked()).toMatchObject({ user: 'acct-7', target: { type: 'host', id: 'runner-a' } });
  expect(screen.getByText('And about').parentElement).toHaveTextContent('Server runner-a');
  expect(screen.queryByRole('button', { name: 'Clear filters' })).not.toBeInTheDocument();

  fireEvent.click(screen.getByRole('button', { name: 'Remove the filter Only about' }));
  await waitFor(() =>
    expect(asked()).toMatchObject({ user: null, target: { type: 'host', id: 'runner-a' } }),
  );
  expect(screen.getByText('Only about').parentElement).toHaveTextContent('Server runner-a');
});

it.each(['Only about', 'And about', 'Setting'])(
  'returns by Back to all that a link named, after the cross of %s',
  async (chip) => {
    const link = `user=acct-7&target_type=host&target_id=runner-a&${LINK}`;
    search.value = link;
    window.history.replaceState(null, '', `/admin/audit?${link}`);
    render(<AdminAuditLogPage />);
    await screen.findByText('Running turns');
    const crosses = () => screen.getAllByRole('button', { name: /^Remove the filter/ }).length;
    const before = crosses();

    fireEvent.click(screen.getByRole('button', { name: `Remove the filter ${chip}` }));
    await waitFor(() => expect(crosses()).toBe(before - 1));
    window.history.back();
    await waitFor(() => expect(crosses()).toBe(before));
    expect(window.location.search).toBe(`?${link}`);
  },
);

describe('an entry about settings', () => {
  const entry = (target_id: string, action: string, changes: object): AdminAuditLogEntry => ({
    id: 1,
    action,
    category: 'settings',
    kind: 'change',
    actor_id: 'admin:u-me',
    actor_type: 'admin',
    actor_account_id: 'u-me',
    actor_label: 'me',
    actor_deleted: false,
    actor_erased: false,
    actor_token: null,
    admin_ip: '203.0.113.9',
    target_user_id: null,
    subject_label: null,
    subject_deleted: false,
    subject_erased: false,
    target_type: 'setting',
    target_id,
    target_label: null,
    details: { changes },
    success: true,
    outcome: 'applied',
    result: null,
    result_at: null,
    progress_at: null,
    reason: null,
    created_at: '2026-12-21T12:00:00Z',
  });
  const fact = (label: string) =>
    within(screen.getByRole('dialog')).getByText(label, { selector: 'dt' }).nextElementSibling;

  it.each([
    {
      of: 'Settings of the service',
      saved: entry('application', 'agent.settings.update', {
        'accounts.session_ttl_days': { previous: 30, value: 1 },
      }),
      name: 'Sign in again after',
      href: '/admin/settings/sign-in#accounts.session_ttl_days',
    },
    {
      of: 'Settings of all servers',
      saved: entry('host_defaults', 'agent.host_settings.set', {
        agent_timeout_s: { previous: 3600, value: 7200 },
        // It is no setting now.
        gone_since: { previous: 1, value: 2 },
      }),
      name: 'Longest turn',
      href: '/admin/settings/sandboxes#agent_timeout_s',
    },
    {
      of: 'Server setup',
      saved: entry('server_setup', 'agent.compute.server_setup.set', {
        'server_setup.slots': { previous: 2, value: 3 },
      }),
      name: 'Servers prepared for',
      href: '/admin/settings/servers#server_setup.slots',
    },
  ])('says $of, and leads to the row of each', async ({ of, saved, name, href }) => {
    vi.mocked(listAdminAuditLog).mockResolvedValue({
      entries: [saved],
      next_before: null,
      write_failures: { count: 0, latest_at: null },
    });
    render(<AdminAuditLogPage />);
    fireEvent.click(await screen.findByRole('button', { name: /^Changed/ }));
    expect(fact('On')).toHaveTextContent(`${of}Show only this`);
    expect(fact('Object')).toHaveTextContent(`setting ${saved.target_id}`);
    expect(await screen.findByRole('link', { name })).toHaveAttribute('href', href);
    expect(screen.queryByRole('link', { name: 'gone since' })).toBeNull();
  });
});
