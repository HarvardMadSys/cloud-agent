// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import { openReview, saveIn } from '@/components/features/admin/values/editingTestHelpers';
import { ToastProvider } from '@/components/providers/ToastProvider';
import { chooseOption } from '@/components/ui/__tests__/select';
import { lookupAccounts } from '@/lib/api/accountLookup';
import type { AccountEntry } from '@/lib/api/accounts';
import * as api from '@/lib/api/adminConfiguration';
import {
  getCloudLabAutoscaling,
  getComputeConnections,
  getComputeServers,
  type CloudLabAutoscalingSnapshot,
} from '@/lib/api/compute';
import { getAgentRunnerHosts } from '@/lib/api/admin';
import { appQueryClient } from '@/lib/query/appQueryClient';
import { accountIdentity } from '@/test/accounts';
import { runnerHost } from '@/test/runnerHost';
import { runnerPool } from '@/test/runnerPool';
import { ADA, configurationOf, settingsServer } from '@/test/settings';
import { allocation } from '@/test/adminOverview';
import { serverHost } from '@/test/compute';

import { openAbout } from '../aboutTestFixtures';
import { Summary } from './AllSettings';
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
  getRecentSaves: vi.fn(),
}));
vi.mock('@/lib/api/compute', async (original) => ({
  ...(await original<typeof import('@/lib/api/compute')>()),
  getCloudLabAutoscaling: vi.fn(),
  getComputeConnections: vi.fn(),
  getComputeServers: vi.fn(),
}));
vi.mock('@/lib/api/admin', async (original) => ({
  ...(await original<typeof import('@/lib/api/admin')>()),
  getAgentRunnerHosts: vi.fn(),
}));
vi.mock('./ComputeSettings', () => ({ default: () => null }));

const NAMED = {
  id: 'acc-ada',
  status: 'active',
  identity: accountIdentity({ user_name: 'Ada Marsh', label: 'ada.marsh@example.edu' }),
} as AccountEntry;

const WEB_ADDRESS = { key: 'web_base_url', label: 'Web address' };
const CREDENTIAL_KEY = { key: 'source_control_encryption_key', label: 'User credential key' };
const LEFT = {
  required: true,
  bootstrap_missing: [{ key: 'AGENT_ROOT', label: 'Settings encryption root key' }],
  groups: [
    {
      key: 'sign_in',
      label: 'Account mail links',
      required: true,
      configured: false,
      needs_setup: true,
      missing: [WEB_ADDRESS],
    },
    {
      key: 'credentials',
      label: 'User connections',
      required: true,
      configured: false,
      needs_setup: true,
      missing: [CREDENTIAL_KEY],
    },
    {
      key: 'gitlab',
      label: 'GitLab account connections',
      required: false,
      configured: false,
      needs_setup: true,
      missing: [{ key: 'gitlab_client_id', label: 'OAuth client ID' }, CREDENTIAL_KEY],
    },
    {
      key: 'compute',
      label: 'Compute credential storage',
      required: false,
      configured: false,
      needs_setup: false,
      missing: [{ key: 'compute_encryption_key', label: 'Server credential key' }],
    },
  ],
};

async function open(address = '/admin/settings', server = settingsServer()) {
  vi.mocked(api.getConfiguration).mockImplementation(async () => server.read());
  vi.mocked(api.saveConfiguration).mockImplementation(async (change) => server.save(change));
  vi.mocked(api.getRecentSaves).mockImplementation(async (limit, document) =>
    server.history(document, limit),
  );
  window.history.replaceState(null, '', address);
  render(
    <>
      <SettingsPages />
      <ToastProvider />
    </>,
  );
  await act(async () => {});
  return server;
}

