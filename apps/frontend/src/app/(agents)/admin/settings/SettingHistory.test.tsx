// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { openReview, saveIn } from '@/components/features/admin/values/editingTestHelpers';
import { lookupAccounts } from '@/lib/api/accountLookup';
import type { AccountEntry } from '@/lib/api/accounts';
import * as api from '@/lib/api/adminConfiguration';
import { getComputeConnections, type ComputeConnection } from '@/lib/api/compute';
import { listTime } from '@/components/features/admin/list/listTime';
import { appQueryClient } from '@/lib/query/appQueryClient';
import { APIError } from '@/lib/utils/errors';
import { accountIdentity } from '@/test/accounts';
import { ADA, settingsServer } from '@/test/settings';

import { openAbout } from '../aboutTestFixtures';
import { SettingsPages } from './SettingsPages';
// Loaded on first use: here before the first test, so that no wait includes it.
import { SettingHistory } from './SettingHistory';

vi.mock('next/navigation', async () => (await import('@/test/windowNavigation')).windowNavigation);
vi.mock('@/components/providers/AuthProvider', async (original) => ({
  ...(await original<typeof import('@/components/providers/AuthProvider')>()),
  useSignedInAccount: () => 'acc-me',
}));
vi.mock('@/lib/api/adminConfiguration', async (original) => ({
  ...(await original<typeof import('@/lib/api/adminConfiguration')>()),
  getConfiguration: vi.fn(),
  saveConfiguration: vi.fn(),
  getRecentSaves: vi.fn(async () => ({ changes: [], next_before: null })),
  getSettingHistory: vi.fn(),
}));
vi.mock('@/lib/api/compute', async (original) => ({
  ...(await original<typeof import('@/lib/api/compute')>()),
  getComputeServers: vi.fn(async () => Promise.reject(new Error('not part of this test'))),
  getComputeConnections: vi.fn(async () => Promise.reject(new Error('not part of this test'))),
  getComputeSetups: vi.fn(async () => Promise.reject(new Error('not part of this test'))),
  getComputeProviders: vi.fn(async () => Promise.reject(new Error('not part of this test'))),
  getCloudLabAutoscaling: vi.fn(async () => Promise.reject(new Error('not part of this test'))),
}));
vi.mock('@/lib/api/admin', async (original) => ({
  ...(await original<typeof import('@/lib/api/admin')>()),
  getAgentRunnerHosts: vi.fn(async () => Promise.reject(new Error('not part of this test'))),
}));

const TURNS = 'turns.max_running_per_user';
const AT = listTime('2026-12-29T10:00:00Z');
const BY_ADA = `Ada Marsh·${AT}`;
const readHistory = vi.mocked(api.getSettingHistory);
const NAMED = {
  id: 'acc-ada',
  status: 'active',
  identity: accountIdentity({ user_name: 'Ada Marsh', label: 'ada.marsh@example.edu' }),
} as AccountEntry;

type Server = ReturnType<typeof settingsServer>;

/** What somebody saved before the page was opened. */
const save = (
  server: Server,
  changes: Record<string, unknown>,
  {
    note,
    by = ADA,
    document = 'application',
  }: { note?: string; by?: typeof ADA; document?: string } = {},
) =>
  server.save(
    { note, documents: [{ document, reviewed_revision: 0, changes }] } as api.ConfigurationChange,
    by,
  );

async function open(address: string, server: Server) {
  vi.mocked(api.getConfiguration).mockImplementation(async () => server.read());
  vi.mocked(api.saveConfiguration).mockImplementation(async (change) => server.save(change));
  readHistory.mockImplementation(async (place, page) => server.historyOf(place, page));
  window.history.replaceState(null, '', address);
  render(<SettingsPages />);
  await screen.findByRole('heading', { level: 2 });
  await act(async () => {});
}

