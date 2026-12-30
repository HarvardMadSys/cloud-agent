// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { lookupAccounts } from '@/lib/api/accountLookup';
import { listAdminAuditLog } from '@/lib/api/admin';
import type { AdminAuditLogEntry } from '@/lib/api/admin';
import { getConfiguration } from '@/lib/api/adminConfiguration';
import { getComputeConnections, getComputeServers, getComputeSetups } from '@/lib/api/compute';
import { appQueryClient } from '@/lib/query/appQueryClient';
import { saveFile } from '@/lib/saveFile';
import { APIError } from '@/lib/utils/errors';
import { auditEntry } from '@/test/adminOverview';
import { deferred } from '@/test/deferred';
import { configurationOf } from '@/test/settings';

import { followAddressBar, search } from '../searchParamsTestFixtures';
import AdminAuditLogPage from './page';
import { NAMES_WAIT_MS } from './useRecordNames';

vi.mock('next/navigation', async () =>
  (await import('../searchParamsTestFixtures')).navigationMock(),
);
vi.mock('@/components/providers', () => ({
  useAuth: () => ({ state: { user: { id: 'u-me' } } }),
}));
vi.mock('@/components/providers/AuthProvider', () => ({ useSignedInAccount: () => 'u-me' }));
vi.mock('@/lib/api/admin', () => ({ listAdminAuditLog: vi.fn() }));
vi.mock('@/lib/api/compute', () => ({
  getComputeServers: vi.fn(),
  getComputeConnections: vi.fn(),
  getComputeSetups: vi.fn(),
}));
vi.mock('@/lib/api/adminConfiguration', () => ({ getConfiguration: vi.fn() }));
vi.mock('@/lib/saveFile', () => ({ saveFile: vi.fn() }));

const list = vi.mocked(listAdminAuditLog);
const connections = vi.mocked(getComputeConnections);
const servers = vi.mocked(getComputeServers);
const setups = vi.mocked(getComputeSetups);
type Connections = Awaited<ReturnType<typeof getComputeConnections>>;

const named = (...ids: string[]) =>
  ({
    connections: ids.map((id) => ({ id, name: `Key ${id}`, provider_id: 'existing_ssh' })),
  }) as Connections;

let next = 0;
const added = (id: string): AdminAuditLogEntry =>
  auditEntry((next += 1), {
    action: 'agent.compute.connection.create',
    target_type: 'compute_connection',
    target_id: id,
    target_label: null,
    details: { connection_id: id },
  });
const holds = (...entries: AdminAuditLogEntry[]) =>
  list.mockResolvedValue({
    entries,
    next_before: null,
    write_failures: { count: 0, latest_at: null },
  });

type Servers = Awaited<ReturnType<typeof getComputeServers>>;
const HAZEL = {
  allocations: [{ id: 'allocation-1', name: 'hazel' }],
  hosts: [{ host: 'compute-1', allocation_id: 'allocation-1' }],
} as Servers;
const onServer = (target_id: string) =>
  auditEntry((next += 1), {
    action: 'agent.runner_host.drain',
    target_type: 'host',
    target_id,
    target_user_id: null,
    subject_label: null,
    details: { host: target_id },
  });
const stoppedOn = (host: string) =>
  auditEntry((next += 1), {
    action: 'agent.sandbox.stop',
    category: 'sandboxes',
    target_type: 'sandbox',
    target_id: 'asbx_1',
    details: { host },
  });

/** What the open entry says beside `label`. */
const fact = (label: string) =>
  within(screen.getByRole('dialog')).getByText(label, { selector: 'dt' })
    .nextElementSibling as HTMLElement;
const outline = (element: Element) => element.querySelector('[class*="animate-pulse"]');
/** What the rows say was done. */
const rows = () =>
  screen
    .getAllByRole('row')
    .slice(1)
    .map((row) => within(row).getAllByRole('button')[0].textContent);
const open = async () => {
  render(<AdminAuditLogPage />);
  await waitFor(() => expect(rows().length).toBeGreaterThan(0));
};
const savedRows = async () => {
  const { entries } = JSON.parse(await vi.mocked(saveFile).mock.calls[0][0].text());
  return entries.map(({ description }: { description: string }) => description);
};
const exported = async () => {
  fireEvent.click(screen.getByRole('button', { name: 'Export' }));
  fireEvent.click(screen.getByRole('menuitem', { name: 'Export JSON' }));
  await waitFor(() => expect(saveFile).toHaveBeenCalled());
  return savedRows();
};

