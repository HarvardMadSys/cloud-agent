// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { openReview, saveIn } from '@/components/features/admin/values/editingTestHelpers';
import * as api from '@/lib/api/adminConfiguration';
import { listTime } from '@/components/features/admin/list/listTime';
import { appQueryClient } from '@/lib/query/appQueryClient';
import { ADA, settingsServer } from '@/test/settings';

import { openAbout } from '../aboutTestFixtures';
import { SettingsPages } from './SettingsPages';
// Loaded on first use: here before the first test, so that no wait includes it.
import './SettingHistory';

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
vi.mock('@/lib/api/adminSettings', () => ({
  getAgentAdminSettings: vi.fn(async () => Promise.reject(new Error('not part of this test'))),
}));
vi.mock('@/lib/api/compute', async (original) => ({
  ...(await original<typeof import('@/lib/api/compute')>()),
  getComputeServers: vi.fn(async () => Promise.reject(new Error('not part of this test'))),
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

type Server = ReturnType<typeof settingsServer>;

/** What somebody saved before the page was opened. */
const save = (server: Server, changes: Record<string, unknown>, note?: string, by = ADA) =>
  server.save(
    {
      note,
      documents: [{ document: 'application', reviewed_revision: 0, changes }],
    } as api.ConfigurationChange,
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
    save(server, { [TURNS]: 12 }, 'More for the course');
    const me = { ...ADA, actor_id: 'admin:acc-me', actor_account_id: 'acc-me' };
    save(server, { [TURNS]: null }, undefined, me);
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

  it('says of a secret only that it was set, replaced or removed', async () => {
    const server = settingsServer();
    for (const value of ['first', 'second', null]) save(server, { serper_api_key: value });
    await open('/admin/settings/integrations', server);
    const drawer = await openHistory('Serper API key');
    expect(values(drawer)).toEqual([`Removed${BY_ADA}`, `Replaced${BY_ADA}`, `Set${BY_ADA}`]);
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

  it('say that it never was, or that this could not be read', async () => {
    await open('/admin/settings/tasks', settingsServer());
    await waitFor(() => expect(changed(openAbout('Running turns'))).toHaveTextContent('Never'));
    readHistory.mockRejectedValue(new Error('No answer'));
    const notes = openAbout('Queued turns');
    await waitFor(() => expect(changed(notes)).toHaveTextContent('Could not read'));
  });
});