/** The drawer of the setting with this name, through its notes. */
async function openHistory(name: string) {
  fireEvent.click(within(openAbout(name)).getByRole('button', { name: 'History' }));
  // The one that stands in while the drawer is loaded gives way to it.
  return waitFor(() => {
    const drawer = screen.getByRole('dialog', { name });
    expect(within(drawer).queryByRole('status')).toBeNull();
    return drawer;
  });
}

const values = (drawer: HTMLElement) =>
  within(drawer)
    .queryAllByRole('listitem')
    .map((entry) => entry.textContent);

beforeEach(() => appQueryClient.clear());
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('the history of a setting', () => {
  it('lists every value with who saved it, when and why, down to the default', async () => {
    const server = settingsServer();
    save(server, { [TURNS]: 9 });
    save(server, { [TURNS]: 12 }, { note: 'More for the course' });
    const me = { ...ADA, actor_id: 'admin:acc-me', actor_account_id: 'acc-me' };
    save(server, { [TURNS]: null }, { by: me });
    await open('/admin/settings/tasks', server);
    const drawer = await openHistory('Running turns');

    expect(drawer).toHaveAccessibleDescription('Tasks › Limits per user');
    expect(values(drawer)).toEqual([
      `4In useYou·${AT}`,
      `12${BY_ADA}Note: More for the courseUse again`,
      `9${BY_ADA}Use again`,
      '4Default',
    ]);
    expect(within(drawer).getByRole('link', { name: 'Open in Audit log' })).toHaveAttribute(
      'href',
      `/admin/audit?document=application&setting=${TURNS}&actors=all`,
    );
  });

  it('says Default of a setting that was reset, and the value of one that was saved', async () => {
    const server = settingsServer();
    for (const agent_timeout_s of [10_800, 7200, 10_800, null])
      save(server, { agent_timeout_s }, { document: 'servers' });
    await open('/admin/settings/sandboxes', server);
    expect(values(await openHistory('Longest turn'))).toEqual([
      `DefaultIn use${BY_ADA}`,
      `3 hours${BY_ADA}Use again`,
      `2 hours${BY_ADA}`,
      `3 hours${BY_ADA}Use again`,
      'DefaultBefore the first change',
    ]);
  });

  it('takes an earlier value into the row, where it is a change like any other', async () => {
    const server = settingsServer();
    save(server, { [TURNS]: 9 });
    save(server, { [TURNS]: 12 });
    await open('/admin/settings/tasks', server);
    const drawer = await openHistory('Running turns');
    const [, nine] = within(drawer).getAllByRole('listitem');
    fireEvent.click(within(nine).getByRole('button', { name: 'Use again', description: '9' }));

    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    const control = document.getElementById(`setting-${TURNS}`);
    expect(control).toHaveValue('9');
    expect(control).toHaveFocus();
    expect(api.saveConfiguration).not.toHaveBeenCalled();
    saveIn(await openReview());
    await waitFor(() => expect(server.savesOf('application')).toBe(3));
  });

  it('offers the default again, as no value of its own', async () => {
    const server = settingsServer();
    save(server, { [TURNS]: 9 });
    await open('/admin/settings/tasks', server);
    const drawer = await openHistory('Running turns');
    fireEvent.click(within(drawer).getByRole('button', { name: 'Use again', description: '4' }));
    saveIn(await openReview());
    await waitFor(() => expect(api.saveConfiguration).toHaveBeenCalled());
    const [{ documents }] = vi.mocked(api.saveConfiguration).mock.calls[0];
    expect(documents[0].changes).toEqual({ [TURNS]: null });
  });

  it('says of a secret only that it was set, replaced or cleared', async () => {
    const server = settingsServer();
    for (const value of ['first', 'second', null]) save(server, { serper_api_key: value });
    await open('/admin/settings/integrations', server);
    const drawer = await openHistory('Serper API key');
    expect(values(drawer)).toEqual([`Cleared${BY_ADA}`, `Replaced${BY_ADA}`, `Set${BY_ADA}`]);
  });

  it('shows the start of a text that was too long to keep, without a way back to it', async () => {
    const server = settingsServer();
    save(server, { 'accounts.terms_text': 'We '.repeat(2000) });
    save(server, { 'accounts.terms_text': 'Be kind.' });
    await open('/admin/settings/sign-in', server);
    const drawer = await openHistory('Terms text');
    const [, long] = within(drawer).getAllByRole('listitem');
    expect(long).toHaveTextContent(/^We We .*W…Too long to keep/);
    expect(within(long).queryByRole('button', { name: 'Use again' })).toBeNull();
  });

  it.each([
    ['earlier', 'Before changes were recorded'],
    ['unrecorded', 'No record of this change'],
  ] as const)('says of a value without a record where it is from: %s', async (origin, words) => {
    const server = settingsServer({ [`application/${TURNS}`]: { value: 7 } });
    save(server, { [TURNS]: 9 });
    await open('/admin/settings/tasks', server);
    readHistory.mockImplementation(async (place, page) => {
      const history = server.historyOf(place, page);
      return { ...history, changes: history.changes.slice(-1).map((one) => ({ ...one, origin })) };
    });
    expect(values(await openHistory('Running turns'))).toEqual([`7${words}Use again`]);
    // Without any record there is nothing to open.
    expect(screen.queryByRole('link', { name: 'Open in Audit log' })).toBeNull();
  });

  it('offers no value that the setting does not take any more', async () => {
    const server = settingsServer({ 'application/web_search_provider': { value: 'gone' } });
    save(server, { web_search_provider: 'brave' });
    save(server, { web_search_provider: 'serper' });
    await open('/admin/settings/integrations', server);
    const drawer = await openHistory('Search with');
    const usable = within(drawer)
      .getAllByRole('listitem')
      .filter((entry) => within(entry).queryByRole('button', { name: 'Use again' }));
    expect(usable).toHaveLength(1);
    expect(usable[0]).toHaveTextContent(/^Brave/);
  });

  it('offers no value that is held back today', async () => {
    const server = settingsServer({ 'application/web_search_provider': { value: 'gone' } });
    for (const web_search_provider of ['brave', 'serper', 'brave'])
      save(server, { web_search_provider });
    readHistory.mockImplementation(async (place, page) => server.historyOf(place, page));
    const show = (disabled: boolean) => {
      const serper = { value: 'serper', label: 'Serper', disabled };
      render(
        <SettingHistory
          field={{
            document: 'application',
            key: 'web_search_provider',
            label: 'Search with',
            path: ['Integrations'],
            kind: 'choice',
            default: 'brave',
            choices: [{ value: 'brave', label: 'Brave' }, serper],
          }}
          saved={{ value: 'brave', revision: 3 }}
          servers={{ names: new Map(), available: null }}
          page={{ failed: null, readAgain: async () => undefined }}
          onUse={() => undefined}
          onDenied={() => undefined}
          onClose={() => undefined}
        />,
      );
    };
    show(false);
    expect(await screen.findAllByRole('button', { name: 'Use again' })).toHaveLength(1);
    cleanup();
    show(true);
    expect(await screen.findByText('Serper')).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Use again' })).toBeNull();
  });

  it('names an SSH key as the audit log does', async () => {
    const server = settingsServer({ 'compute/ssh_connection_id': { value: 'old' } });
    save(server, { ssh_connection_id: 'new' }, { document: 'compute' });
    readHistory.mockImplementation(async (place, page) => server.historyOf(place, page));
    let answer = (_: Awaited<ReturnType<typeof getComputeConnections>>) => {};
    vi.mocked(getComputeConnections).mockReturnValue(new Promise((resolve) => (answer = resolve)));
    render(
      <SettingHistory
        field={{
          document: 'compute',
          key: 'ssh_connection_id',
          label: 'SSH key',
          path: ['Servers'],
          kind: 'choice',
          default: '',
        }}
        saved={{ value: 'new', revision: 2 }}
        servers={{ names: new Map(), available: null }}
        page={{ failed: null, readAgain: async () => undefined }}
        onUse={() => undefined}
        onDenied={() => undefined}
        onClose={() => undefined}
      />,
    );
    const drawer = await screen.findByRole('dialog', { name: 'SSH key' });
    expect(await within(drawer).findByText('new')).toHaveClass('sr-only');
    const key = { id: 'new', name: 'Example key', provider_id: 'existing_ssh' };
    await act(async () => answer({ connections: [key as ComputeConnection] }));
    await waitFor(() =>
      expect(values(drawer)).toEqual([
        expect.stringMatching(/^Example key/),
        expect.stringMatching(/^old \(removed\)/),
      ]),
    );
  });

  it('offers no value outside the limits of today, and none where nothing can be changed', async () => {
    const server = settingsServer({
      [`application/${TURNS}`]: { value: 20_000 },
      'application/accounts.terms_text': { read_only: 'From the site files.' },
    });
    save(server, { [TURNS]: 9 });
    save(server, { [TURNS]: 12, 'accounts.terms_text': 'Be kind.' });
    save(server, { 'accounts.terms_text': 'Be good.' });
    await open('/admin/settings/tasks', server);
    expect(values(await openHistory('Running turns'))).toEqual([
      `12In use${BY_ADA}`,
      `9${BY_ADA}Use again`,
      '20,000Before changes were recorded',
    ]);
    cleanup();
    await open('/admin/settings/sign-in', server);
    expect(values(await openHistory('Terms text'))).toEqual([
      `Be good.In use${BY_ADA}`,
      `Be kind.${BY_ADA}`,
      'Not setDefault',
    ]);
  });

  it('reads on from the fiftieth', async () => {
    const server = settingsServer();
    for (let turns = 5; turns < 57; turns += 1) save(server, { [TURNS]: turns });
    await open('/admin/settings/tasks', server);
    const drawer = await openHistory('Running turns');
    expect(values(drawer)).toHaveLength(50);
    fireEvent.click(within(drawer).getByRole('button', { name: /more/i }));
    await waitFor(() => expect(values(drawer)).toHaveLength(53));
    expect(values(drawer).at(-1)).toBe('4DefaultUse again');
  });

  it('says once where else changes are recorded, for a value that has no record', async () => {
    const server = settingsServer();
    for (const value of [9, 12]) save(server, { [TURNS]: value });
    await open('/admin/settings/tasks', server);
    const elsewhere = 'A change on the former page has a record of its own in the audit log.';
    readHistory.mockImplementation(async (place, page) => {
      const { changes, next_before } = server.historyOf(place, page);
      const untold = { by: null, at: null, elsewhere } as const;
      const [last, first] = changes;
      return {
        changes: [
          { ...last, ...untold, id: null, origin: 'unrecorded' },
          { ...first, ...untold, id: null, origin: 'earlier' },
        ],
        next_before,
      };
    });
    expect(values(await openHistory('Running turns'))).toEqual([
      `12In useNo record of this change${elsewhere}`,
      '9Before changes were recordedUse again',
    ]);
  });

  it.each([
    [403, true],
    [401, false],
  ])('closes the page for a refusal with %i: %s', async (status, closes) => {
    await open('/admin/settings/tasks', settingsServer());
    readHistory.mockRejectedValue(new APIError('refused', 'No.', status));
    fireEvent.click(within(openAbout('Running turns')).getByRole('button', { name: 'History' }));
    await act(async () => {});
    // After a session that ended, the app goes to the sign-in page by itself.
    expect(screen.queryByText(/You no longer have administrator access/) !== null).toBe(closes);
  });

  it('says that nothing was ever changed, and why it could not read', async () => {
    const server = settingsServer();
    await open('/admin/settings/tasks', server);
    expect(await openHistory('Running turns')).toHaveTextContent('Never changed.');
    cleanup();
    appQueryClient.clear();
    await open('/admin/settings/tasks', server);
    readHistory.mockRejectedValue(new Error('No answer'));
    const drawer = await openHistory('Running turns');
    expect(drawer).toHaveTextContent('Could not read the history: No answer');
    readHistory.mockImplementation(async (place, page) => server.historyOf(place, page));
    fireEvent.click(within(drawer).getByRole('button', { name: 'Try again' }));
    expect(await within(drawer).findByText('Never changed.')).toBeVisible();
  });
});