beforeEach(() => {
  appQueryClient.clear();
  followAddressBar();
  window.history.replaceState(null, '', '/admin/audit');
  connections.mockReset().mockResolvedValue(named());
  servers
    .mockReset()
    .mockResolvedValue({ allocations: [], hosts: [] } as unknown as Awaited<
      ReturnType<typeof getComputeServers>
    >);
  vi.mocked(getConfiguration).mockReset().mockResolvedValue(configurationOf());
  vi.mocked(saveFile).mockReset();
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe('the names of keys and cloud accounts in the Audit log', () => {
  it('come again with Refresh', async () => {
    connections.mockResolvedValue(named('lab'));
    holds(added('lab'));
    await open();
    await waitFor(() => expect(rows()).toEqual(['Added the SSH key Key lab']));

    connections.mockResolvedValue({
      connections: named('lab').connections.map((one) => ({ ...one, name: 'Renamed' })),
    });
    fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));
    await waitFor(() => expect(rows()).toEqual(['Added the SSH key Renamed']));
  });

  it('are read once more for the IDs without one, and say which of them are gone', async () => {
    connections.mockResolvedValueOnce(named()).mockResolvedValue(named('new'));
    holds(added('new'), added('gone-one'), added('gone-two'));
    await open();
    await waitFor(() =>
      expect(rows()).toEqual([
        'Added the SSH key Key new',
        'Added the cloud account or SSH key gone-one (removed)',
        'Added the cloud account or SSH key gone-two (removed)',
      ]),
    );
    expect(connections).toHaveBeenCalledTimes(2);
  });

  it('have an outline while they are read, and nothing is told as removed', async () => {
    let answer = (_: Connections) => {};
    connections.mockReturnValue(new Promise((resolve) => (answer = resolve)));
    holds(added('lab'));
    await open();
    const [, row] = screen.getAllByRole('row');
    expect(outline(row)).not.toBeNull();
    expect(row).toHaveTextContent('Added the cloud account or SSH key lab');
    expect(row).not.toHaveTextContent('removed');
    fireEvent.click(within(row).getAllByRole('button')[0]);
    const drawer = await screen.findByRole('dialog');
    expect(outline(within(drawer).getByRole('heading'))).not.toBeNull();

    await act(async () => answer(named('lab')));
    expect(rows()).toEqual(['Added the SSH key Key lab']);
    expect(outline(row)).toBeNull();
    expect(within(drawer).getByRole('heading')).toHaveTextContent(/^Added the SSH key Key lab$/);
    expect(outline(drawer)).toBeNull();
  });

  it('that cannot be read leave the ID, and a notice that reads them again', async () => {
    connections.mockRejectedValue(new Error('Connection lost'));
    holds(added('lab'));
    await open();
    const notice = await screen.findByText(
      'Could not read the names of cloud accounts and SSH keys: Connection lost',
    );
    expect(rows()).toEqual(['Added the cloud account or SSH key lab']);

    connections.mockResolvedValue(named('lab'));
    fireEvent.click(screen.getByRole('button', { name: 'Retry the names' }));
    await waitFor(() => expect(rows()).toEqual(['Added the SSH key Key lab']));
    expect(notice).not.toBeInTheDocument();
  });

  it('that the server refuses are not known, and not told as removed', async () => {
    connections.mockRejectedValue(new APIError('forbidden', 'Forbidden', 403));
    holds(added('lab'));
    await open();
    await screen.findByText(
      'Could not read the names of cloud accounts and SSH keys: The server refused.',
    );
    expect(rows()).toEqual(['Added the cloud account or SSH key lab']);
    connections.mockResolvedValue(named('lab'));
    fireEvent.click(screen.getByRole('button', { name: 'Retry the names' }));
    await waitFor(() => expect(rows()).toEqual(['Added the SSH key Key lab']));
  });

  it('are read for the entry of a link too, which may be among none of the rows', async () => {
    const entry = added('lab');
    list.mockImplementation(async (query) => ({
      entries: query?.limit === 1 ? [entry] : [],
      next_before: null,
      write_failures: { count: 0, latest_at: null },
    }));
    connections.mockResolvedValueOnce(named()).mockResolvedValue(named('lab'));
    search.value = `entry=${entry.id}`;
    render(<AdminAuditLogPage />);
    expect(await screen.findByRole('dialog', { name: 'Added the SSH key Key lab' })).toBeVisible();
    expect(connections).toHaveBeenCalledTimes(2);
  });

  it('that cannot be read are of no matter to a page that needs none', async () => {
    connections.mockRejectedValue(new Error('Connection lost'));
    holds(auditEntry(1, { action: 'agent.database.pgadmin.open' }));
    await open();
    await waitFor(() => expect(connections).toHaveBeenCalled());
    await act(async () => {});
    expect(screen.queryByText(/Could not read the names/)).not.toBeInTheDocument();
  });

  it('are waited for by an export, which says the ID of one it cannot name', async () => {
    let answer = (_: Connections) => {};
    connections.mockReturnValue(new Promise((resolve) => (answer = resolve)));
    holds(added('lab'), added('gone-one'));
    await open();
    const said = exported();
    await act(async () => {});
    expect(saveFile).not.toHaveBeenCalled();
    connections.mockResolvedValue(named('lab'));
    await act(async () => answer(named('lab')));
    expect(await said).toEqual([
      'Added the SSH key Key lab',
      'Added the cloud account or SSH key gone-one (removed)',
    ]);
  });

  it('that an export cannot read are the IDs in it', async () => {
    connections.mockRejectedValue(new Error('Connection lost'));
    holds(added('lab'));
    await open();
    expect(await exported()).toEqual(['Added the cloud account or SSH key lab']);
  });
});

