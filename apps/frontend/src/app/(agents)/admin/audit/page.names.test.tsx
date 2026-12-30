// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { listAdminAuditLog } from '@/lib/api/admin';
import type { AdminAuditLogEntry } from '@/lib/api/admin';
import { getConfiguration } from '@/lib/api/adminConfiguration';
import { getComputeConnections } from '@/lib/api/compute';
import { appQueryClient } from '@/lib/query/appQueryClient';
import { saveFile } from '@/lib/saveFile';
import { APIError } from '@/lib/utils/errors';
import { auditEntry } from '@/test/adminOverview';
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
vi.mock('@/lib/api/adminConfiguration', () => ({
  getConfiguration: async () => ({ pages: [], documents: {} }),
}));
vi.mock('@/lib/api/admin', () => ({ listAdminAuditLog: vi.fn() }));
vi.mock('@/lib/api/compute', () => ({
  getComputeServers: async () => ({ allocations: [], hosts: [] }),
  getComputeConnections: vi.fn(),
}));
vi.mock('@/lib/api/adminConfiguration', () => ({ getConfiguration: vi.fn() }));
vi.mock('@/lib/saveFile', () => ({ saveFile: vi.fn() }));

const list = vi.mocked(listAdminAuditLog);
const connections = vi.mocked(getComputeConnections);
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