describe('the history of a setting that somebody else changes', () => {
  const useAgain = (drawer: HTMLElement, value: string) =>
    within(drawer).getByRole('button', { name: 'Use again', description: value });

  /** As its poll does, behind the drawer. */
  const refreshPage = () =>
    fireEvent.click(screen.getAllByRole('button', { name: 'Refresh settings', hidden: true })[0]);

  it('has the values of now over a page from before, and lets the page read them too', async () => {
    const server = settingsServer();
    save(server, { [TURNS]: 9 });
    await open('/admin/settings/tasks', server);
    save(server, { [TURNS]: 12 });
    const drawer = await openHistory('Running turns');
    expect(values(drawer)).toEqual([
      `12In use${BY_ADA}`,
      `9${BY_ADA}Use again`,
      '4DefaultUse again',
    ]);
    const control = document.getElementById(`setting-${TURNS}`);
    await waitFor(() => expect(control).toHaveValue('12'));
    expect(api.getConfiguration).toHaveBeenCalledTimes(2);

    fireEvent.click(useAgain(drawer, '9'));
    await waitFor(() => expect(control).toHaveValue('9'));
    saveIn(await openReview());
    await waitFor(() => expect(server.savesOf('application')).toBe(3));
  });

  it('holds a value until the page has read what it changes, and says why it could not', async () => {
    const server = settingsServer();
    save(server, { [TURNS]: 9 });
    await open('/admin/settings/tasks', server);
    save(server, { [TURNS]: 12 });
    vi.mocked(api.getConfiguration).mockRejectedValue(new Error('No answer'));
    const drawer = await openHistory('Running turns');
    expect(await within(drawer).findByText('Could not read the settings: No answer')).toBeVisible();
    fireEvent.click(useAgain(drawer, '9'));
    expect(drawer).toBeInTheDocument();

    vi.mocked(api.getConfiguration).mockImplementation(async () => server.read());
    fireEvent.click(within(drawer).getByRole('button', { name: 'Try again' }));
    await waitFor(() => expect(useAgain(drawer, '9')).toHaveAttribute('aria-disabled', 'false'));
    expect(within(drawer).queryByText(/Could not read/)).toBeNull();
    fireEvent.click(useAgain(drawer, '9'));
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(document.getElementById(`setting-${TURNS}`)).toHaveValue('9');
    expect(document.getElementById(`setting-${TURNS}`)).toHaveFocus();
    await openReview();
  });

  it('reads its values again once the page has newer ones, and keeps those on screen', async () => {
    const server = settingsServer();
    for (let turns = 5; turns < 57; turns += 1) save(server, { [TURNS]: turns });
    await open('/admin/settings/tasks', server);
    const drawer = await openHistory('Running turns');
    fireEvent.click(within(drawer).getByRole('button', { name: /more/i }));
    await waitFor(() => expect(values(drawer)).toHaveLength(53));
    const asked = readHistory.mock.calls.length;

    save(server, { [TURNS]: 99 });
    let answer = () => {};
    readHistory.mockImplementationOnce(async (place, page) => {
      await new Promise<void>((resolve) => (answer = resolve));
      return server.historyOf(place, page);
    });
    refreshPage();
    await waitFor(() => expect(readHistory).toHaveBeenCalledTimes(asked + 1));
    expect(values(drawer)).toHaveLength(53);
    expect(values(drawer)[0]).toBe(`56In use${BY_ADA}`);
    await act(async () => answer());
    await waitFor(() => expect(values(drawer)[0]).toBe(`99In use${BY_ADA}`));
    expect(values(drawer)).toHaveLength(54);
    expect(useAgain(drawer, '56')).toBeVisible();

    // Both pages of it, and nothing more once the page has nothing newer.
    refreshPage();
    await act(async () => {});
    expect(readHistory).toHaveBeenCalledTimes(asked + 2);
  });

  it('does not wait for a revision that the page does not get', async () => {
    const server = settingsServer();
    save(server, { [TURNS]: 9 });
    save(server, { [TURNS]: 12 });
    await open('/admin/settings/tasks', server);
    readHistory.mockImplementation(async (place, page) => {
      const history = server.historyOf(place, page);
      return { ...history, changes: history.changes.map((one) => ({ ...one, revision: 99 })) };
    });
    const drawer = await openHistory('Running turns');
    await waitFor(() => expect(useAgain(drawer, '9')).toHaveAttribute('aria-disabled', 'false'));
    expect(api.getConfiguration).toHaveBeenCalledTimes(2);
  });

  it('takes no answer of a read that was sent before the save', async () => {
    const server = settingsServer();
    save(server, { [TURNS]: 9 });
    await open('/admin/settings/tasks', server);
    readHistory.mockImplementation(async () => new Promise(() => {}));
    fireEvent.click(within(openAbout('Running turns')).getByRole('button', { name: 'History' }));
    const drawer = await screen.findByRole('dialog', { name: 'Running turns' });
    await waitFor(() => expect(readHistory).toHaveBeenCalledTimes(2));

    save(server, { [TURNS]: 12 });
    readHistory.mockImplementation(async (place, page) => server.historyOf(place, page));
    refreshPage();
    await waitFor(() => expect(values(drawer)[0]).toBe(`12In use${BY_ADA}`));
  });
});