describe('the drawer of a link to an entry', () => {
  const drawer = () => screen.getByRole('dialog');

  it('comes with the names in it, and until then as an outline', async () => {
    let answer = (_: Connections) => {};
    connections.mockReturnValue(new Promise((resolve) => (answer = resolve)));
    const entry = added('lab');
    holds(entry);
    search.value = `entry=${entry.id}`;
    await open();
    expect(drawer()).toHaveAccessibleName(`Entry #${entry.id}`);
    expect(drawer()).not.toHaveTextContent('lab');
    expect(within(drawer()).getByRole('status')).toHaveTextContent('Loading the entry…');

    await act(async () => answer(named('lab')));
    expect(drawer()).toHaveAccessibleName('Added the SSH key Key lab');
    expect(outline(drawer())).toBeNull();
  });

  it('waits for the names of servers too', async () => {
    const answer = deferred<Servers>();
    servers.mockReturnValue(answer.promise);
    const entry = onServer('compute-1');
    holds(entry);
    search.value = `entry=${entry.id}`;
    await open();
    expect(drawer()).toHaveAccessibleName(`Entry #${entry.id}`);
    await act(async () => answer.resolve(HAZEL));
    expect(drawer()).toHaveAccessibleName('Paused new work on hazel');
    expect(fact('On')).toHaveTextContent('Server hazel');
  });

  it('waits for its people too, also where the list has the entry already', async () => {
    const answer = deferred<Awaited<ReturnType<typeof lookupAccounts>>>();
    vi.mocked(lookupAccounts).mockReturnValueOnce(answer.promise);
    const entry = auditEntry((next += 1), { actor_account_id: 'u-kit', target_user_id: 'u-lee' });
    holds(entry);
    search.value = `entry=${entry.id}`;
    await open();
    expect(drawer()).toHaveAccessibleName(`Entry #${entry.id}`);
    await act(async () => answer.resolve({ accounts: [] }));
    expect(drawer()).toHaveAccessibleName(/^Suspended/);
  });

  it('waits for a name no longer than a moment', async () => {
    connections.mockReturnValue(new Promise(() => {}));
    const entry = added('lab');
    holds(entry);
    search.value = `entry=${entry.id}`;
    await open();
    expect(drawer()).toHaveAccessibleName(`Entry #${entry.id}`);
    await waitFor(
      () => expect(drawer()).toHaveAccessibleName('Added the cloud account or SSH key lab'),
      { timeout: 2_000 },
    );
    expect(outline(within(drawer()).getByRole('heading'))).not.toBeNull();
    expect(drawer()).toHaveTextContent('agent.compute.connection.create');
  });
});