const at = () => `${window.location.pathname}${window.location.search}${window.location.hash}`;
const field = () => screen.getByRole('searchbox', { name: 'Find a setting' });
const type = (value: string) => fireEvent.change(field(), { target: { value } });
const heading = (name: string | RegExp) => screen.getByRole('heading', { level: 2, name });
const control = (key: string) => document.getElementById(`setting-${key}`)!;
const row = (key: string) => control(key).closest<HTMLElement>('[data-setting]')!;
const rail = () => screen.getByRole('navigation', { name: 'Settings' });
const subject = (name: string) =>
  within(screen.getByRole('list', { name: 'Subjects' })).getByRole('link', {
    name: new RegExp(`^${name}`),
  });
/** jsdom lays nothing out. */
const drawn = () =>
  vi.spyOn(Element.prototype, 'getClientRects').mockReturnValue([{}] as unknown as DOMRectList);

// It loads after the settings: here before the first test, so that none waits for it.
beforeAll(() => Summary.load());
beforeEach(() => {
  appQueryClient.clear();
  vi.mocked(getComputeServers).mockRejectedValue(new Error('not part of this test'));
  vi.mocked(getAgentRunnerHosts).mockResolvedValue(
    runnerPool({ hosts: [runnerHost({ host: 'runner-a' })] }),
  );
  vi.mocked(getCloudLabAutoscaling).mockResolvedValue({
    policy: { enabled: true, min_hosts: 2, max_hosts: 6, provider_id: 'cloudlab' },
  } as CloudLabAutoscalingSnapshot);
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const withLeft = () => settingsServer({}, {}, LEFT);

describe('All settings', () => {
  it('says of each subject what it is set to and how much was changed', async () => {
    await open(
      '/admin/settings',
      settingsServer({
        'application/web_base_url': { value: 'https://agent.example.org/' },
        'application/accounts.signup_enabled': { value: true },
        'application/web_search_provider': { value: 'brave' },
        'application/brave_search_api_key': { configured: true },
        'application/github_app_id': { value: '7' },
        'application/alert_webhook_url': { configured: true },
      }),
    );
    expect(subject('General')).toHaveTextContent('Cloud Agent at agent.example.org1 changed');
    expect(subject('Sign-in')).toHaveTextContent('Sign-up open, an administrator approves');
    expect(subject('Email and SMS')).toHaveTextContent('SMTP, text messages off');
    expect(subject('Tasks')).toHaveTextContent(/\d+ running and \d+ queued turns per user/);
    expect(subject('Models')).toHaveTextContent(/of 5 own subscriptions allowed/);
    expect(subject('Integrations')).toHaveTextContent('GitHub, Brave Search2 changed');
    expect(subject('Sandboxes')).toHaveTextContent('2 cores, 4 GiB, containers');
    expect(subject('Servers')).toHaveTextContent('1 server');
    expect(subject('Auto-scaling')).toHaveTextContent('2 to 6 servers on CloudLab');
    expect(subject('Security')).toHaveTextContent('Server signing key');
    expect(subject('Alerts and logs')).toHaveTextContent('Alerts go to a webhook');
    expect(within(rail()).getByRole('link', { name: 'All settings' })).toHaveAttribute(
      'aria-current',
      'page',
    );
  });

  it('names no integration that something is missing for', async () => {
    const provider = 'application/web_search_provider';
    const states = {
      'application/github_app_id': { value: '7' },
      'application/gitlab_client_id': { value: 'abc' },
      [provider]: { value: 'serper' },
      'application/brave_search_api_key': { configured: true },
    };
    await open('/admin/settings', settingsServer(states, {}, LEFT));
    expect(subject('Integrations')).toHaveTextContent(/^IntegrationsGitHub\d/);
    cleanup();
    appQueryClient.clear();
    // The first with a key is then the only one with a key.
    await open(
      '/admin/settings',
      settingsServer({ ...states, [provider]: { value: 'auto' } }, {}, LEFT),
    );
    expect(subject('Integrations')).toHaveTextContent('GitHub, Brave Search');
  });

  it('counts the servers as their page does, with one that could not be created', async () => {
    const hosts = ['runner-a', 'runner-b'];
    vi.mocked(getAgentRunnerHosts).mockResolvedValue(
      runnerPool({ hosts: hosts.map((host) => runnerHost({ host })) }),
    );
    vi.mocked(getComputeServers).mockResolvedValue({
      allocations: [allocation('elm', { state: 'failed' })],
      hosts: hosts.map((host) => serverHost(host, 'online')),
      active_host: null,
      observed_at: '2026-12-21T12:00:00Z',
    });
    await open();
    await waitFor(() => expect(subject('Servers')).toHaveTextContent('3 servers'));
  });

  it('holds the place of the servers until they are read, and counts what is known then', async () => {
    let fail = (_: Error) => {};
    vi.mocked(getComputeServers).mockReturnValueOnce(new Promise((_, reject) => (fail = reject)));
    await open();
    expect(subject('Tasks')).toHaveTextContent('queued turns per user');
    expect(subject('Servers')).toHaveTextContent(/^Servers$/);
    expect(subject('Servers').querySelector('.ui-bone')).toBeInTheDocument();
    await act(async () => fail(new Error('not read')));
    expect(subject('Servers')).toHaveTextContent('Servers1 server');
  });

  it('leaves the line of the servers empty where none can be read', async () => {
    vi.mocked(getAgentRunnerHosts).mockRejectedValue(new Error('not read'));
    await open();
    expect(subject('Servers')).toHaveTextContent(/^Servers$/);
    expect(subject('Servers').querySelector('.ui-bone')).toBeNull();
  });

  it('lists what was changed, and follows a value that goes back to its default', async () => {
    await open(
      '/admin/settings',
      settingsServer({ 'application/site.app_name': { value: 'Lab' } }),
    );
    fireEvent.click(screen.getByRole('button', { name: 'Changed 1' }));
    expect(at()).toBe('/admin/settings?show=changed');
    expect(heading('1 changed')).toBeVisible();
    fireEvent.change(control('site.app_name'), { target: { value: 'Cloud Agent' } });
    saveIn(await openReview());
    await waitFor(() => expect(heading('0 changed')).toBeVisible());
    expect(screen.getByText('Every setting is at its default.')).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Show all' }));
    expect(at()).toBe('/admin/settings');
    expect(subject('General')).toBeVisible();
    // The record names the setting, both values and who saved it.
    const change = (await screen.findByRole('link', { name: 'Service name General' })).closest(
      'li',
    )!;
    expect(change).toHaveTextContent('Lab→ to Cloud Agent');
    expect(change).toHaveTextContent('Ada Marsh');
    expect(screen.getByRole('link', { name: 'Audit log' })).toHaveAttribute('href', '/admin/audit');
  });

  /** The newest saves, once they are read. */
  const recentSaves = async (count: number) => {
    const recent = within(await screen.findByRole('region', { name: 'Recently changed' }));
    await waitFor(() => expect(recent.getAllByRole('listitem')).toHaveLength(count));
    return recent.getAllByRole('listitem');
  };

  it('has one row for a save, and tells a person from access that belongs to nobody', async () => {
    const server = settingsServer();
    const saveAs = (changes: Record<string, unknown>, by?: typeof ADA) =>
      server.save({ documents: [{ document: 'application', reviewed_revision: 0, changes }] }, by);
    const two = { 'site.app_name': 'Lab', 'turns.max_running_per_user': 9 };
    saveAs(two);
    saveAs({ ...two, 'site.app_name': 'Ours', 'site.org_name': 'Us', max_attempts: 5 });
    saveAs({ 'site.app_name': 'A', 'site.org_name': 'B', max_attempts: 6, github_app_id: '7' });
    const nobody = { actor_type: 'break_glass', actor_id: 'admin-token', actor_label: null };
    saveAs({ 'site.app_name': 'Our agent' }, { ...ADA, ...nobody } as typeof ADA);
    await open('/admin/settings', server);
    const [newest, four, three, first] = await recentSaves(4);
    expect(newest).toHaveTextContent('Service name GeneralShared recovery tokenA→ to Our agent');
    expect(four).toHaveTextContent('4 settings');
    expect(four).toHaveTextContent('Service name, Organization name and 2 more');
    expect(three).toHaveTextContent('Service name, Organization name and Tries per turn');
    expect(first).toHaveTextContent(/2 settings.*Ada Marsh.*Service name and Running turns/);
    expect(within(first).getByRole('link')).toHaveAttribute('href', '/admin/audit?entry=1');
  });

  it('calls who saved it as the Audit log does, with the whole email under the pointer', async () => {
    vi.mocked(lookupAccounts).mockResolvedValue({ accounts: [NAMED] });
    const server = settingsServer();
    const change = { document: 'application', reviewed_revision: 0 } as const;
    const byLogin = { ...ADA, actor_label: 'ada.marsh' };
    server.save({ documents: [{ ...change, changes: { 'site.app_name': 'Lab' } }] }, byLogin);
    const mine = { ...ADA, actor_account_id: 'admin-a' };
    server.save({ documents: [{ ...change, changes: { 'site.app_name': 'Ours' } }] }, mine);
    await open('/admin/settings', server);
    const [own, hers] = await recentSaves(2);
    expect(within(own).getByText('You')).toBeVisible();
    expect(await within(hers).findByText('Ada Marsh')).toHaveAttribute(
      'title',
      'Ada Marsh, ada.marsh@example.edu (acc-ada)',
    );
    expect(hers).not.toHaveTextContent('ada.marsh');
  });

  it('has one row for a save of settings that are stored apart', async () => {
    const server = settingsServer();
    const part = (document: 'application' | 'servers', changes: Record<string, unknown>) => ({
      document,
      reviewed_revision: 0,
      changes,
    });
    const cpu = part('servers', { sandbox_cpu_millicores: 4000 });
    server.save({ documents: [part('application', { max_attempts: 5 }), cpu] });
    server.save({ documents: [part('servers', { sandbox_cpu_millicores: null })] });
    await open('/admin/settings', server);
    const [reset, both] = await recentSaves(2);
    expect(reset).toHaveTextContent('CPU Sandboxes');
    expect(reset).toHaveTextContent('4 cores→ to Default');
    expect(both).toHaveTextContent('2 settings');
    expect(both).toHaveTextContent('CPU and Tries per turn');
    expect(within(both).getByRole('link')).toHaveAttribute('href', '/admin/audit?entry=2');
  });

  it("names the server of a server's own value, and leads to it", async () => {
    const server = settingsServer();
    const change = { document: 'servers', reviewed_revision: 0 } as const;
    server.save({ documents: [{ ...change, changes: { sandbox_cpu_millicores: 4000 } }] });
    const [saved] = server.history('servers').changes;
    const given = { previous: 4000, value: null };
    const own = { ...saved, document: 'server', host: 'runner-a', ...given } as const;
    // Not one that this release knows.
    const unknownKey = { id: 9, at: '2026-12-29T11:00:00Z', key: 'no_such_setting' };
    const gone = { ...own, ...unknownKey, previous: null, value: 3 };
    await open('/admin/settings', server);
    cleanup();
    appQueryClient.clear();
    vi.mocked(api.getRecentSaves).mockResolvedValue({ changes: [gone, own], next_before: null });
    render(<SettingsPages />);
    const [unknown, cpu] = await recentSaves(2);
    expect(unknown).toHaveTextContent('no_such_setting runner-a');
    expect(unknown).toHaveTextContent('Not set→ to 3');
    expect(cpu).toHaveTextContent('CPU Sandboxes, runner-a');
    expect(cpu).toHaveTextContent('4 cores→ to As every server');
    const page = '/admin/servers/runner-a/settings';
    expect(within(cpu).getByRole('link')).toHaveAttribute('href', `${page}#sandbox_cpu_millicores`);
  });

  it('names what only one server has, and its lease, and leads to each', async () => {
    const server = settingsServer();
    server.save({
      documents: [
        { document: 'servers', reviewed_revision: 0, changes: { sandbox_cpu_millicores: 4000 } },
      ],
    });
    const [saved] = server.history('servers').changes;
    const at = (minute: number) => `2026-12-29T11:0${minute}:00Z`;
    const turns = { document: 'server', host: 'runner-a', key: 'slots', previous: null, value: 6 };
    const renewed = { document: 'lease', key: 'enabled', previous: false, value: true };
    const lease = { ...renewed, allocation_id: 'allocation-1' };
    const changes = [
      { ...saved, ...turns, id: 9, at: at(3) },
      { ...saved, ...lease, host: 'runner-a', id: 8, at: at(2) },
      { ...saved, ...lease, host: null, id: 7, at: at(1) },
    ] as api.SettingChange[];
    await open('/admin/settings', server);
    cleanup();
    appQueryClient.clear();
    vi.mocked(api.getRecentSaves).mockResolvedValue({ changes, next_before: null });
    render(<SettingsPages />);
    const rows = await recentSaves(3);
    expect(rows.map((row) => row.querySelector('a')?.textContent)).toEqual([
      'Turns at once runner-a',
      'Renew automatically Lease, runner-a',
      'Renew automatically Lease, allocation-1',
    ]);
    expect(rows.map((row) => row.querySelector('a')?.getAttribute('href'))).toEqual([
      '/admin/servers/runner-a/settings#slots',
      '/admin/servers/runner-a/lease#enabled',
      '/admin/servers/allocation-1/lease#enabled',
    ]);
    expect(rows[0]).toHaveTextContent('The number from its installation→ to 6');
    expect(rows[1]).toHaveTextContent('Off→ to On');
  });

  describe('names an SSH key as the audit log does', () => {
    const connections = vi.mocked(getComputeConnections);
    type Answer = Awaited<ReturnType<typeof getComputeConnections>>;
    const named = (...ids: string[]) =>
      ({
        connections: ids.map((id) => ({ id, name: `Key ${id}`, provider_id: 'existing_ssh' })),
      }) as Answer;
    const openChanged = async () => {
      const server = settingsServer({ 'compute/ssh_connection_id': { value: 'old' } });
      const changes = { ssh_connection_id: 'new' };
      server.save({ documents: [{ document: 'compute', reviewed_revision: 0, changes }] });
      await open('/admin/settings', server);
      return (await recentSaves(1))[0];
    };
    beforeEach(() => connections.mockReset());

    it('and says of one that was removed that it was', async () => {
      connections.mockResolvedValue(named('new'));
      const change = await openChanged();
      await waitFor(() => expect(change).toHaveTextContent('old (removed)→ to Key new'));
      // Once more for the one without a name, which could be newer than the first answer.
      expect(connections).toHaveBeenCalledTimes(2);
    });

    it('and keeps a place for the names until they are read', async () => {
      let answer = (_: Answer) => {};
      connections.mockReturnValue(new Promise((resolve) => (answer = resolve)));
      const change = await openChanged();
      expect(within(change).getByText('old to new')).toHaveClass('sr-only');
      await act(async () => answer(named('old', 'new')));
      expect(change).toHaveTextContent('Key old→ to Key new');
    });

    it('and says why where they cannot be read', async () => {
      connections.mockRejectedValue(new Error('No answer'));
      const change = await openChanged();
      const said = 'Could not read the names of cloud accounts and SSH keys: No answer';
      expect(await screen.findByText(said)).toBeVisible();
      expect(change).toHaveTextContent('old→ to new');
      connections.mockResolvedValue(named('old', 'new'));
      fireEvent.click(screen.getByRole('button', { name: 'Retry the names' }));
      await waitFor(() => expect(change).toHaveTextContent('Key old→ to Key new'));
    });

    it('and reads no names where no change has one', async () => {
      const server = settingsServer();
      const changes = { 'site.app_name': 'Lab' };
      server.save({ documents: [{ document: 'application', reviewed_revision: 0, changes }] });
      await open('/admin/settings', server);
      await recentSaves(1);
      expect(connections).not.toHaveBeenCalled();
    });
  });

  it('names a server that cannot take a sandbox now', async () => {
    const hosts = [runnerHost({ host: 'runner-a', status: 'offline' })];
    vi.mocked(getAgentRunnerHosts).mockResolvedValue(runnerPool({ hosts }));
    vi.mocked(getComputeServers).mockResolvedValue({
      allocations: [allocation('a-1', { name: 'hazel', nodes: [] })],
      hosts: [serverHost('runner-a', 'offline', { allocation_id: 'a-1' })],
      active_host: 'runner-a',
      observed_at: '2026-12-21T12:00:00Z',
    });
    const server = settingsServer({ 'servers/active_host': { value: 'runner-a' } });
    const changes = { active_host: '' };
    server.save({ documents: [{ document: 'servers', reviewed_revision: 0, changes }] });
    await open('/admin/settings', server);
    const [change] = await recentSaves(1);
    await waitFor(() => expect(change).toHaveTextContent('hazel→ to Any server'));
  });

  it.each([
    ['compute', 'Servers', 'servers'],
    ['autoscaling', 'Auto-scaling', 'auto-scaling'],
  ] as const)(
    'tells a change of %s, and finds nothing of its form twice',
    async (stored, page, address) => {
      const server = settingsServer({ [`${stored}/cloudlab.project`]: { value: 'old-lab' } });
      const changes = { 'cloudlab.project': 'new-lab' };
      server.save({ documents: [{ document: stored, reviewed_revision: 0, changes }] });
      await open('/admin/settings', server);
      const recent = within(await screen.findByRole('region', { name: 'Recently changed' }));
      const change = await recent.findByRole('listitem');
      expect(change).toHaveTextContent(`Project ${page}`);
      expect(change).toHaveTextContent('old-lab→ to new-lab');
      expect(recent.getByRole('link', { name: `Project ${page}` })).toHaveAttribute(
        'href',
        `/admin/settings/${address}#cloudlab.project`,
      );
      expect(subject(page)).not.toHaveTextContent('changed');
      type('cloudlab.project');
      expect(document.querySelector(`[data-setting^="${stored}/"]`)).toBeNull();
    },
  );

  it('lists what is left to set up under what waits for it, each setting once', async () => {
    await open('/admin/settings', withLeft());
    expect(subject('General')).toHaveTextContent('1 to set up');
    expect(subject('Security')).toHaveTextContent('1 to set up');
    fireEvent.click(await screen.findByRole('button', { name: 'To set up 4' }));
    expect(at()).toBe('/admin/settings?show=setup');
    const gitlab = screen.getByRole('region', { name: 'GitLab account connections' });
    expect(gitlab).toContainElement(control('gitlab_client_id'));
    expect(gitlab).toHaveTextContent('Also needs User credential key.');
    expect(screen.getByRole('region', { name: 'User connections' })).toContainElement(
      control('source_control_encryption_key'),
    );
    expect(screen.queryByText('Compute credential storage')).toBeNull();
    expect(
      screen.getByText(
        /Ask the deployment administrator to configure Settings encryption root key/,
      ),
    ).toBeVisible();
  });

  it('says that the settings are being read, then that nothing is left to set up', async () => {
    const server = settingsServer();
    let answer = () => {};
    server.read = vi.fn(
      () => new Promise((resolve) => (answer = () => resolve(configurationOf()))) as never,
    );
    await open('/admin/settings?show=setup', server);
    expect(screen.getByText('Loading settings…')).toBeInTheDocument();
    expect(screen.queryByText('Nothing is left to set up.')).toBeNull();
    await act(async () => answer());
    expect(await screen.findByRole('heading', { name: '0 to set up' })).toBeVisible();
    expect(screen.getByText('Nothing is left to set up.')).toBeVisible();
  });

  it('does not say that nothing is left where a server from before does not tell', async () => {
    const server = settingsServer();
    const { setup: _setup, ...before } = configurationOf();
    server.read = () => before as ReturnType<typeof configurationOf>;
    await open('/admin/settings?show=setup', server);
    expect(screen.getByRole('button', { name: 'To set up' })).toBeVisible();
    expect(screen.queryByText('Nothing is left to set up.')).toBeNull();
    expect(screen.queryByText('Loading settings…')).toBeNull();
    const notice = screen.getByRole('alert');
    expect(notice).toHaveTextContent(
      'Could not read what is left to set up: The server does not say it.',
    );
    server.read = () => configurationOf({}, {}, LEFT);
    fireEvent.click(within(notice).getByRole('button', { name: 'Retry' }));
    expect(await screen.findByRole('heading', { name: '4 to set up' })).toBeVisible();
  });

  it('keeps the focus on the chip that was pressed', async () => {
    await open(
      '/admin/settings',
      settingsServer({ 'application/site.app_name': { value: 'Lab' } }, {}, LEFT),
    );
    for (const [name, list] of [
      ['Changed 1', '1 changed'],
      ['To set up 4', '4 to set up'],
    ]) {
      const chip = await screen.findByRole('button', { name });
      chip.focus();
      fireEvent.click(chip);
      expect(heading(list)).toBeVisible();
      expect(screen.getByRole('button', { name, pressed: true })).toHaveFocus();
    }
    fireEvent.click(screen.getByRole('button', { pressed: true }));
    expect(at()).toBe('/admin/settings');
    expect(screen.getByRole('button', { name: 'To set up 4', pressed: false })).toHaveFocus();
  });

  it('keeps the settings when the changes cannot be read', async () => {
    vi.mocked(getCloudLabAutoscaling).mockRejectedValue(new Error('No answer'));
    const server = settingsServer();
    await open('/admin/settings', server);
    cleanup();
    appQueryClient.clear();
    vi.mocked(api.getRecentSaves).mockRejectedValue(new Error('Not Found'));
    render(<SettingsPages />);
    expect(await screen.findByText(/Could not read the newest changes: Not Found/)).toBeVisible();
    expect(subject('Tasks')).toHaveTextContent('queued turns per user');
  });

  it('says that the settings could not be read, with the subjects to go to', async () => {
    vi.mocked(api.getRecentSaves).mockResolvedValue({ changes: [], next_before: null });
    vi.mocked(api.getConfiguration).mockRejectedValue(new Error('No answer'));
    window.history.replaceState(null, '', '/admin/settings');
    render(<SettingsPages />);
    expect(await screen.findByText(/Could not read the settings: No answer/)).toBeVisible();
    expect(subject('Tasks')).toBeVisible();
  });
});

describe('Find a setting', () => {
  it('edits a hit in place, and brings the subject back with the change', async () => {
    await open('/admin/settings/general');
    type('Running turns per user');
    expect(screen.queryByRole('heading', { level: 2, name: /^General/ })).toBeNull();
    expect(within(rail()).queryByRole('link', { current: 'page' })).toBeNull();
    const key = 'turns.max_running_per_user';
    expect(within(row(key)).getByRole('link')).toHaveTextContent('Tasks › Limits per user');
    expect(
      screen.getByText(/^\d+ settings?$/, { selector: '[role="status"]' }),
    ).toBeInTheDocument();
    fireEvent.change(control(key), { target: { value: '9' } });
    // One Escape takes the entry back, the next one the search.
    fireEvent.keyDown(control(key), { key: 'Escape' });
    expect(field()).toHaveValue('Running turns per user');
    fireEvent.change(control(key), { target: { value: '9' } });
    fireEvent.keyDown(field(), { key: 'Escape' });
    expect(field()).toHaveValue('');
    expect(field()).toHaveFocus();
    expect(heading(/^General/)).toBeVisible();
    expect(within(rail()).getByRole('link', { name: /Tasks.*1 not saved/ })).toBeVisible();
  });

  it('opens a hit in its closed group and goes to its row', async () => {
    await open('/admin/settings/integrations');
    type('mcp_request_timeout_s');
    fireEvent.click(within(row('mcp_request_timeout_s')).getByRole('link'));
    expect(at()).toBe('/admin/settings/integrations#mcp_request_timeout_s');
    expect(field()).toHaveValue('');
    expect(heading(/^Integrations/)).toBeVisible();
    await waitFor(() => expect(control('mcp_request_timeout_s')).toHaveFocus());
  });

  it('leads to what is no published setting', async () => {
    await open('/admin/settings/general');
    type('revoke token');
    expect(screen.getByRole('link', { name: 'Admin tokens' })).toHaveAttribute(
      'href',
      '/admin/security#admin-tokens',
    );
    type('grow shrink');
    fireEvent.click(screen.getByRole('link', { name: 'Auto-scaling settings' }));
    expect(at()).toBe('/admin/settings/auto-scaling');
    expect(heading(/^Auto-scaling/)).toHaveFocus();
  });

  it('tells the setting that turns auto-scaling on from the page of its settings', async () => {
    await open();
    type('auto-scaling');
    const [setting, page] = screen
      .getAllByRole('link', { name: /^Auto-scaling/ })
      .filter((link) => !rail().contains(link));
    expect(setting.parentElement).toHaveTextContent(/^Auto-scalingAuto-scaling › Pool$/);
    expect(page.parentElement).toHaveTextContent(/^Auto-scaling settingsAuto-scaling$/);
  });

  it('leads from a setting that does not apply to the one that keeps it from it', async () => {
    await open('/admin/settings', settingsServer());
    type('Tencent SES region');
    expect(row('accounts.email_provider')).toBeVisible();
    expect(control('accounts.tencent_ses_region')).toBeNull();
    // A change that is not saved counts, as it does on the page of the setting.
    chooseOption(control('accounts.email_provider'), 'Tencent SES');
    expect(row('accounts.tencent_ses_region')).toBeVisible();
    expect(control('accounts.email_provider')).toBeNull();
  });

  it('shows the first results and the rest on request', async () => {
    await open();
    type('advanced');
    const rows = () => document.querySelectorAll('[data-setting]').length;
    expect(rows()).toBe(40);
    fireEvent.click(screen.getByRole('button', { name: /^Show \d+ more$/ }));
    expect(rows()).toBeGreaterThan(40);
    type('nothing like it');
    expect(screen.getByText('No setting matches.')).toBeVisible();
  });

  it('takes the focus with /, but not from a field', async () => {
    drawn();
    await open('/admin/settings/general');
    fireEvent.keyDown(control('site.app_name'), { key: '/' });
    expect(field()).not.toHaveFocus();
    fireEvent.keyDown(document.body, { key: '/' });
    expect(field()).toHaveFocus();
  });
});

it('says when the archive settings were saved last, and by whom', async () => {
  vi.mocked(lookupAccounts).mockResolvedValue({ accounts: [NAMED] });
  const server = settingsServer();
  server.save(
    {
      documents: [
        { document: 'sandbox-archive', reviewed_revision: 1, changes: { region: 'eu-west-1' } },
      ],
    },
    { ...ADA, actor_label: 'ada.marsh' },
  );
  await open('/admin/settings/sandboxes', server);
  await vi.dynamicImportSettled();
  const about = openAbout('Archives');
  // Its code came with the subject, so the read starts with the press.
  expect(api.getRecentSaves).toHaveBeenCalledWith(1, 'sandbox-archive', expect.anything());
  await waitFor(() => expect(about).toHaveTextContent(/Last saved Dec 29, 2026.* by Ada Marsh$/));
});