describe('the notes of a setting', () => {
  const changed = (notes: HTMLElement) =>
    within(notes).getByText('Changed', { selector: 'dt' }).nextElementSibling;

  it('say when it was changed last and by whom, once that is read', async () => {
    const server = settingsServer();
    save(server, { [TURNS]: 9 });
    await open('/admin/settings/tasks', server);
    const notes = openAbout('Running turns');
    expect(changed(notes)).toHaveTextContent('Loading…');
    await waitFor(() => expect(changed(notes)).toHaveTextContent(`${AT}by Ada Marsh`));
    fireEvent.click(within(notes).getByRole('button', { name: 'History' }));
    await screen.findByRole('dialog', { name: 'Running turns' });
  });

  it('call that person as the Audit log does, not by the login in the record', async () => {
    vi.mocked(lookupAccounts).mockResolvedValue({ accounts: [NAMED] });
    const server = settingsServer();
    save(server, { [TURNS]: 9 }, { by: { ...ADA, actor_label: 'ada.marsh' } });
    save(server, { [TURNS]: 8 }, { by: { ...ADA, actor_account_id: 'acc-me' } });
    await open('/admin/settings/tasks', server);
    const notes = openAbout('Running turns');
    await waitFor(() => expect(changed(notes)).toHaveTextContent(/by you$/));
    fireEvent.click(within(notes).getByRole('button', { name: 'History' }));
    const drawer = await screen.findByRole('dialog', { name: 'Running turns' });
    await waitFor(() => expect(drawer).toHaveTextContent('Ada Marsh'));
    expect(drawer).not.toHaveTextContent('ada.marsh·');
  });

  it('say that it never was, or that this could not be read', async () => {
    await open('/admin/settings/tasks', settingsServer());
    await waitFor(() => expect(changed(openAbout('Running turns'))).toHaveTextContent('Never'));
    readHistory.mockRejectedValue(new Error('No answer'));
    const notes = openAbout('Queued turns');
    await waitFor(() => expect(changed(notes)).toHaveTextContent('Could not be read'));
  });
});