describe('what an entry was about', () => {
  it('leads to its server by its name, while there is one', async () => {
    servers.mockResolvedValue({
      allocations: [{ id: 'allocation-1', name: 'hazel' }],
      hosts: [{ host: 'compute-1', allocation_id: 'allocation-1' }, { host: 'runner-b' }],
    } as Awaited<ReturnType<typeof getComputeServers>>);
    holds(onServer('compute-1'), onServer('runner-b'), onServer('runner-gone'));
    await open();
    for (const [at, name, href] of [
      [0, 'Server hazel', '/admin/servers/compute-1'],
      [1, 'Server runner-b', '/admin/servers/runner-b'],
    ] as const) {
      fireEvent.click(within(screen.getAllByRole('row')[at + 1]).getAllByRole('button')[0]);
      await waitFor(() =>
        expect(within(fact('On')).getByRole('link', { name })).toHaveAttribute('href', href),
      );
      fireEvent.click(screen.getByRole('button', { name: 'Close' }));
    }
    fireEvent.click(within(screen.getAllByRole('row')[3]).getAllByRole('button')[0]);
    expect(fact('On')).toHaveTextContent('Server runner-gone');
    expect(within(fact('On')).getAllByRole('link')).toHaveLength(1);
    expect(fact('Object')).toHaveTextContent('host runner-gone');
  });

  it('is as it was recorded where there is no word for its kind', async () => {
    const kept = { target_type: 'former_kind', target_id: 'k-1', target_user_id: null };
    holds(auditEntry((next += 1), kept));
    await open();
    fireEvent.click(within(screen.getAllByRole('row')[1]).getAllByRole('button')[0]);
    expect(fact('On')).toHaveTextContent('former_kind k-1');
    expect(within(fact('On')).getByRole('link', { name: 'Show only this' })).toHaveAttribute(
      'href',
      '/admin/audit?target_type=former_kind&target_id=k-1',
    );
  });

  it('leads to a sandbox, and to the server that it was on', async () => {
    servers.mockResolvedValue(HAZEL);
    holds(stoppedOn('compute-1'));
    await open();
    fireEvent.click(within(screen.getAllByRole('row')[1]).getAllByRole('button')[0]);
    expect(within(fact('On')).getByRole('link', { name: 'Sandbox asbx_1' })).toHaveAttribute(
      'href',
      '/admin/sandboxes/asbx_1',
    );
    await waitFor(() =>
      expect(within(fact('Server')).getByRole('link', { name: 'hazel' })).toHaveAttribute(
        'href',
        '/admin/servers/compute-1',
      ),
    );
  });

  it('has a chip with the account by the name that its entries have', async () => {
    const rows = deferred<Awaited<ReturnType<typeof listAdminAuditLog>>>();
    list.mockReturnValue(rows.promise);
    search.value = 'target_type=account&target_id=acct-kit';
    render(<AdminAuditLogPage />);
    const chip = screen.getByText('Only about').parentElement!;
    expect(outline(chip)).not.toBeNull();
    const kit = { target_id: 'acct-kit', target_label: 'kit@example.edu' };
    const answer = { next_before: null, write_failures: { count: 0, latest_at: null } };
    await act(async () => rows.resolve({ ...answer, entries: [auditEntry((next += 1), kit)] }));
    expect(chip).toHaveTextContent('Account kit@example.edu');
    expect(outline(chip)).toBeNull();
  });

  it('has a chip with the name of the server, and an outline until that is read', async () => {
    const answer = deferred<Servers>();
    servers.mockReturnValue(answer.promise);
    holds(onServer('compute-1'));
    search.value = 'target_type=host&target_id=compute-1';
    await open();
    const chip = screen.getByText('Only about').parentElement!;
    expect(outline(chip)).not.toBeNull();
    await act(async () => answer.resolve(HAZEL));
    expect(chip).toHaveTextContent('Server hazel');
    expect(outline(chip)).toBeNull();
  });

  it('waits for the server that a setting is', async () => {
    const answer = deferred<Servers>();
    servers.mockReturnValue(answer.promise);
    const changes = { active_host: { previous: '', value: 'compute-1' } };
    const about = { target_type: 'setting', target_id: 'host_defaults', target_user_id: null };
    const saved = { ...about, action: 'agent.host_settings.set', subject_label: null };
    holds(auditEntry((next += 1), { ...saved, details: { changes } }));
    await open();
    const [, row] = screen.getAllByRole('row');
    await waitFor(() => expect(getConfiguration).toHaveBeenCalled());
    expect(outline(row)).not.toBeNull();
    await act(async () => answer.resolve(HAZEL));
    expect(row).toHaveTextContent('Any server → hazel');
    expect(outline(row)).toBeNull();
  });

  it('has outlines for the names of servers while they are read, and the ID in none', async () => {
    const answer = deferred<Servers>();
    servers.mockReturnValue(answer.promise);
    holds(onServer('compute-1'), stoppedOn('compute-1'), stoppedOn(''));
    await open();
    const titles = () =>
      screen
        .getAllByRole('row')
        .slice(1)
        .map((row) => within(row).getAllByRole('button')[0]);
    expect(titles().map((title) => outline(title) !== null)).toEqual([true, true, false]);
    fireEvent.click(titles()[1]);
    expect(outline(within(screen.getByRole('dialog')).getByRole('heading'))).not.toBeNull();
    expect(outline(fact('Server'))).not.toBeNull();
    expect(outline(fact('On'))).toBeNull();

    await act(async () => answer.resolve(HAZEL));
    expect(titles().map(outline)).toEqual([null, null, null]);
    expect(titles()[0]).toHaveTextContent('Paused new work on hazel');
    expect(outline(screen.getByRole('dialog'))).toBeNull();
    expect(fact('Server')).toHaveTextContent('hazel');
  });

  it('leads from a value of a server to the row in its tab, while there is one', async () => {
    servers.mockResolvedValue(HAZEL);
    const saved = (action: string, target: [string, string], changes: object) =>
      auditEntry((next += 1), {
        action,
        target_type: target[0],
        target_id: target[1],
        target_user_id: null,
        details: { changes },
      });
    const memory = { sandbox_memory_mib: { previous: null, value: 8192 } };
    const ask = { renew_before_seconds: { previous: 3600, value: 7200 } };
    const [set, policy] = ['agent.runner_host.set_settings', 'agent.compute.allocation.policy'];
    holds(
      saved(set, ['host', 'compute-1'], memory),
      saved(policy, ['compute_server', 'allocation-1'], ask),
      saved(set, ['host', 'runner-gone'], memory),
    );
    await open();
    for (const [at, name, href] of [
      [0, 'Memory', '/admin/servers/compute-1/settings#sandbox_memory_mib'],
      [1, 'Ask before the end', '/admin/servers/allocation-1/lease#renew_before_seconds'],
      [2, 'Memory', null],
    ] as const) {
      fireEvent.click(within(screen.getAllByRole('row')[at + 1]).getAllByRole('button')[0]);
      await waitFor(() => expect(fact('Changed')).toHaveTextContent(name));
      const link = within(fact('Changed')).queryByRole('link', { name });
      expect(link?.getAttribute('href') ?? null).toBe(href);
      fireEvent.click(screen.getByRole('button', { name: 'Close' }));
    }
  });

  it('has the page of its kind by its own name, where it may be gone', async () => {
    const token = { target_type: 'admin_token', target_id: 'atk_1', target_user_id: null };
    holds(auditEntry((next += 1), { ...token, details: { name: 'nightly' } }));
    await open();
    fireEvent.click(within(screen.getAllByRole('row')[1]).getAllByRole('button')[0]);
    expect(fact('On')).toHaveTextContent('Admin token nightly');
    const links = within(fact('On')).getAllByRole('link');
    expect(links.map((link) => [link.textContent, link.getAttribute('href')])).toEqual([
      ['Show only this', '/admin/audit?target_type=admin_token&target_id=atk_1'],
      ['Open Security', '/admin/security#admin-tokens'],
    ]);
  });
});

describe('a name that never comes', () => {
  beforeEach(() => void vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] }));
  afterEach(() => void vi.useRealTimers());

  it('holds an export for some seconds, which says what it waits for', async () => {
    connections.mockReturnValue(new Promise(() => {}));
    holds(added('lab'));
    render(<AdminAuditLogPage />);
    await act(async () => {});
    fireEvent.click(screen.getByRole('button', { name: 'Export' }));
    fireEvent.click(screen.getByRole('menuitem', { name: 'Export JSON' }));
    await act(async () => {});
    expect(screen.getByText('Read 1 row. Waiting for the names…')).toBeInTheDocument();
    expect(saveFile).not.toHaveBeenCalled();

    await act(async () => vi.advanceTimersByTime(NAMES_WAIT_MS));
    expect(await savedRows()).toEqual(['Added the cloud account or SSH key lab']);
  });
});

describe('the names of settings in the Audit log', () => {
  const smtp = auditEntry(1, {
    action: 'agent.settings.update',
    target_type: 'setting',
    target_id: 'application',
    target_label: null,
    details: {
      changes: {
        'accounts.smtp_port': { previous: 0, value: 587 },
        'accounts.smtp_security': { previous: 'starttls', value: 'none' },
      },
    },
  });

  it('come with the words that their page has for a value', async () => {
    holds(smtp);
    await open();
    expect(
      await screen.findByText('SMTP port: Automatic → 587, SMTP security: STARTTLS → None'),
    ).toBeVisible();
  });

  it('come with those of the server setups in a list of them, which are read for that', async () => {
    holds(
      auditEntry(2, {
        action: 'agent.compute.cloudlab_autoscaling.set',
        target_type: 'setting',
        target_id: 'cloudlab_autoscaling',
        target_label: null,
        details: {
          changes: { deployment_profiles: { previous: [], value: ['setup-1', 'setup-9'] } },
        },
      }),
    );
    setups.mockResolvedValue({
      setups: [{ id: 'setup-1', label: 'Setup 1' }],
    } as Awaited<ReturnType<typeof getComputeSetups>>);
    await open();
    expect(await screen.findByText('Server setups: Not set → Setup 1, setup-9')).toBeVisible();

    setups.mockClear();
    cleanup();
    appQueryClient.clear();
    holds(smtp);
    await open();
    expect(await screen.findByText(/^SMTP port: Automatic → 587/)).toBeVisible();
    expect(setups).not.toHaveBeenCalled();
  });

  it('that a row begins with leave it one line, with the whole under the pointer', async () => {
    holds(smtp, added('lab'));
    await open();
    for (const row of screen.getAllByRole('row').slice(1)) {
      const [what] = within(row).getAllByRole('button');
      await waitFor(() =>
        expect(what.querySelector('.truncate')).toHaveAttribute('title', what.textContent),
      );
    }
  });

  it('come again with Refresh, in one request', async () => {
    vi.mocked(getConfiguration).mockResolvedValue({ ...configurationOf(), pages: [] });
    holds(smtp);
    await open();
    expect(await screen.findByText(/^accounts smtp port: 0 → 587/)).toBeVisible();
    expect(getConfiguration).toHaveBeenCalledOnce();

    vi.mocked(getConfiguration).mockResolvedValue(configurationOf());
    fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));
    expect(await screen.findByText(/^SMTP port: Automatic → 587/)).toBeVisible();
    expect(getConfiguration).toHaveBeenCalledTimes(2);
  });

  it('have an outline until they are read, and are the keys where they cannot be', async () => {
    let fail = () => {};
    vi.mocked(getConfiguration).mockReturnValue(
      new Promise((_, reject) => (fail = () => reject(new Error('Connection lost')))),
    );
    holds(smtp);
    await open();
    const [, row] = screen.getAllByRole('row');
    expect(outline(row)).not.toBeNull();
    await act(async () => fail());
    await waitFor(() => expect(outline(row)).toBeNull());
    expect(row).toHaveTextContent('accounts smtp port: 0 → 587');
  });
});

describe('the account of a link in the Audit log', () => {
  it('has an outline for its name until its rows are read, also after another account', async () => {
    const about = (id: string, label: string) => ({ target_user_id: id, subject_label: label });
    holds(auditEntry(1, about('acct-0000-ada', 'ada')));
    search.value = 'user=acct-0000-ada';
    render(<AdminAuditLogPage />);
    const chip = () => screen.getByText('Only about').parentElement!;
    await waitFor(() => expect(chip()).toHaveTextContent('ada'));

    let answer = () => {};
    list.mockReturnValue(
      new Promise((resolve) => {
        answer = () =>
          resolve({
            entries: [auditEntry(2, about('acct-0000-bob', 'bob'))],
            next_before: null,
            write_failures: { count: 0, latest_at: null },
          });
      }),
    );
    act(() => search.set('user=acct-0000-bob'));
    expect(outline(chip())).not.toBeNull();
    expect(chip()).not.toHaveTextContent('…');
    await act(async () => answer());
    await waitFor(() => expect(chip()).toHaveTextContent('bob'));
  });
});
